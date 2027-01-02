"""A real client and server, each in its own process, talking over TLS."""
import base64, io, json, os, sqlite3, subprocess, sys, tarfile, tempfile, time, unittest, zipfile
import httpx

PW = "correct horse battery"


class E2E(unittest.TestCase):
    def start(self, role, port, **env):
        data = f"{self.t}/{role}"
        p = subprocess.Popen([sys.executable, "-m", "app"], env={
            **os.environ, "HUB_ROLE": role, "HUB_PORT": str(port), "HUB_DATA": data, "HUB_HEARTBEAT": "1", "HUB_CONTACT_GRACE": "4", **env})
        self.procs = {**getattr(self, "procs", {}), role: p}
        self.addCleanup(p.wait)
        self.addCleanup(p.terminate)
        c = httpx.Client(base_url=f"https://127.0.0.1:{port}/api", verify=False, timeout=40)
        self.addCleanup(c.close)
        for _ in range(100):
            try:
                c.get("/state")
                break
            except httpx.ConnectError:
                time.sleep(0.1)
        return c, data

    def ok(self, r):
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def setup_login(self, c, data):
        self.assertEqual(c.post("/setup", json={"code": "wrong", "password": PW}).status_code, 401)
        with open(f"{data}/setup-code") as f:
            self.ok(c.post("/setup", json={"code": f.read(), "password": PW}))

    def setUp(self):
        self.t = tempfile.mkdtemp()
        # Locally, 1 GB takes a second, which is too quick to watch or interrupt. Slow down only the real copy.
        os.makedirs(f"{self.t}/bin")
        with open(f"{self.t}/bin/rsync", "w") as f:
            f.write('#!/bin/sh\ncase "$*" in *--outbuf*) exec /usr/bin/rsync --bwlimit=200M "$@";; esac\nexec /usr/bin/rsync "$@"\n')
        os.chmod(f"{self.t}/bin/rsync", 0o755)
        for d in ("host/docs/sub", "targets/usb", "storage"):
            os.makedirs(f"{self.t}/{d}")
        with open(f"{self.t}/host/docs/sub/été #1.txt", "w") as f:
            f.write("version one")
        self.s, sd = self.start("server", 9443, PATH=f"{self.t}/bin:{os.environ['PATH']}", HUB_STORAGE=f"{self.t}/storage",
                                HUB_HOST_ROOT=f"{self.t}/host", HUB_TARGETS=f"{self.t}/targets")
        self.c, cd = self.start("client", 9444, HUB_HOST_ROOT=f"{self.t}/host",
                                HUB_TARGETS=f"{self.t}/targets")
        self.setup_login(self.s, sd)
        self.setup_login(self.c, cd)
        self.cd = cd

    def pair(self):
        self.ok(self.s.put("/server/address", json={"address": "127.0.0.1"}))
        code = self.ok(self.s.post("/server/invites", json={"name": "home"}))["code"]
        self.key = self.ok(self.c.post("/client/pair", json={"code": code}))["recovery_key"]
        self.assertGreater(len(self.key), 30)
        return code

    def run_job(self, jid):
        run = self.ok(self.c.post(f"/client/jobs/{jid}/run"))["run"]
        for _ in range(600):
            r = next(r for r in self.ok(self.c.get("/client"))["runs"] if r["id"] == run)
            if r["status"] != "running":
                return r
            time.sleep(0.1)
        self.fail("backup did not finish")

    def roundtrip(self, kind):
        jid = self.ok(self.c.post("/client/jobs", json={"name": kind, "kind": kind, "paths": ["/docs"]}))["id"]
        r = self.run_job(jid)
        self.assertEqual(r["status"], "ok", r)
        self.check_files(self.c, f"/client/sources/{jid}", r["snapshot"])
        return jid

    def check_files(self, c, source, snap):
        file = "/docs/sub/été #1.txt"
        self.assertIn(snap, [s["id"] for s in self.ok(c.get(f"{source}/snapshots"))])
        base = f"{source}/{snap}"
        self.assertEqual([n["path"] for n in self.ok(c.get(f"{base}/files", params={"path": "/docs/sub"}))], [file])
        self.assertEqual(c.get(f"{base}/download", params={"path": file}).text, "version one")
        self.assertEqual(c.get(f"{base}/files", params={"path": "/../.."}).status_code, 400)
        folder = "out-" + source.replace("/", "-")
        where = f"{self.t}/targets/usb/{folder}"
        self.assertEqual(c.post(f"{base}/restore", json={"path": file, "target": "usb", "folder": "../x"}).status_code, 400)
        self.assertEqual(c.post(f"{base}/restore", json={"path": file, "target": "nope"}).status_code, 400)
        body = {"path": file, "target": "usb", "folder": folder}
        self.ok(c.post(f"{base}/restore", json=body))
        for _ in range(200):
            r = self.ok(c.get("/restores"))[0]
            if r["status"] != "running":
                break
            time.sleep(0.1)
        self.assertEqual(r["status"], "ok", r)
        found = [os.path.relpath(f"{d}/{f}", where) for d, _, fs in os.walk(where) for f in fs]
        self.assertIn(found, (["docs/sub/été #1.txt"], ["été #1.txt"]))
        self.assertEqual(c.post(f"{base}/restore", json=body).status_code, 409)

    def test_encrypted_pair_backup_restore_revoke(self):
        self.pair()
        jid = self.roundtrip("encrypted")
        for _ in range(50):
            client = self.ok(self.s.get("/server"))["clients"][0]
            if '"ok"' in (client["last_status"] or ""):
                break
            time.sleep(0.1)
        self.assertIn('"ok"', client["last_status"])
        self.ok(self.s.delete(f"/server/clients/{client['id']}"))
        self.assertEqual(self.run_job(jid)["status"], "failed")

    def test_readable_backup_restore(self):
        self.pair()
        self.roundtrip("readable")
        # On the server's disk they are ordinary files, and the server's page needs no recovery key.
        client = self.ok(self.s.get("/server"))["clients"][0]
        job = client["readable"][0]
        top = f"{self.t}/storage/readable/home-{client['id']}/readable-{job['id']}"
        snap = os.listdir(top)[0]
        with open(f"{top}/{snap}/docs/sub/été #1.txt") as f:
            self.assertEqual(f.read(), "version one")
        self.check_files(self.s, f"/server/sources/{client['id']}.{job['id']}", snap)
        base = f"/client/sources/readable.{job['id']}/{snap}"
        tar = self.c.get(f"{base}/download", params={"path": "/docs", "archive": "tar"})
        self.assertIn("./docs/sub/été #1.txt", tarfile.open(fileobj=io.BytesIO(tar.content)).getnames())
        self.assertEqual(self.c.get(f"{base}/files", params={"path": "/nope"}).status_code, 400)
        # Everything, into an empty folder.
        self.ok(self.c.post(f"{base}/restore", json={"path": "/", "target": "usb", "folder": "all"}))
        self.until(lambda: self.ok(self.c.get("/restores"))[0], lambda r: r["status"] == "ok")
        self.assertTrue(os.path.exists(f"{self.t}/targets/usb/all/docs/sub/été #1.txt"))
        agent = f"https://127.0.0.1:9443/api/agent/readable/{job['id']}/snapshots"
        self.assertEqual(httpx.get(agent, verify=False).status_code, 401)
        self.assertEqual(httpx.get(agent, verify=False, headers={"Authorization": "Bearer x"}).status_code, 401)
        self.ok(self.s.delete(f"/server/clients/{client['id']}"))
        r = self.run_job(1)
        self.assertEqual((r["status"], "refused" in r["message"]), ("failed", True), r)

    def test_readable_survives_a_lost_client(self):
        self.pair()
        jid = self.ok(self.c.post("/client/jobs", json={"name": "a/../b", "kind": "readable", "paths": ["/docs"]}))["id"]
        self.assertEqual((r := self.run_job(jid))["status"], "ok", r)
        with open(f"{self.t}/host/docs/big.bin", "wb") as f:
            for _ in range(40):
                f.write(os.urandom(25_000_000))
        self.ok(self.c.post(f"/client/jobs/{jid}/run"))
        self.until(lambda: self.ok(self.c.get("/client/progress"))["running"], lambda r: r and r["progress"] and r["progress"]["percent"])
        self.procs["client"].kill()
        top = f"{self.t}/storage/readable"
        for _ in range(2):
            top = os.path.join(top, os.listdir(top)[0])
        self.assertTrue(os.path.basename(top).startswith("a_.._b-"), top)
        self.until(lambda: os.listdir(top), lambda names: len(names) == 1 and names[0] != ".partial")

    def live_progress(self, kind):
        self.pair()
        with open(f"{self.t}/host/docs/big.bin", "wb") as f:
            for _ in range(40):
                f.write(os.urandom(25_000_000))
        jid = self.ok(self.c.post("/client/jobs", json={"name": kind, "kind": kind, "paths": ["/docs"]}))["id"]
        self.ok(self.c.post(f"/client/jobs/{jid}/run"))
        seen, end = [], time.time() + 100
        while (r := self.ok(self.c.get("/client/progress"))["running"]) and time.time() < end:
            self.assertEqual(r["name"], kind)
            seen.append(r["progress"])
            time.sleep(0.05)
        self.assertIsNone(r)
        seen = [p for p in seen if p]
        self.assertIn(["/docs/big.bin"], [p["current"] for p in seen])
        self.assertTrue(any(p["percent"] is not None and 0 < p["percent"] < 100 for p in seen), seen[-3:])
        self.assertEqual(self.ok(self.c.get("/client"))["runs"][0]["status"], "ok")

    def test_live_progress_encrypted(self):
        self.live_progress("encrypted")

    def test_live_progress_compact(self):
        self.live_progress("compact")

    def test_live_progress_readable(self):
        self.live_progress("readable")

    def test_edit_and_delete_jobs(self):
        self.pair()
        job = {"name": "one", "kind": "readable", "paths": ["/docs"], "schedule": {"freq": "daily", "time": "02:00"}}
        jid = self.ok(self.c.post("/client/jobs", json=job))["id"]
        self.assertEqual((r := self.run_job(jid))["status"], "ok", r)
        self.ok(self.c.put(f"/client/jobs/{jid}", json={**job, "kind": "encrypted"}))
        self.assertEqual(self.c.put("/client/jobs/99", json=job).status_code, 404)
        self.ok(self.c.put(f"/client/jobs/{jid}", json={**job, "name": "two", "excludes": ["*.txt"]}))
        shown = self.ok(self.c.get("/client"))["jobs"][0]
        self.assertEqual((shown["name"], shown["excludes"]), ("two", ["*.txt"]))
        time.sleep(1.1)  # backups are named to the second
        second = self.run_job(jid)["snapshot"]
        self.assertEqual(self.ok(self.c.get(f"/client/sources/{jid}/{second}/files", params={"path": "/docs/sub"})), [])
        self.ok(self.c.delete(f"/client/jobs/{jid}"))
        d = self.ok(self.c.get("/client"))
        self.assertEqual((d["jobs"], d["runs"]), ([], []))
        # The old backups are still there, and a new job with the same name does not mix with them.
        kept = self.ok(self.c.get("/client/readable"))
        self.assertEqual([k["name"] for k in kept], ["one"])
        self.assertEqual(len(self.ok(self.c.get(f"/client/sources/readable.{kept[0]['id']}/snapshots"))), 2)
        new = self.ok(self.c.post("/client/jobs", json=job))["id"]
        self.assertEqual(self.ok(self.c.get(f"/client/sources/{new}/snapshots")), [])
        self.assertEqual(self.c.post("/client/jobs", json={**job, "kind": "plain"}).status_code, 422)

    def versions_and_changes(self, kind):
        self.pair()
        jid = self.ok(self.c.post("/client/jobs", json={"name": kind, "kind": kind, "paths": ["/docs"]}))["id"]
        for text in ("first", "second!", None):
            if text:
                with open(f"{self.t}/host/docs/v.txt", "w") as f:
                    f.write(text)
            else:
                os.remove(f"{self.t}/host/docs/v.txt")
            self.assertEqual((r := self.run_job(jid))["status"], "ok", r)
            time.sleep(1.1)  # readable backups are named to the second
        base = f"/client/sources/{jid}"
        top = self.ok(self.c.get(f"{base}/changes"))
        self.assertEqual(([(f["path"], f["count"]) for f in top["folders"]], top["compared"]), ([("/docs", 1)], 2))
        self.assertEqual([(f["path"], f["what"], f["times"]) for f in self.ok(self.c.get(f"{base}/changes", params={"path": "/docs"}))["files"]],
                         [("/docs/v.txt", "deleted", 2)])
        # It is in the trash can, and its last version can be fetched and restored.
        bin_ = self.until(lambda: self.ok(self.c.get(f"{base}/trash", params={"path": "/docs"})), bool)
        self.assertEqual([(n["name"], n["type"], n["view"]) for n in bin_], [("v.txt", "file", "text")])
        self.assertEqual([(n["name"], n["type"]) for n in self.ok(self.c.get(f"{base}/trash"))], [("docs", "dir")])
        self.assertEqual(self.c.get(f"{base}/{bin_[0]['snapshot']}/download", params={"path": "/docs/v.txt"}).text, "second!")
        self.ok(self.c.post(f"{base}/{bin_[0]['snapshot']}/restore", json={"path": "/docs/v.txt", "target": "usb", "folder": "binned"}))
        self.until(lambda: self.ok(self.c.get("/restores"))[0], lambda r: r["status"] == "ok")
        self.assertEqual(self.c.get(f"{base}/trash", params={"path": "/../.."}).status_code, 400)
        # A deleted file still offers both versions, each with its own contents.
        found = self.ok(self.c.get(f"{base}/versions", params={"path": "/docs/v.txt"}))
        self.assertEqual([self.c.get(f"{base}/{v['snapshot']}/download", params={"path": "/docs/v.txt"}).text for v in found], ["second!", "first"])
        self.assertEqual(self.c.get(f"{base}/versions", params={"path": "/docs/../x"}).status_code, 400)

    def test_unencrypt_a_job(self):
        self.pair()
        job = {"name": "mine", "kind": "encrypted", "paths": ["/docs"]}
        jid = self.ok(self.c.post("/client/jobs", json=job))["id"]
        other = self.ok(self.c.post("/client/jobs", json={**job, "name": "other"}))["id"]
        big = os.urandom(3_000_000)
        with open(f"{self.t}/host/docs/big", "wb") as f:
            f.write(big)
        for text in ("one", "second"):
            with open(f"{self.t}/host/docs/v.txt", "w") as f:
                f.write(text)
            self.run_job(jid)
            time.sleep(1.1)
        kept = self.run_job(other)["snapshot"]
        self.ok(self.c.put(f"/client/jobs/{jid}", json={**job, "kind": "readable", "unencrypt": True}))
        time.sleep(1.1)
        r = self.run_job(jid)
        self.assertEqual(r["status"], "ok", r)
        # Three dated folders, with the unchanged file stored once, and nothing left over.
        client = self.ok(self.s.get("/server"))["clients"][0]
        top = f"{self.t}/storage/readable/home-{client['id']}/mine-{client['readable'][0]['id']}"
        dated = lambda: sorted(n for n in os.listdir(top) if n != "Trash")
        names = dated()
        self.assertEqual((len(names), names[-1]), (3, r["snapshot"]))
        self.assertEqual([open(f"{top}/{n}/docs/v.txt").read() for n in names], ["one", "second", "second"])
        self.assertEqual(open(f"{top}/{names[0]}/docs/big", "rb").read(), big)
        self.assertEqual(len({os.stat(f"{top}/{n}/docs/big").st_ino for n in names}), 1)
        found = self.ok(self.c.get(f"/client/sources/{jid}/versions", params={"path": "/docs/v.txt"}))
        self.assertEqual([v["size"] for v in found], [6, 3])
        # It happens once only.
        time.sleep(1.1)
        self.assertEqual((r := self.run_job(jid))["status"], "ok", r)
        self.assertEqual(len(dated()), 4)
        # Deleting the encrypted copies needs the server's page and the key, and leaves other jobs alone.
        src = f"/server/sources/{client['id']}"
        old = [n["id"] for n in self.ok(self.c.get("/client/sources/remote/snapshots")) if n["name"] == "mine"]
        self.assertEqual(len(old), 2)
        self.assertEqual(self.s.post(f"{src}/delete", json={"snapshots": old}).status_code, 423)
        self.ok(self.s.post(f"{src}/unlock", json={"recovery_key": self.key}))
        self.ok(self.s.post(f"{src}/delete", json={"snapshots": old}))
        self.assertEqual([n["id"] for n in self.ok(self.c.get("/client/sources/remote/snapshots"))], [kept])
        self.assertEqual(self.run_job(other)["status"], "ok")
        self.assertEqual(len(dated()), 4)

    def test_failed_unencrypt_does_not_stop_the_backup(self):
        self.pair()
        job = {"name": "mine", "kind": "encrypted", "paths": ["/docs"]}
        jid = self.ok(self.c.post("/client/jobs", json=job))["id"]
        self.run_job(jid)
        self.ok(self.c.put(f"/client/jobs/{jid}", json={**job, "kind": "readable", "unencrypt": True}))
        with sqlite3.connect(f"{self.cd}/client.db", timeout=10) as db:
            real = db.execute("SELECT v FROM settings WHERE k='key'").fetchone()[0]
            db.execute("UPDATE settings SET v='\"wrong\"' WHERE k='key'")
        r = self.run_job(jid)
        self.assertEqual((r["status"], "not unencrypted yet" in r["message"], bool(r["snapshot"])), ("warning", True, True), r)
        with sqlite3.connect(f"{self.cd}/client.db", timeout=10) as db:
            db.execute("UPDATE settings SET v=? WHERE k='key'", (real,))
        time.sleep(1.1)
        self.assertEqual((r := self.run_job(jid))["status"], "ok", r)
        self.assertEqual(len(self.ok(self.c.get(f"/client/sources/{jid}/snapshots"))), 3)

    def viewing(self, kind):
        self.pair()
        evil = "<script>document.title = 'ran'; fetch('/api/logout', {method: 'POST'})</script><p>hello</p>"
        for name, data in (("p.html", evil.encode()), ("n.txt", "é".encode()), ("i.png", b"\x89PNG123"), ("prog", b"\x7fELF\0"), ("z.zip", b"PK"), ("empty.txt", b"")):
            with open(f"{self.t}/host/docs/{name}", "wb") as f:
                f.write(data)
        jid = self.ok(self.c.post("/client/jobs", json={"name": kind, "kind": kind, "paths": ["/docs"]}))["id"]
        base = f"/client/sources/{jid}/{self.run_job(jid)['snapshot']}"
        names = {n["name"]: n["view"] for n in self.ok(self.c.get(f"{base}/files", params={"path": "/docs"}))}
        self.assertEqual([names[n] for n in ("p.html", "n.txt", "i.png", "prog", "z.zip")], ["page", "text", "media", "text", None])
        get = lambda n: self.c.get(f"{base}/download", params={"path": f"/docs/{n}", "show": "true"})
        for name, kind_, data in (("p.html", "text/html", evil.encode()), ("n.txt", "text/plain", "é".encode()), ("i.png", "image/png", b"\x89PNG123"), ("empty.txt", "text/plain", b"")):
            r = get(name)
            self.assertEqual((r.status_code, r.headers["content-type"].split(";")[0], r.content), (200, kind_, data), name)
            self.assertTrue(r.headers["content-disposition"].startswith("inline"))
            self.assertEqual(r.headers["x-content-type-options"], "nosniff")
        self.assertIn("sandbox", get("p.html").headers["content-security-policy"])
        self.assertEqual((get("prog").status_code, get("z.zip").status_code), (415, 415))
        self.assertTrue(self.c.get(f"{base}/download", params={"path": "/docs/p.html"}).headers["content-disposition"].startswith("attachment"))

    def test_viewing_encrypted(self):
        self.viewing("encrypted")

    def test_viewing_compact(self):
        self.viewing("compact")

    def test_versions_compact(self):
        self.versions_and_changes("compact")

    def task(self, src, path, body=None):
        """Starts work on the server's page, and returns how it ended."""
        self.ok(self.s.post(f"/server/sources/{src}/{path}", json=body))
        return self.until(lambda: next(t for t in self.ok(self.s.get("/server/tasks")) if t["src"] == src), lambda t: t["status"] != "running")

    def client_on_server(self, check=lambda c: True):
        return self.until(lambda: self.ok(self.s.get("/server"))["clients"][0], check)

    def test_compact_backup_restore(self):
        self.pair()
        with open(f"{self.t}/host/docs/skipped.log", "w") as f:
            f.write("x")
        jid = self.ok(self.c.post("/client/jobs", json={"name": "Home", "kind": "compact", "paths": ["/docs"], "excludes": ["/docs/skipped.log"]}))["id"]
        r = self.run_job(jid)
        self.assertEqual(r["status"], "ok", r)
        self.check_files(self.c, f"/client/sources/{jid}", r["snapshot"])
        self.assertEqual([n["name"] for n in self.ok(self.c.get(f"/client/sources/{jid}/{r['snapshot']}/files", params={"path": "/docs"}))], ["sub"])
        # The server's page opens it without a key, and lists it apart from encrypted backups.
        client = self.client_on_server(lambda c: c["readable"])
        job = client["readable"][0]
        self.assertEqual((job["name"], job["compact"]), ("Home", True))
        self.assertIn(job["id"], [p["id"] for p in client["parts"]])
        self.assertGreater(client["used"], 0)
        src = f"/server/sources/{client['id']}.{job['id']}"
        self.check_files(self.s, src, r["snapshot"])
        for kind, opener in (("tar", lambda b: tarfile.open(fileobj=b).getnames()), ("zip", lambda b: zipfile.ZipFile(b).namelist())):
            names = opener(io.BytesIO(self.s.get(f"{src}/{r['snapshot']}/download", params={"path": "/docs", "archive": kind}).content))
            self.assertTrue(any(n.endswith("été #1.txt") for n in names), names)
        self.assertEqual(self.s.get(f"/server/sources/{client['id']}.compact-ffffffff/snapshots").status_code, 404)
        # A deleted job's backups can still be found on the client.
        self.ok(self.c.delete(f"/client/jobs/{jid}"))
        kept = self.ok(self.c.get("/client/readable"))
        self.assertEqual([(k["name"], k["compact"]) for k in kept], [("Home", True)])
        self.check_files(self.c, f"/client/sources/readable.{kept[0]['id']}", r["snapshot"])
        # The client can add to this storage, but never delete from it, and cannot reach another client's.
        with sqlite3.connect(f"{self.cd}/client.db") as db:
            s = json.loads(db.execute("SELECT v FROM settings WHERE k='server'").fetchone()[0])
        web = f"https://127.0.0.1:{s['store_port']}"
        auth = (s["id"] + "-compact", s["password"])
        self.assertEqual(httpx.delete(f"{web}/{s['id']}-compact/snapshots/{r['snapshot']}", auth=auth, verify=False).status_code, 403)
        self.assertEqual(httpx.head(f"{web}/{s['id']}-compact/config", auth=auth, verify=False).status_code, 200)
        self.assertEqual(httpx.head(f"{web}/{s['id']}/config", auth=auth, verify=False).status_code, 401)
        self.assertEqual(httpx.head(f"{web}/{s['id']}-compact/config", verify=False).status_code, 401)

    def test_patterns_of_encrypted_jobs_stay_on_the_client(self):
        self.pair()
        for kind in ("encrypted", "compact"):
            self.ok(self.c.post("/client/jobs", json={"name": kind, "kind": kind, "paths": ["/docs"], "excludes": [f"/docs/private-{kind}"]}))
        client = self.client_on_server(lambda c: '"encrypted"' in (c["last_status"] or "") and "private-compact" in c["last_status"])
        self.assertNotIn("private-encrypted", client["last_status"])

    def test_encrypted_only_refuses_compact(self):
        self.pair()
        job = {"name": "a", "kind": "compact", "paths": ["/docs"]}
        jid = self.ok(self.c.post("/client/jobs", json=job))["id"]
        self.assertEqual((r := self.run_job(jid))["status"], "ok", r)
        cid = self.ok(self.s.get("/server"))["clients"][0]["id"]
        self.ok(self.s.put(f"/server/clients/{cid}/quota", json={"encrypted_only": True}))
        r = self.run_job(jid)
        self.assertEqual((r["status"], "only accepts encrypted" in r["message"]), ("failed", True), r)
        self.until(lambda: self.ok(self.c.get("/client"))["encrypted_only"], bool)
        self.assertEqual(self.c.post("/client/jobs", json=job).status_code, 400)
        with open(f"{self.t}/server/htpasswd") as f:
            self.assertNotIn("-compact", f.read())

    def test_switch_to_compact_and_clean_up(self):
        self.pair()
        os.makedirs(f"{self.t}/host/docs/junk")
        with open(f"{self.t}/host/docs/junk/x", "wb") as f:
            f.write(os.urandom(2_000_000))
        job = {"name": "Home", "kind": "readable", "paths": ["/docs"]}
        jid = self.ok(self.c.post("/client/jobs", json=job))["id"]
        self.assertEqual((r := self.run_job(jid))["status"], "ok", r)
        time.sleep(1.1)
        self.assertEqual((r := self.run_job(jid))["status"], "ok", r)
        job["excludes"] = ["junk"]
        self.ok(self.c.put(f"/client/jobs/{jid}", json=job))
        client = self.client_on_server(lambda c: '"junk"' in (c["last_status"] or "") and len(c["readable"]) == 1)
        src = f"{client['id']}.{client['readable'][0]['id']}"
        # Nothing can be deleted before someone has looked at the same patterns.
        self.assertEqual(self.s.post(f"/server/sources/{src}/leave-out", json={"patterns": ["junk"], "go": True}).status_code, 409)
        self.assertEqual(self.s.post(f"/server/sources/{src}/leave-out", json={"patterns": ["*"]}).status_code, 400)
        self.assertEqual(self.s.post(f"/server/sources/{client['id']}/leave-out", json={"patterns": ["junk"]}).status_code, 400)
        t = self.task(src, "leave-out", {"patterns": ["junk"]})
        self.assertEqual((t["status"], t["result"]["backups"], t["result"]["deleted"]), ("ok", 2, False), t)
        self.assertGreater(t["result"]["bytes"], 1_900_000)
        self.assertEqual(self.s.post(f"/server/sources/{src}/leave-out", json={"patterns": ["sub"], "go": True}).status_code, 409)
        t = self.task(src, "leave-out", {"patterns": ["junk"], "go": True})
        self.assertEqual((t["status"], t["result"]["deleted"]), ("ok", True), t)
        for s in self.ok(self.s.get(f"/server/sources/{src}/snapshots")):
            self.assertEqual([n["name"] for n in self.ok(self.s.get(f"/server/sources/{src}/{s['id']}/files", params={"path": "/docs"}))], ["sub"])
        # The folders are not deleted while they are in use, or before they were copied.
        self.assertEqual(self.s.post(f"/server/sources/{src}/delete-folders").status_code, 409)
        self.ok(self.c.put(f"/client/jobs/{jid}", json={**job, "kind": "compact"}))
        r = self.run_job(jid)
        self.assertEqual(r["status"], "ok", r)
        self.client_on_server(lambda c: '"compact"' in c["last_status"] and len(c["readable"]) == 2)
        t = self.task(src, "delete-folders")
        self.assertEqual((t["status"], "no compact copy yet" in t["message"]), ("failed", True), t)
        self.assertEqual(self.task(src, "to-compact")["result"], {"copied": 2})
        shown = self.ok(self.c.get(f"/client/sources/{jid}/snapshots"))
        self.assertEqual(len(shown), 3)
        for s in shown:
            self.assertEqual(self.c.get(f"/client/sources/{jid}/{s['id']}/download", params={"path": "/docs/sub/été #1.txt"}).text, "version one")
        self.assertEqual(self.task(src, "delete-folders")["status"], "ok")
        client = self.client_on_server(lambda c: len(c["readable"]) == 1)
        self.assertEqual(client["readable"][0]["id"], "compact-" + src.partition(".")[2])
        self.assertEqual((r := self.run_job(jid))["status"], "ok", r)
        # The same clean-up works there.
        csrc = f"{client['id']}.{client['readable'][0]['id']}"
        self.until(lambda: self.s.post(f"/server/sources/{csrc}/leave-out", json={"patterns": ["été*"]}).status_code, lambda n: n == 200)
        t = self.until(lambda: next(t for t in self.ok(self.s.get("/server/tasks")) if t["src"] == csrc), lambda t: t["status"] != "running")
        self.assertEqual((t["status"], t["result"]["backups"], t["result"]["items"][0]["path"]), ("ok", 4, "/docs/sub/été #1.txt"), t)

    def keep_and_prove(self, kind):
        """Keep forever and the test restore, through both pages"""
        self.pair()
        self.until(lambda: self.ok(self.c.get("/client")), lambda d: d["can_pin"])
        time.sleep(1.1)  # so that the originals are older than the backup, and can be compared
        jid = self.ok(self.c.post("/client/jobs", json={"name": "Home", "kind": kind, "paths": ["/docs"]}))["id"]
        r = self.run_job(jid)
        self.assertEqual(r["status"], "ok", r)
        status = self.ok(self.c.get("/client"))["status"][str(jid)]
        self.assertEqual((status["proof"]["ok"], status["proof"]["files"], status["proof"]["compared"]), (True, 1, 1), status)
        self.assertTrue(self.ok(self.c.post(f"/client/jobs/{jid}/prove"))["ok"])
        self.client_on_server(lambda c: (json.loads(c["last_status"] or "[]") or [{}])[0].get("proof"))
        mine = f"/client/sources/{jid}"
        pin = {"snapshot": r["snapshot"], "note": "before the move"}
        self.ok(self.c.put(f"{mine}/pin", json=pin))
        self.assertEqual([s["pinned"] for s in self.ok(self.c.get(f"{mine}/snapshots"))], ["before the move"])
        self.assertEqual(self.c.put(f"{mine}/pin", json={"snapshot": "0" * 64}).status_code, 404)
        client = self.ok(self.s.get("/server"))["clients"][0]
        let_go = self.c.put(f"{mine}/pin", json={**pin, "keep": False})
        if kind == "encrypted":
            self.ok(let_go)
        else:  # a hacked client must not be able to
            self.assertEqual(let_go.status_code, 403, let_go.text)
            theirs = f"/server/sources/{client['id']}.{client['readable'][0]['id']}"
            self.assertEqual([s["pinned"] for s in self.ok(self.s.get(f"{theirs}/snapshots"))], ["before the move"])
            self.ok(self.s.put(f"{theirs}/pin", json={**pin, "keep": False}))
        self.assertEqual([s["pinned"] for s in self.ok(self.c.get(f"{mine}/snapshots"))], [None])
        self.assertEqual(httpx.get("https://127.0.0.1:9443/api/agent/pins", verify=False).status_code, 401)
        # A backup that does not come back whole is a problem of its own, on both machines.
        if kind == "readable":
            store = f"{self.t}/storage/readable"
            for d, _, files in os.walk(store):
                for f in files:
                    s = os.stat(f"{d}/{f}")
                    with open(f"{d}/{f}", "r+b") as x:
                        x.write(b"X")
                    os.utime(f"{d}/{f}", ns=(s.st_atime_ns, s.st_mtime_ns))
            self.assertFalse(self.ok(self.c.post(f"/client/jobs/{jid}/prove"))["ok"])
            self.assertIn("test restore of Home failed", self.monitor(self.c)()["problems"][0])
            self.until(self.monitor(self.s), lambda d: any("test restore of Home on home failed" in p for p in d["problems"]))

    def test_keep_and_prove_encrypted(self):
        self.keep_and_prove("encrypted")

    def test_keep_and_prove_compact(self):
        self.keep_and_prove("compact")

    def test_keep_and_prove_readable(self):
        self.keep_and_prove("readable")

    def unusual(self, kind):
        self.pair()
        os.makedirs(f"{self.t}/host/docs/many/left")
        for i in range(1200):
            with open(f"{self.t}/host/docs/many/{'left/' if i % 2 else ''}{i}", "w") as f:
                f.write(str(i))
        job = {"name": "Home", "kind": kind, "paths": ["/docs"]}
        jid = self.ok(self.c.post("/client/jobs", json=job))["id"]
        self.assertEqual((r := self.run_job(jid))["status"], "ok", r)
        # Leaving a folder out on purpose makes its files disappear too, but that is no surprise.
        self.ok(self.c.put(f"/client/jobs/{jid}", json={**job, "excludes": ["left"]}))
        time.sleep(1.1)
        self.assertEqual((r := self.run_job(jid))["status"], "ok", r)
        time.sleep(2)
        self.assertEqual(self.monitor(self.c)()["problems"], [])
        for i in range(0, 1200, 2):
            os.rename(f"{self.t}/host/docs/many/{i}", f"{self.t}/host/docs/many/{i}.locked")
        time.sleep(1.1)
        self.assertEqual((r := self.run_job(jid))["status"], "ok", r)
        found = self.until(self.monitor(self.c), lambda d: d["problems"])["problems"]
        self.assertIn("600 files changed or disappeared in Home", found[0])
        if kind == "encrypted":
            self.assertEqual(len(self.ok(self.c.get("/client"))["unusual"]), 1)
            self.ok(self.c.post(f"/client/jobs/{jid}/fine"))
        else:
            client = self.client_on_server(lambda c: c["unusual"])
            self.until(self.monitor(self.s), lambda d: any("600 files" in p for p in d["problems"]))
            self.ok(self.s.post(f"/server/sources/{client['id']}.{client['unusual'][0]['src']}/fine"))
            self.assertEqual(self.ok(self.s.get("/server"))["clients"][0]["unusual"], [])
        self.until(self.monitor(self.c), lambda d: not d["problems"])

    def test_unusual_encrypted(self):
        self.unusual("encrypted")

    def test_unusual_compact(self):
        self.unusual("compact")

    def test_unusual_readable(self):
        self.unusual("readable")

    def test_viewing_readable(self):
        self.viewing("readable")

    def test_versions_encrypted(self):
        self.versions_and_changes("encrypted")

    def test_versions_readable(self):
        self.versions_and_changes("readable")

    def test_a_client_that_died_does_not_look_busy(self):
        self.pair()
        jid = self.ok(self.c.post("/client/jobs", json={"name": "a", "kind": "compact", "paths": ["/docs"]}))["id"]
        self.assertEqual((r := self.run_job(jid))["status"], "ok", r)
        client = self.client_on_server(lambda c: c["readable"])
        self.procs["client"].kill()
        self.procs["client"].wait()
        src = f"/server/sources/{client['id']}.{client['readable'][0]['id']}/leave-out"
        with sqlite3.connect(f"{self.t}/server/server.db", timeout=10) as db:
            db.execute("UPDATE clients SET last_status=replace(last_status, '\"status\": \"ok\"', '\"status\": \"running\"')")
        self.assertEqual(self.s.post(src, json={"patterns": ["sub"]}).status_code, 409)
        with sqlite3.connect(f"{self.t}/server/server.db", timeout=10) as db:
            db.execute("UPDATE clients SET last_seen=last_seen-1000")
        self.ok(self.s.post(src, json={"patterns": ["sub"]}))

    def test_missing_folder_fails_loudly(self):
        self.pair()
        jid = self.ok(self.c.post("/client/jobs", json={"name": "x", "kind": "readable", "paths": ["/nope"]}))["id"]
        r = self.run_job(jid)
        self.assertEqual(r["status"], "failed")
        self.assertIn("/nope", r["message"])

    def test_access_control(self):
        code = self.pair()
        self.assertEqual(self.c.post("/client/pair", json={"code": code}).status_code, 409)
        with httpx.Client(verify=False, timeout=20) as anon:
            for method, url in (("GET", "9443/api/server"), ("POST", "9443/api/server/invites"), ("GET", "9444/api/client"),
                                ("GET", "9444/api/client/files"), ("GET", "9444/api/client/recovery-key"),
                                ("GET", "9443/api/monitor"), ("GET", "9444/api/monitor"), ("POST", "9444/api/monitor/code"), ("POST", "9443/api/agent/report")):
                kw = {"json": {"name": "x", "jobs": []}} if method == "POST" else {}
                self.assertEqual(anon.request(method, f"https://127.0.0.1:{url}", **kw).status_code, 401, url)
            secret = json.loads(base64.urlsafe_b64decode(code))["s"]
            r = anon.post("https://127.0.0.1:9443/api/agent/pair", json={"secret": secret})
            self.assertEqual(r.status_code, 403)
            codes = [anon.post("https://127.0.0.1:9444/api/login", json={"password": "x"}).status_code for _ in range(6)]
            self.assertEqual(codes, [401] * 5 + [429])

    def test_recovery_after_client_dies(self):
        self.pair()
        self.roundtrip("encrypted")
        cid = self.ok(self.s.get("/server"))["clients"][0]["id"]
        src = f"/server/sources/{cid}"
        self.assertEqual(self.s.get(f"{src}/snapshots").status_code, 423)
        self.assertEqual(self.s.post(f"{src}/unlock", json={"recovery_key": "wrong"}).status_code, 400)
        self.ok(self.s.post(f"{src}/unlock", json={"recovery_key": f" {self.key}\n"}))
        snap = self.ok(self.s.get(f"{src}/snapshots"))[0]
        self.assertEqual((snap["name"], snap["paths"]), ("encrypted", ["/docs"]))
        self.check_files(self.s, src, snap["id"])
        z = self.s.get(f"{src}/{snap['id']}/download", params={"path": "/docs", "archive": "zip"})
        with zipfile.ZipFile(io.BytesIO(z.content)) as f:
            self.assertEqual([f.read(n) for n in f.namelist() if n.endswith("#1.txt")], [b"version one"])
        # Another browser signed in to the same server has to enter the key itself, and cannot lock this one.
        with httpx.Client(base_url=self.s.base_url, verify=False, timeout=40) as other:
            self.ok(other.post("/login", json={"password": PW}))
            self.assertEqual(other.get(f"{src}/snapshots").status_code, 423)
            self.assertEqual(other.get(f"{src}/{snap['id']}/download", params={"path": "/docs", "archive": "zip"}).status_code, 423)
            self.ok(other.post("/server/lock"))
            self.ok(self.s.get(f"{src}/snapshots"))
            self.ok(other.post(f"{src}/unlock", json={"recovery_key": self.key}))
            self.ok(other.get(f"{src}/snapshots"))
            self.ok(other.post("/logout"))
            self.assertEqual(other.get(f"{src}/snapshots").status_code, 401)
        self.ok(self.s.get(f"{src}/snapshots"))
        self.ok(self.s.post("/server/lock"))
        self.assertEqual(self.s.get(f"{src}/snapshots").status_code, 423)
        # A brand new machine takes over, and the old one is cut off.
        code = self.ok(self.s.post(f"/server/clients/{cid}/replace"))["code"]
        new, nd = self.start("client", 9445, HUB_DATA=f"{self.t}/client2", HUB_HOST_ROOT=f"{self.t}/host",
                             HUB_TARGETS=f"{self.t}/targets")
        self.setup_login(new, f"{self.t}/client2")
        self.assertEqual(new.post("/client/pair", json={"code": code}).status_code, 400)
        self.ok(new.post("/client/pair", json={"code": code, "recovery_key": self.key}))
        self.check_files(new, "/client/sources/remote", snap["id"])
        self.assertEqual(self.c.get("/client/sources/remote/snapshots").status_code, 400)

    def test_server_database_lost(self):
        self.pair()
        self.roundtrip("encrypted")
        s2, _ = self.start("server", 9446, HUB_DATA=f"{self.t}/server2", HUB_STORAGE=f"{self.t}/storage", HUB_STORE_PORT="8201",
                           HUB_HOST_ROOT=f"{self.t}/host", HUB_TARGETS=f"{self.t}/targets")
        self.setup_login(s2, f"{self.t}/server2")
        cid = self.ok(s2.get("/server"))["clients"][0]["id"]
        self.ok(s2.post(f"/server/sources/{cid}/unlock", json={"recovery_key": self.key}))
        self.assertEqual(len(self.ok(s2.get(f"/server/sources/{cid}/snapshots"))), 1)

    def test_schedule_runs_by_itself(self):
        self.pair()
        job = {"name": "s", "kind": "readable", "paths": ["/docs"]}
        jid = self.ok(self.c.post("/client/jobs", json=job))["id"]
        self.assertEqual(self.c.put(f"/client/jobs/{jid}", json={**job, "schedule": {"freq": "weekly"}}).status_code, 422)
        self.ok(self.c.put(f"/client/jobs/{jid}", json={**job, "schedule": {"freq": "daily", "time": "02:00"}}))
        time.sleep(6)
        d = self.ok(self.c.get("/client"))
        self.assertEqual(d["runs"], [])
        self.assertGreater(d["jobs"][0]["next"], time.time())
        # Pretend the schedule was set days ago, as if this machine had been off since.
        with sqlite3.connect(f"{self.cd}/client.db", timeout=10) as db:
            db.execute("UPDATE jobs SET schedule_set=0")
        time.sleep(12)
        self.assertEqual([r["status"] for r in self.ok(self.c.get("/client"))["runs"]], ["ok"])

    def monitor(self, c):
        code = json.loads(base64.urlsafe_b64decode(self.ok(c.post("/monitor/code"))["code"]))
        return lambda: self.ok(httpx.get(str(c.base_url) + "monitor", verify=False, headers={"Authorization": "Bearer " + code["t"]}))

    def until(self, get, check):
        for _ in range(100):
            d = get()
            if check(d):
                return d
            time.sleep(0.2)
        self.fail(d)

    def test_monitoring(self):
        self.pair()
        client, server = self.monitor(self.c), self.monitor(self.s)
        self.roundtrip("encrypted")
        d = self.until(client, lambda d: d["storage"])
        self.assertTrue(d["healthy"], d)
        self.assertTrue(d["jobs"][0]["last_success"])
        self.assertTrue(self.until(server, lambda d: d["clients"][0]["jobs"])["healthy"])
        # A failed job shows up on both sides.
        jid = self.ok(self.c.post("/client/jobs", json={"name": "bad", "kind": "encrypted", "paths": ["/nope"]}))["id"]
        self.run_job(jid)
        self.assertIn("bad failed", client()["problems"][0])
        self.until(server, lambda d: any("bad on home failed" in p for p in d["problems"]))
        # A scheduled job with no good backup since it was due is overdue.
        with sqlite3.connect(f"{self.cd}/client.db", timeout=10) as db:
            db.execute("UPDATE runs SET status='ok', finished=1 WHERE job=?", (jid,))
            db.execute("UPDATE jobs SET schedule_set=0, schedule=? WHERE id=?", ('{"freq":"hourly","every":1}', jid))
            db.execute("UPDATE runs SET started=? WHERE job=?", (time.time() + 60, jid))
        self.assertIn("bad is overdue", client()["problems"][0])
        # Storage alarm, set on the server and passed on to the client.
        self.ok(self.s.put("/monitor/settings", json={"storage_warn": 10}))
        self.until(server, lambda d: any("% full" in p for p in d["problems"]))
        self.until(client, lambda d: any("server storage is" in p for p in d["problems"]))
        self.procs["server"].kill()
        self.until(client, lambda d: any("Cannot reach" in p for p in d["problems"]))

    def test_quota(self):
        MIB = 1 << 20
        self.ok(self.s.put("/server/address", json={"address": "127.0.0.1"}))
        self.assertEqual(self.s.post("/server/invites", json={"name": "home", "quota": -5}).status_code, 422)
        code = self.ok(self.s.post("/server/invites", json={"name": "home", "quota": 20 * MIB}))["code"]
        self.ok(self.c.post("/client/pair", json={"code": code}))
        client, server = self.monitor(self.c), self.monitor(self.s)
        cid = self.ok(self.s.get("/server"))["clients"][0]["id"]
        # The client is told its quota, and nothing about the disk behind it.
        d = self.until(client, lambda d: d["storage"])
        self.assertEqual((d["storage"]["total"], d["storage"]["quota"], d["healthy"]), (20 * MIB, True, True))

        def add(name, mib):
            with open(f"{self.t}/host/docs/{name}", "wb") as f:
                f.write(os.urandom(mib * MIB))
        add("a", 5)
        jobs = [self.ok(self.c.post("/client/jobs", json={"name": k, "kind": k, "paths": ["/docs"]}))["id"] for k in ("readable", "encrypted")]
        for j in jobs:
            self.assertEqual(self.run_job(j)["status"], "ok")
        used = lambda: self.ok(self.s.get("/server"))["clients"][0]["used"]
        # An empty encrypted store already has about 1 MiB of folders.
        self.until(used, lambda n: 10 * MIB < n < 12 * MIB)
        # An unchanged readable backup takes next to nothing.
        time.sleep(1.1)
        self.assertEqual(self.run_job(jobs[0])["status"], "ok")
        time.sleep(2)
        self.assertLess(used(), 12 * MIB)
        # Too big for what is left: refused before anything is copied, and the older backups stay.
        add("b", 15)
        r = self.run_job(jobs[0])
        self.assertEqual((r["status"], "quota is full" in r["message"]), ("failed", True), r)
        self.assertEqual(len(self.ok(self.c.get(f"/client/sources/{jobs[0]}/snapshots"))), 2)
        os.remove(f"{self.t}/host/docs/b")
        add("c", 8)
        time.sleep(1.1)
        self.assertEqual(self.run_job(jobs[0])["status"], "ok")
        self.until(client, lambda d: any("quota is 9" in p for p in d["problems"]))
        self.until(server, lambda d: any("home's quota is 9" in p for p in d["problems"]))
        # Past the quota, encrypted backups stop too, but everything can still be restored.
        self.ok(self.s.put(f"/server/clients/{cid}/quota", json={"quota": 10 * MIB}))
        r = self.run_job(jobs[1])
        self.assertEqual((r["status"], "quota is full" in r["message"]), ("failed", True), r)
        self.until(client, lambda d: any("New backups have stopped" in p for p in d["problems"]))
        self.assertEqual(len(self.ok(self.c.get(f"/client/sources/{jobs[1]}/snapshots"))), 1)
        # Lifting it lets them run again straight away.
        self.ok(self.s.put(f"/server/clients/{cid}/quota", json={"quota": None}))
        time.sleep(1.1)  # dated folders are named to the second
        for j in jobs:
            r = self.run_job(j)
            self.assertEqual(r["status"], "ok", r)
        self.assertEqual(len(self.ok(self.c.get("/client/usage"))[0]), 2)
        self.assertGreater(sum(p["bytes"] for p in self.ok(self.c.get("/client/parts"))), 0)
        for private in ("usage", "parts"):
            self.assertEqual(httpx.get(f"https://127.0.0.1:9443/api/agent/{private}", verify=False).status_code, 401)
        self.assertEqual(httpx.get("https://127.0.0.1:9443/api/state", verify=False).json()["version"], None)

    def test_old_backups(self):
        self.pair()
        jid = self.ok(self.c.post("/client/jobs", json={"name": "r", "kind": "readable", "paths": ["/docs"]}))["id"]
        self.assertEqual((r := self.run_job(jid))["status"], "ok", r)
        client = self.ok(self.s.get("/server"))["clients"][0]
        top = f"{self.t}/storage/readable/home-{client['id']}/r-{client['readable'][0]['id']}"
        keep = f"/server/clients/{client['id']}/keep"
        now = self.ok(self.s.get(keep))
        self.assertEqual((now["enabled"], now["months"]), (True, 6))  # a new client
        self.ok(self.s.put(keep, json={**now, "enabled": False}))
        # Pretend there is a history: one backup a day for 300 days.
        first = os.listdir(top)[0]
        for d in range(1, 301):
            subprocess.run(["cp", "-al", f"{top}/{first}", top + "/" + time.strftime("%Y-%m-%d_%H%M%S", time.localtime(time.time() - d * 86400))], check=True)
        dated = lambda: [n for n in os.listdir(top) if n[0] == "2"]
        time.sleep(1.1)
        self.assertEqual((r := self.run_job(jid))["status"], "ok", r)
        time.sleep(2)
        self.assertEqual(len(dated()), 302)  # off means off
        would = self.ok(self.s.post(f"{keep}/preview", json=now))[0]
        self.assertEqual((would["total"], len(dated())), (302, 302))
        self.assertEqual(self.s.put(keep, json={**now, "recent": 0}).status_code, 422)
        self.ok(self.s.put(keep, json=now))
        self.until(dated, lambda names: len(names) == 302 - len(would["backups"]))
        self.assertFalse(set(would["backups"]) & set(dated()))
        self.assertIn(self.ok(self.c.get("/client"))["runs"][0]["snapshot"], dated())
        time.sleep(1.1)
        self.assertEqual((r := self.run_job(jid))["status"], "ok", r)
        # A client has no way to ask for any of this.
        self.assertEqual(self.c.put(keep, json=now).status_code, 404)
        self.assertEqual(httpx.put(f"https://127.0.0.1:9443/api{keep}", verify=False, json=now).status_code, 401)

    def test_server_notices_missing_client(self):
        self.pair()
        server = self.monitor(self.s)
        self.assertTrue(server()["healthy"])
        self.procs["client"].kill()
        self.until(server, lambda d: d["problems"] == ["home has stopped checking in"])

    def test_storage_service_restarts(self):
        self.pair()
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                with open(f"/proc/{pid}/cmdline") as f:
                    if f.read().startswith("rest-server"):
                        os.kill(int(pid), 9)
            except OSError:
                pass
        running = lambda: self.ok(self.s.get("/server"))
        self.until(running, lambda d: not d["store_running"])
        self.until(running, lambda d: d["store_running"])
        self.roundtrip("encrypted")
