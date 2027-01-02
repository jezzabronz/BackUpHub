"""Run with tests/cloud.sh, which brings the S3 server."""
import os, subprocess, tempfile, time
from app import cloud
from tests.test_e2e import E2E as EndToEnd, PW

HERE = subprocess.run(["hostname", "-i"], capture_output=True, text=True).stdout.split()[0]
S3 = f"https://{HERE}:9700"


class CloudTestCase(EndToEnd):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        d = cls.d = tempfile.mkdtemp()
        os.makedirs(f"{d}/store/mybucket")
        subprocess.run(["python", "-c", f"from app import certs; certs.create('{d}/crt', '{d}/key', '{HERE}')"], check=True)
        with open("/etc/ssl/certs/ca-certificates.crt") as a, open(f"{d}/crt") as b, open(f"{d}/all", "w") as out:
            out.write(a.read() + b.read())
        os.environ["SSL_CERT_FILE"] = f"{d}/all"  # for restic, so that it trusts this server
        cls.s3 = subprocess.Popen(["rclone", "serve", "s3", "--addr", f"{HERE}:9700", "--cert", f"{d}/crt", "--key", f"{d}/key", "--auth-key", "AKIDEXAMPLE0001,sesamesesame0001", f"{d}/store"],
                                  stderr=subprocess.DEVNULL)
        time.sleep(1.5)

    @classmethod
    def tearDownClass(cls):
        cls.s3.terminate()
        cls.s3.wait()
        super().tearDownClass()

    def place(self, **more):
        return {"url": S3, "bucket": "mybucket", "folder": self._testMethodName.replace("_", "-"), "key_id": "AKIDEXAMPLE0001", "secret": "sesamesesame0001", **more}

    def run_one(self, c, jid):
        run = self.ok(c.post(f"/client/jobs/{jid}/run"))["run"]
        return self.until(lambda: next(r for r in self.ok(c.get("/client"))["runs"] if r["id"] == run), lambda r: r["status"] != "running")

    def test_without_a_server(self):
        for wrong, word in (({"secret": "wrongwrongwrong1"}, "secret key"), ({"bucket": "nothere"}, "bucket"), ({"recovery_key": "x"}, "no backups")):
            r = self.c.put("/client/cloud", json=self.place(**wrong))
            self.assertEqual(r.status_code, 400)
            self.assertIn(word, r.text)
        self.assertEqual(self.c.post("/client/jobs", json={"name": "A", "kind": "cloud", "paths": ["/docs"]}).status_code, 409)
        made = self.ok(self.c.put("/client/cloud", json=self.place()))
        self.assertFalse(made["found"])
        self.assertNotIn("sesame", self.c.get("/client/cloud").text)
        with open(f"{self.t}/host/docs/cloudy.txt", "w") as f:
            f.write("above the clouds")
        jid = self.ok(self.c.post("/client/jobs", json={"name": "A", "kind": "cloud", "paths": ["/docs"]}))["id"]
        r = self.run_one(self.c, jid)
        self.assertEqual((r["status"], r["message"]), ("ok", ""))
        # Nothing readable lies at the company.
        self.assertEqual(subprocess.run(["grep", "-rl", "above the clouds", f"{self.d}/store"], capture_output=True).stdout, b"")
        for src in (str(jid), "cloud"):
            snaps = self.ok(self.c.get(f"/client/sources/{src}/snapshots"))
            self.assertEqual([s["id"] for s in snaps], [r["snapshot"]])
            self.assertEqual(self.c.get(f"/client/sources/{src}/{r['snapshot']}/download", params={"path": "/docs/cloudy.txt"}).text, "above the clouds")
        self.assertEqual(len(self.ok(self.c.get("/client/sources/cloud/search", params={"q": "cloudy"}))["files"]), 1)
        self.assertTrue(self.ok(self.c.post(f"/client/jobs/{jid}/prove"))["ok"])
        status = self.ok(self.c.get("/client"))
        self.assertEqual(status["problems"], [])
        self.assertGreater(self.ok(self.c.get("/client/cloud"))["size"], 0)
        # Leaving, or pointing somewhere else, is not possible while a job needs it. A new secret is.
        self.assertEqual(self.c.delete("/client/cloud").status_code, 409)
        self.assertEqual(self.c.put("/client/cloud", json=self.place(folder="other")).status_code, 409)
        self.assertEqual(self.c.put("/client/cloud", json=self.place(url="https://elsewhere.example", secret=None)).status_code, 422)
        self.assertTrue(self.ok(self.c.put("/client/cloud", json=self.place(secret=None)))["found"])
        # The machine is lost. A new one gets everything back with the key alone.
        new, _ = self.start("client", 9460, HUB_DATA=f"{self.t}/new", HUB_HOST_ROOT=f"{self.t}/host", HUB_TARGETS=f"{self.t}/targets")
        self.setup_login(new, f"{self.t}/new")
        self.assertIn("another recovery key", new.put("/client/cloud", json=self.place()).text)
        self.assertIn("does not open", new.put("/client/cloud", json=self.place(recovery_key="wrong")).text)
        self.assertTrue(self.ok(new.put("/client/cloud", json=self.place(recovery_key=made["recovery_key"])))["found"])
        self.assertEqual(new.get(f"/client/sources/cloud/{r['snapshot']}/download", params={"path": "/docs/cloudy.txt"}).text, "above the clouds")

    def test_old_ones_go_and_pinned_ones_stay(self):
        key = self.ok(self.c.put("/client/cloud", json=self.place()))["recovery_key"]
        e = cloud.Cloud({**self.place(region=""), "key": key})
        old = []
        for days in (900, 800, 700):
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - days * 86400))
            old.append(e.backup([f"{self.t}/host/docs"], tag="A", options=["--time", when, "--host", "x"])[0]["snapshot_id"])
        self.ok(self.c.put("/client/sources/cloud/pin", json={"snapshot": old[1], "keep": True, "note": "the move"}))
        self.assertEqual(self.c.put("/client/sources/cloud/pin", json={"snapshot": "ab" * 32, "keep": True}).status_code, 404)
        jid = self.ok(self.c.post("/client/jobs", json={"name": "A", "kind": "cloud", "paths": ["/docs"]}))["id"]
        r = self.run_one(self.c, jid)
        self.assertEqual(r["status"], "ok")
        left = {s["id"]: s["pinned"] for s in self.ok(self.c.get("/client/sources/cloud/snapshots"))}
        self.assertEqual(left, {old[1]: "the move", r["snapshot"]: None})
        self.assertEqual(self.ok(self.c.get("/client/cloud"))["last"]["count"], 2)
        e._run("check")

    def test_speed_limit_and_the_server_hears_nothing_secret(self):
        self.pair()
        self.ok(self.c.put("/client/cloud", json=self.place()))
        self.ok(self.c.put("/client/speed", json={"enabled": True, "mbit": 16}))
        with open(f"{self.t}/host/docs/big.bin", "wb") as f:
            f.write(os.urandom(10_000_000))
        jid = self.ok(self.c.post("/client/jobs", json={"name": "A", "kind": "cloud", "paths": ["/docs", "/gone-secret-name"], "excludes": ["hidden-pattern"]}))["id"]
        r = self.run_one(self.c, jid)
        self.assertEqual(r["status"], "failed")  # a folder is missing
        self.ok(self.c.put(f"/client/jobs/{jid}", json={"name": "A", "kind": "cloud", "paths": ["/docs"], "excludes": ["hidden-pattern"]}))
        seen = self.until(lambda: self.s.get("/server").text, lambda t: '"cloud' in t.replace("\\", "") and '"failed' in t.replace("\\", ""))
        self.assertNotIn("gone-secret-name", seen)
        self.assertNotIn("hidden-pattern", seen)
        started = time.time()
        r = self.run_one(self.c, jid)
        took = time.time() - started
        self.assertEqual((r["status"], r["message"]), ("ok", ""))
        self.assertTrue(4.5 < took < 40, took)


for name in dir(EndToEnd):
    if name.startswith("test_") and name not in vars(CloudTestCase):
        setattr(CloudTestCase, name, None)
del EndToEnd
