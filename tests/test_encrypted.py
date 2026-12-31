import base64, hashlib, os, socket, subprocess, tempfile, time, unittest
from app import certs
from app.encrypted import Restic, ResticError

MARKER = b"FINDME-plaintext-marker"


class Encrypted(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = tempfile.mkdtemp()
        cls.crt, key, ht = (f"{cls.t}/{n}" for n in ("c.pem", "k.pem", "htpasswd"))
        certs.create(cls.crt, key, "127.0.0.1")
        with open(ht, "w") as f:
            for u in ("alice", "bob"):
                f.write(f"{u}:{{SHA}}{base64.b64encode(hashlib.sha1((u + 'pw').encode()).digest()).decode()}\n")
        cls.srv = subprocess.Popen(
            ["rest-server", "--path", f"{cls.t}/store", "--listen", "127.0.0.1:8200", "--append-only",
             "--private-repos", "--htpasswd-file", ht, "--tls", "--tls-cert", cls.crt, "--tls-key", key],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", 8200), 1).close()
                break
            except OSError:
                time.sleep(0.05)
        cls.src = f"{cls.t}/src"
        os.makedirs(f"{cls.src}/sub")
        with open(f"{cls.src}/sub/we[i]rd *.txt", "wb") as f:
            f.write(MARKER)
        with open(f"{cls.src}/big.bin", "wb") as f:
            f.write(os.urandom(20_000_000))
        cls.r = cls.repo("alice", "alice")
        cls.r.init()
        cls.first, cls.warn = cls.r.backup([cls.src])

    @classmethod
    def tearDownClass(cls):
        cls.srv.terminate()
        cls.srv.wait()

    @classmethod
    def repo(cls, user, owner, password="secret", ca=True):
        return Restic(f"rest:https://{user}:{user}pw@127.0.0.1:8200/{owner}/", password,
                      cls.crt if ca else None)

    def test_incremental(self):
        self.assertEqual(self.warn, [])
        with open(f"{self.src}/big.bin", "r+b") as f:
            f.write(b"changed")
        s, _ = self.r.backup([self.src])
        self.assertLess(s["data_added"], self.first["data_added"] / 2)

    def test_browse_download_restore(self):
        path = f"{self.src}/sub/we[i]rd *.txt"
        sid = self.first["snapshot_id"]
        self.assertEqual([n["path"] for n in self.r.ls(sid, f"{self.src}/sub")], [path])
        p = self.r.open_file(sid, path)
        self.assertEqual(p.communicate()[0], MARKER)
        self.assertEqual(p.returncode, 0)
        self.r.restore(sid, path, f"{self.t}/out")
        with open(f"{self.t}/out{path}", "rb") as f:
            self.assertEqual(f.read(), MARKER)
        self.assertFalse(os.path.exists(f"{self.t}/out{self.src}/big.bin"))

    def test_skip_is_exact(self):
        for d in ("odd [1]*", "odd 1x"):
            os.makedirs(f"{self.t}/skip/{d}")
        s, _ = self.r.backup([f"{self.t}/skip"], skip=[f"{self.t}/skip/odd [1]*"])
        self.assertEqual([n["name"] for n in self.r.ls(s["snapshot_id"], f"{self.t}/skip")], ["odd 1x"])

    def test_disk_is_unreadable(self):
        seen = 0
        for d, _, files in os.walk(f"{self.t}/store"):
            for n in files:
                seen += 1
                with open(f"{d}/{n}", "rb") as f:
                    data = f.read()
                self.assertNotIn(MARKER, data)
                self.assertNotIn(b"big.bin", data)
        self.assertGreater(seen, 3)

    def test_client_cannot_delete(self):
        with self.assertRaisesRegex(ResticError, "refused"):
            self.r.forget(self.first["snapshot_id"])
        self.assertIn(self.first["snapshot_id"], [s["id"] for s in self.r.snapshots()])

    def test_isolation_and_wrong_key(self):
        for r in (self.repo("bob", "alice"), self.repo("alice", "alice", "wrong")):
            with self.assertRaises(ResticError):
                r.snapshots()

    def test_untrusted_certificate_fails_fast(self):
        r = self.repo("alice", "alice", ca=False)
        r.connect_timeout = 4
        for action in (r.snapshots, lambda: r.backup([self.src])):
            start = time.monotonic()
            with self.assertRaisesRegex(ResticError, "certificate"):
                action()
            self.assertLess(time.monotonic() - start, 10)

    def test_server_side_delete_works(self):
        r = Restic(f"{self.t}/local", "secret")
        r.init()
        s, _ = r.backup([f"{self.src}/sub"])
        r.forget(s["snapshot_id"])
        self.assertEqual(r.snapshots(), [])
