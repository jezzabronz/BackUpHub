"""A server and a client on one machine, and servers that back each other up."""
import os, time, unittest
from tests.test_e2e import E2E as BaseTestCase, PW


class Both(BaseTestCase):
    """Only the helpers of the other tests are wanted, not the tests."""

    def add_both(self, name, port, store, **env):
        main, data = self.start("both", port, HUB_DATA=f"{self.t}/{name}", HUB_SECOND_PORT=str(port + 1), HUB_STORAGE=f"{self.t}/{name}-storage",
                                HUB_STORE_PORT=str(store), HUB_HOST_ROOT=f"{self.t}/host", HUB_TARGETS=f"{self.t}/targets", **env)
        import httpx
        second = httpx.Client(base_url=f"https://127.0.0.1:{port + 1}/api", verify=False, timeout=40)
        self.addCleanup(second.close)
        self.until(lambda: self.up(second), bool)
        return main, second

    def up(self, c):
        import httpx
        try:
            return c.get("/state").status_code == 200
        except httpx.TransportError:
            return False

    def setUp(self):
        super().setUp()
        os.makedirs(f"{self.t}/mid-storage")

    def start_mid(self):
        ms, mc = self.add_both("mid", 9450, 8201)
        self.assertEqual([x.get("/state").json()["role"] for x in (ms, mc)], ["server", "client"])
        self.assertEqual([x.get("/state").json()["other_port"] for x in (ms, mc)], [9451, 9450])
        self.setup_login(ms, f"{self.t}/mid")
        self.setup_login(mc, f"{self.t}/mid/client")
        self.assertEqual(ms.get("/server").status_code, 200)  # signing in to one did not sign out of the other
        return ms, mc

    def pair_to(self, server, client):
        if not self.ok(server.get("/server"))["address"]:
            self.ok(server.put("/server/address", json={"address": "127.0.0.1"}))
        code = self.ok(server.post("/server/invites", json={"name": "m"}))["code"]
        return self.ok(client.post("/client/pair", json={"code": code}))["recovery_key"]

    def run_on(self, c, job):
        run = self.ok(c.post(f"/client/jobs/{job}/run"))["run"]
        return self.until(lambda: next(r for r in self.ok(c.get("/client"))["runs"] if r["id"] == run), lambda r: r["status"] != "running")

    def test_copies_to_another_server(self):
        ms, mc = self.start_mid()
        # A machine that backs up to mid, in both ways.
        pc, pd = self.start("client", 9460, HUB_DATA=f"{self.t}/pc", HUB_HOST_ROOT=f"{self.t}/host", HUB_TARGETS=f"{self.t}/targets")
        self.setup_login(pc, f"{self.t}/pc")
        key = self.pair_to(ms, pc)
        self.assertEqual(pc.post("/client/jobs", json={"name": "x", "kind": "copies"}).status_code, 400)  # not a server
        self.assertEqual(pc.post("/client/jobs", json={"name": "x", "kind": "readable"}).status_code, 422)  # no folders
        # mid sends its backups on to the far server.
        self.pair_to(self.s, mc)
        copy = self.ok(mc.post("/client/jobs", json={"name": "copy", "kind": "copies"}))["id"]
        r = self.run_on(mc, copy)
        self.assertEqual((r["status"], "no backups to copy" in r["message"]), ("failed", True), r)
        for kind in ("readable", "encrypted", "compact"):
            self.assertEqual(self.run_on(pc, self.ok(pc.post("/client/jobs", json={"name": kind, "kind": kind, "paths": ["/docs"]}))["id"])["status"], "ok")
        for text in ("two", "three"):
            with open(f"{self.t}/host/docs/v.txt", "w") as f:
                f.write(text)
            time.sleep(1.1)
            self.assertEqual(self.run_on(pc, 1)["status"], "ok")
            r = self.run_on(mc, copy)
            self.assertEqual(r["status"], "ok", r)
        # Only the newest was sent each time, so the far server has its own two dates and can show both versions.
        kept = {b["name"]: b["id"] for b in self.ok(mc.get("/client/readable"))}
        self.assertEqual(sorted(kept), ["m - compact (server copy)", "m - encrypted (server copy)", "m - readable (server copy)"])
        src = f"/client/sources/readable.{kept['m - readable (server copy)']}"
        snaps = self.ok(mc.get(f"{src}/snapshots"))
        self.assertEqual(len(snaps), 2)
        self.assertEqual([mc.get(f"{src}/{s['id']}/download", params={"path": "/docs/v.txt"}).text for s in snaps], ["three", "two"])
        # The encrypted copy is a whole repository that opens with its own key.
        from app.encrypted import Restic
        top = f"{self.t}/storage/readable"
        far = [os.path.join(top, a, b) for a in os.listdir(top) for b in os.listdir(os.path.join(top, a)) if b.startswith("m - encrypted")][0]
        newest = sorted(n for n in os.listdir(far) if n[0] == "2")[-1]
        self.assertEqual(len(Restic(f"{far}/{newest}", key).snapshots()), 1)
        far = far.replace("m - encrypted", "m - compact").rsplit("-", 1)[0] + "-" + kept["m - compact (server copy)"]
        newest = sorted(n for n in os.listdir(far) if n[0] == "2")[-1]
        self.assertEqual(len(Restic(f"{far}/{newest}", None).snapshots()), 1)
        Restic(f"{far}/{newest}", None)._run("check")
        # Nothing at the far end counts as its own, so copying back would send nothing round in circles.
        from app import copies
        self.assertEqual(copies.parts(f"{self.t}/storage", f"{self.t}/server"), [])
        # A copies job stays one.
        self.assertEqual(mc.put(f"/client/jobs/{copy}", json={"name": "x", "kind": "readable", "paths": ["/docs"]}).status_code, 400)
        self.ok(mc.put(f"/client/jobs/{copy}", json={"name": "renamed", "kind": "copies", "schedule": {"freq": "daily", "time": "04:00"}}))

    def test_existing_machines_keep_their_place(self):
        """A client that becomes a server too keeps its page, login and jobs where they were."""
        self.pair()
        jid = self.ok(self.c.post("/client/jobs", json={"name": "r", "kind": "readable", "paths": ["/docs"]}))["id"]
        self.assertEqual(self.run_job(jid)["status"], "ok")
        self.procs["client"].terminate()
        self.procs["client"].wait()
        first, second = self.both_over_client()
        self.ok(first.post("/login", json={"password": PW}))
        self.assertEqual((first.get("/state").json()["role"], second.get("/state").json()["role"]), ("client", "server"))
        self.assertEqual(self.ok(first.get("/client"))["jobs"][0]["name"], "r")
        self.assertEqual(self.run_on(first, jid)["status"], "ok")
        self.assertTrue(os.path.exists(f"{self.t}/client/server/server.db"))
        # One dying takes the other with it, so that Docker starts both again.
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                with open(f"/proc/{pid}/environ") as f, open(f"/proc/{pid}/cmdline") as g:
                    if "HUB_PORT=9445" in f.read() and "app" in g.read().split("\0"):
                        os.kill(int(pid), 9)
            except OSError:
                pass
        self.procs["both"].wait(20)

    def both_over_client(self):
        import httpx
        first, _ = self.start("both", 9444, HUB_DATA=f"{self.t}/client", HUB_SECOND_PORT="9445", HUB_STORAGE=f"{self.t}/mid-storage", HUB_STORE_PORT="8202",
                              HUB_HOST_ROOT=f"{self.t}/host", HUB_TARGETS=f"{self.t}/targets")
        second = httpx.Client(base_url="https://127.0.0.1:9445/api", verify=False, timeout=40)
        self.addCleanup(second.close)
        self.until(lambda: self.up(second), bool)
        return first, second


for name in [n for n in dir(BaseTestCase) if n.startswith("test_")]:
    setattr(Both, name, None)
del BaseTestCase
