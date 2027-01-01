"""Choosing in the browser what a machine does and where its backups go, and machines that were set up before that."""
import os, shutil, sqlite3, subprocess, sys, time, unittest
import httpx
from app.encrypted import Restic
from tests.test_e2e import E2E as BaseTestCase, PW


class Setup(BaseTestCase):
    """Only the helpers of the other tests are wanted, not the tests."""

    def setUp(self):
        import tempfile
        self.t, self.procs = tempfile.mkdtemp(), {}
        for d in ("host/docs", "targets/usb"):
            os.makedirs(f"{self.t}/{d}")
        self.write("a.txt", "one")

    def write(self, name, text):
        with open(f"{self.t}/host/docs/{name}", "w") as f:
            f.write(text)

    def page(self, port):
        c = httpx.Client(base_url=f"https://127.0.0.1:{port}/api", verify=False, timeout=40)
        self.addCleanup(c.close)
        return c

    def machine(self, name, port, role="", **env):
        """A machine as docker-compose.yml starts it. Without a role, it asks."""
        os.makedirs(f"{self.t}/{name}-storage", exist_ok=True)
        log = open(f"{self.t}/{name}.log", "a")
        self.addCleanup(log.close)
        p = subprocess.Popen([sys.executable, "-m", "app"], stdout=log, stderr=log, env={
            **os.environ, "HUB_ROLE": role, "HUB_PORT": str(port), "HUB_SECOND_PORT": str(port + 1), "HUB_STORE_PORT": str(port + 2), "HUB_DATA": f"{self.t}/{name}",
            "HUB_STORAGE": f"{self.t}/{name}-storage", "HUB_HOST_ROOT": f"{self.t}/host", "HUB_TARGETS": f"{self.t}/targets", "HUB_HEARTBEAT": "1", "HUB_CONTACT_GRACE": "4", **env})
        self.procs[name] = p
        self.addCleanup(p.wait)
        self.addCleanup(p.terminate)
        c = self.page(port)
        self.state(c, lambda s: True)
        return c

    def state(self, c, want):
        for _ in range(200):
            try:
                s = c.get("/state")
                if s.status_code == 200 and want(s.json()):
                    return s.json()
            except httpx.TransportError:
                pass
            time.sleep(0.1)
        self.fail("it did not get there")

    def tearDown(self):
        for name in self.procs:
            with open(f"{self.t}/{name}.log") as f:
                text = f.read()
            self.assertNotIn("Traceback", text, text)

    def stop(self, name):
        self.procs[name].terminate()
        self.procs[name].wait(20)

    def role(self, c, role, want=None):
        self.ok(c.post("/role", json={"role": role}))
        return self.state(c, want or (lambda s: s["role"] == role))

    def storage(self, c, disk, folder="backuphub"):
        self.ok(c.post("/server/storage", json={"disk": disk, "folder": folder}))
        self.until(lambda: self.chosen(c), bool)

    def chosen(self, c):
        try:
            return not c.get("/server").json()["storage"]["problem"]
        except (httpx.TransportError, KeyError):
            return False

    def until(self, get, want, seconds=20):
        end = time.time() + seconds
        while time.time() < end:
            if want(x := get()):
                return x
            time.sleep(0.1)
        self.fail(f"still {x}")

    def join(self, server, client, **invite):
        if not self.ok(server.get("/server"))["address"]:
            self.ok(server.put("/server/address", json={"address": "127.0.0.1"}))
        code = self.ok(server.post("/server/invites", json={"name": "friend", **invite}))["code"]
        return self.ok(client.post("/client/pair", json={"code": code}))["recovery_key"]

    def run_on(self, c, job):
        run = self.ok(c.post(f"/client/jobs/{job}/run"))["run"]
        return self.until(lambda: next(r for r in self.ok(c.get("/client"))["runs"] if r["id"] == run), lambda r: r["status"] != "running")

    def test_everything_is_chosen_in_the_browser(self):
        c = self.machine("new", 9500)
        self.assertEqual(self.state(c, bool)["role"], "new")
        self.assertEqual(c.post("/role", json={"role": "client"}).status_code, 401)
        self.setup_login(c, f"{self.t}/new")
        cert = open(f"{self.t}/new/web.crt").read()
        s = self.role(c, "server")
        self.assertEqual((s["signed_in"], s["guided"], open(f"{self.t}/new/web.crt").read()), (True, True, cert))
        # Nothing can be stored before a disk is chosen, and it says so.
        o = self.ok(c.get("/server"))
        self.assertEqual((o["storage"]["chosen"], o["disk_total"]), (False, 0))
        self.assertEqual(c.put("/server/address", json={"address": "127.0.0.1"}).status_code, 503)
        disk = self.ok(c.get("/server/storage"))[0]
        self.assertTrue(disk["system"] and disk["free"] and not disk["found"], disk)
        self.assertEqual(c.post("/server/storage", json={"disk": "/etc"}).status_code, 409)
        with open(f"{disk['id']}/photo.jpg", "w"):
            pass
        self.assertIn("other files", c.post("/server/storage", json={"disk": disk["id"]}).json()["detail"])
        os.remove(f"{disk['id']}/photo.jpg")
        self.storage(c, disk["id"])
        # Becoming a client too: the same login, and the first page stays where it was.
        s = self.role(c, "both", lambda s: s["other_port"])
        self.assertEqual((s["role"], s["signed_in"], s["other_port"]), ("server", True, 9501))
        second = self.page(9501)
        self.assertEqual(self.state(second, bool)["role"], "client")
        self.ok(second.post("/login", json={"password": PW}))
        self.join(c, second)
        self.assertEqual(c.post("/role", json={"role": "client"}).status_code, 409)
        # It is all still so after a restart.
        self.stop("new")
        c = self.machine("new", 9500)
        self.ok(c.post("/login", json={"password": PW}))
        self.assertEqual(self.ok(c.get("/server"))["clients"][0]["name"], "friend")

    def test_machines_from_before_keep_everything(self):
        """Version 0.8 had the role in docker-compose.yml. The new file does not."""
        s, c = self.machine("s", 9510, "server"), self.machine("c", 9520, "client")
        self.setup_login(s, f"{self.t}/s")
        self.setup_login(c, f"{self.t}/c")
        self.assertEqual(s.post("/role", json={"role": "both"}).status_code, 409)
        self.join(s, c)
        jobs = [self.ok(c.post("/client/jobs", json={"name": k, "kind": k, "paths": ["/docs"]}))["id"] for k in ("readable", "encrypted")]
        for j in jobs:
            self.assertEqual(self.run_on(c, j)["status"], "ok")
        self.stop("s")
        self.stop("c")
        # As 0.8 left it: no mark and no record of the folder.
        os.remove(f"{self.t}/s-storage/.backuphub-storage")
        with sqlite3.connect(f"{self.t}/s/server.db") as db:
            db.execute("DELETE FROM settings WHERE k='storage'")
        # With the wrong folder mounted, it must not start afresh in there.
        os.makedirs(f"{self.t}/empty")
        s = self.machine("s", 9510, HUB_STORAGE=f"{self.t}/empty")
        self.ok(s.post("/login", json={"password": PW}))
        self.assertFalse(self.ok(s.get("/server"))["storage"]["chosen"])
        self.assertIn("not in that folder", s.post("/server/storage", json={"disk": f"{self.t}/empty"}).json()["detail"])
        self.assertEqual(os.listdir(f"{self.t}/empty"), [])
        self.stop("s")
        s, c = self.machine("s", 9510), self.machine("c", 9520)
        for x, role in ((s, "server"), (c, "client")):
            self.ok(x.post("/login", json={"password": PW}))
            self.assertEqual((self.state(x, bool)["role"], self.state(x, bool)["guided"]), (role, True))
        self.assertTrue(self.ok(s.get("/server"))["storage"]["chosen"])
        for j in jobs:
            self.assertEqual(self.run_on(c, j)["status"], "ok")
            self.assertEqual(len(self.ok(c.get(f"/client/sources/{j}/snapshots"))), 2)
        # The client becomes a server too, and keeps its page.
        self.assertEqual(self.role(c, "both", lambda s: s["other_port"])["role"], "client")
        self.assertEqual(len(self.ok(c.get("/client"))["jobs"]), 2)

    def test_a_missing_disk_gets_no_backups(self):
        s, c = self.machine("s", 9530, "server"), self.machine("c", 9540, "client")
        self.setup_login(s, f"{self.t}/s")
        self.setup_login(c, f"{self.t}/c")
        self.join(s, c)
        jobs = [self.ok(c.post("/client/jobs", json={"name": k, "kind": k, "paths": ["/docs"]}))["id"] for k in ("readable", "encrypted")]
        for j in jobs:
            self.assertEqual(self.run_on(c, j)["status"], "ok")
        self.until(lambda: self.ok(s.get("/server"))["clients"][0]["used"], bool)
        time.sleep(2)  # the second backup is measured as well
        used = self.ok(s.get("/server"))["clients"][0]["used"]
        os.rename(f"{self.t}/s-storage", f"{self.t}/unplugged")
        os.makedirs(f"{self.t}/s-storage")
        self.until(lambda: self.ok(s.get("/server"))["store_running"], lambda r: not r)
        for j in jobs:
            self.assertEqual(self.run_on(c, j)["status"], "failed")
        o = self.ok(s.get("/server"))
        self.assertIn("missing", o["storage"]["problem"])
        self.assertEqual((os.listdir(f"{self.t}/s-storage"), o["clients"][0]["used"]), ([], used))
        # Connected again.
        os.rmdir(f"{self.t}/s-storage")
        os.rename(f"{self.t}/unplugged", f"{self.t}/s-storage")
        self.until(lambda: self.ok(s.get("/server"))["store_running"], bool)
        for j in jobs:
            self.assertEqual(self.run_on(c, j)["status"], "ok")

    def encrypted_client(self, port):
        s, c = self.machine("s", port, "server"), self.machine("c", port + 10, "client")
        self.setup_login(s, f"{self.t}/s")
        self.setup_login(c, f"{self.t}/c")
        self.key = self.join(s, c, encrypted_only=True)
        self.cid = self.ok(s.get("/server"))["clients"][0]["id"]
        return s, c

    def test_encrypted_only(self):
        s, c = self.encrypted_client(9550)
        self.until(lambda: self.ok(c.get("/client"))["encrypted_only"], bool)
        job = {"name": "r", "kind": "readable", "paths": ["/docs"]}
        self.assertEqual(c.post("/client/jobs", json=job).status_code, 400)
        # A client that has been tampered with is refused by the server itself.
        with sqlite3.connect(f"{self.t}/c/client.db") as db:
            db.execute("INSERT INTO jobs(name,kind,paths,excludes,schedule,schedule_set,uid) VALUES('r','readable','[\"/docs\"]','[]','{\"freq\":\"off\"}',0,'0badc0de')")
        r = self.run_on(c, 1)
        self.assertEqual((r["status"], "only accepts encrypted" in r["message"]), ("failed", True), r)
        self.assertFalse(os.path.exists(f"{self.t}/s-storage/readable"))
        self.ok(s.put(f"/server/clients/{self.cid}/quota", json={"quota": None, "encrypted_only": False}))
        self.assertEqual(self.run_on(c, 1)["status"], "ok")

    def test_the_client_deletes_its_old_backups(self):
        s, c = self.encrypted_client(9570)
        job = self.ok(c.post("/client/jobs", json={"name": "e", "kind": "encrypted", "paths": ["/docs"]}))["id"]
        self.assertEqual(self.run_on(c, job)["status"], "ok")
        repo = Restic(f"{self.t}/s-storage/{self.cid}", self.key)
        # Older backups of the same job. The file in each is big enough to see its space come back.
        for days in (400, 300, 3, 3):
            with open(f"{self.t}/host/docs/big.bin", "wb") as f:
                f.write(os.urandom(3_000_000))
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - days * 86400))
            subprocess.run(["restic", "backup", "--tag", "e", "--time", when, "--no-cache", f"{self.t}/host/docs"], env=repo.env, check=True, stdout=subprocess.DEVNULL)
        os.remove(f"{self.t}/host/docs/big.bin")
        self.assertEqual(self.run_on(c, job)["status"], "ok")
        before = {x["id"] for x in repo.snapshots()}
        old = self.ok(c.get("/client/old"))
        self.assertEqual((old["total"], old["enabled"], old["next"]), (6, True, None))
        self.assertGreaterEqual(old["old"], 3)
        size = lambda: sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(f"{self.t}/s-storage/{self.cid}") for f in fs)
        big = size()
        self.ok(c.post("/client/old/delete"))
        done = self.until(lambda: self.ok(c.get("/client"))["thin"], lambda x: x.get("at") and not x["running"], 40)
        self.assertEqual((done["error"], done["count"]), (None, old["old"]))
        self.assertEqual(len(repo.snapshots()), 6 - old["old"])
        self.assertLess(size(), big - 6_000_000)
        repo._run("check", "--read-data")
        # Not again until the safety copy is gone, and backups go on as before.
        self.assertTrue(self.ok(c.get("/client/old"))["next"])
        self.assertEqual(self.run_on(c, job)["status"], "ok")
        # The server can put them back, without losing the one made since.
        self.assertTrue(self.ok(s.get("/server"))["clients"][0]["undo"])
        self.ok(s.post(f"/server/clients/{self.cid}/undo"))
        now = {x["id"] for x in repo.snapshots()}
        self.assertTrue(before < now and len(now) == 7, (len(before), len(now)))
        repo._run("check", "--read-data")

    def test_a_hacked_client_cannot_destroy_backups(self):
        s, c = self.encrypted_client(9590)
        job = self.ok(c.post("/client/jobs", json={"name": "e", "kind": "encrypted", "paths": ["/docs"]}))["id"]
        self.assertEqual(self.run_on(c, job)["status"], "ok")
        top = f"{self.t}/s-storage"
        with sqlite3.connect(f"{self.t}/c/client.db") as db:
            token = __import__("json").loads(db.execute("SELECT v FROM settings WHERE k='server'").fetchone()[0])["token"]
        bad = httpx.Client(base_url="https://127.0.0.1:9590/api/agent/thin", verify=False, headers={"Authorization": f"Bearer {token}"}, timeout=40)
        self.addCleanup(bad.close)
        files = [os.path.relpath(os.path.join(d, f), f"{top}/{self.cid}") for d, _, fs in os.walk(f"{top}/{self.cid}") for f in fs]
        path = lambda f: "repo/" + "/".join(p for i, p in enumerate(f.split("/")) if not (f.startswith("data/") and i == 1))
        self.assertEqual(bad.delete(path(files[0])).status_code, 403)  # not before it has started
        self.ok(bad.post("start"))
        for target in ("config", *(f for f in files if f.startswith("keys/")), f"../{self.cid}.undo-1/config", ""):
            self.assertEqual(bad.delete("repo/" + target).status_code // 100, 4, target)
        for f in files:
            if f.split("/")[0] in ("data", "index", "snapshots"):
                self.assertEqual(bad.delete(path(f)).status_code, 200, f)
        self.ok(bad.post("finish"))
        self.assertEqual(bad.post("start").status_code, 409)  # it cannot replace the safety copy either
        repo = Restic(f"{top}/{self.cid}", self.key)
        self.assertEqual(repo.snapshots(), [])
        self.ok(s.post(f"/server/clients/{self.cid}/undo"))
        self.assertEqual(len(repo.snapshots()), 1)
        repo._run("check", "--read-data")
        # Turned off on the server, it is not allowed at all.
        for n in os.listdir(top):
            if ".undo-" in n:
                shutil.rmtree(os.path.join(top, n))
        self.ok(s.put(f"/server/clients/{self.cid}/keep", json={"enabled": False}))
        self.assertEqual(bad.post("start").status_code, 409)


for name in [n for n in dir(BaseTestCase) if n.startswith("test_")]:
    setattr(Setup, name, None)
del BaseTestCase
