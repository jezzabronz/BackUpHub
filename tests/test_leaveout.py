"""Cleaning up must match exactly what rsync leaves out of a new backup."""
import datetime, os, subprocess, tempfile, unittest
from app import leaveout, tunnel
from app.readable import Readable

FILES = ["home/a/cache/x", "home/cache", "home/b/Cache/x", "home/b/x.db", "home/b/x.db-2026-01-02", "home/b/y.DB", "home/My App/Logs/1.log", "home/My App/Log", "home/[odd]/f", "home/o/f",
         "home/star*", "home/starry", "home/a/b/c/d.txt", "home/a/d.txt", "home/back\\slash", "home/.hidden/x", "home/node_modules/a/node_modules/b", "home/new\nline/x", "home/q1", "home/q12"]
PATTERNS = ["cache", "Cache/", "cache/", "*.db", "*.db-20??-??-??", "/home/My App/Logs", "/home/a", "My App/Logs", "home/a", "a/b", "[odd]", "[[]odd]", "star*", "star\\*", "/home/*/d.txt", "/home/**/d.txt", "**/d.txt", "a/**",
            "back\\slash", ".hidden", "node_modules", "/home/q?", "q[0-9]", "q[!1]*", "/home/b/***", "x", "/x", "b/*", "/home/a/b/"]


class LeaveOut(unittest.TestCase):
    def tree(self, top):
        return sorted(os.path.relpath(os.path.join(d, n), top) for d, ds, fs in os.walk(top) for n in ds + fs)

    def setUp(self):
        self.t = tempfile.mkdtemp()
        for f in FILES:
            os.makedirs(os.path.dirname(f"{self.t}/src/{f}"), exist_ok=True)
            with open(f"{self.t}/src/{f}", "w") as h:
                h.write(f)

    def test_same_as_rsync(self):
        for n, p in enumerate([[x] for x in PATTERNS] + [PATTERNS[:6]]):
            with open(f"{self.t}/rules", "w") as f:
                f.write(tunnel.rules(["/"], p, []))
            subprocess.run(["rsync", "-a", f"--exclude-from={self.t}/rules", f"{self.t}/src/", f"{self.t}/want{n}/"], check=True)
            store = Readable(f"{self.t}/store{n}")
            snap, _ = store.backup(["--", f"{self.t}/src/"])
            store.leave_out(leaveout.check(p), go=True)
            self.assertEqual(self.tree(store.path(snap)), self.tree(f"{self.t}/want{n}"), p)

    def test_all_backups_and_trash(self):
        store, T = Readable(f"{self.t}/s"), [datetime.datetime(2026, 1, d) for d in (1, 2, 3)]
        with open(f"{self.t}/src/home/b/x.db", "wb") as f:
            f.write(os.urandom(1 << 20))
        os.link(f"{self.t}/src/home/b/x.db", f"{self.t}/src/home/b/also")  # still kept under another name
        with open(f"{self.t}/src/home/big.db", "wb") as f:
            f.write(os.urandom(1 << 20))
        os.symlink("/etc", f"{self.t}/src/home/link.db")
        os.utime(f"{self.t}/src/home/b", (1e9, 1e9))
        for t in T[:2]:
            store.backup(["--", f"{self.t}/src/"], t)
        os.remove(f"{self.t}/src/home/big.db")
        store.backup(["--", f"{self.t}/src/"], T[2])
        store.collect_trash()
        os.sync()
        before = self.tree(store.root)
        seen = store.leave_out(["*.db"])
        self.assertEqual(self.tree(store.root), before)
        self.assertEqual((seen["backups"], seen["total"], seen["items"][0]["path"]), (4, 3, "/home/big.db"))
        self.assertAlmostEqual(seen["bytes"] / (1 << 20), 1, delta=0.05)
        self.assertEqual(store.leave_out(["*.db"], go=True)["bytes"], seen["bytes"])
        self.assertEqual([p for p in self.tree(store.root) if p.endswith(".db")], [])
        self.assertEqual(os.stat(store.path(store.snapshots()[0], "/home/b")).st_mtime, 1e9)
        self.assertEqual(os.path.getsize(store.path(store.snapshots()[0], "/home/b/also")), 1 << 20)
        self.assertTrue(os.path.exists("/etc/passwd"))

    def test_refuses_everything(self):
        for p in ([], ["  "], ["*"], ["/"], ["/**"], ["a", "*/*"], ["a\nb"], ["*.*"]):
            with self.assertRaises(ValueError):
                leaveout.check(p)

    def test_sharing_does_nothing_on_an_ordinary_disk(self):
        store = Readable(f"{self.t}/s")
        with open(f"{self.t}/src/one", "wb") as f:
            f.write(b"x" * 200_000)
        with open(f"{self.t}/src/two", "wb") as f:
            f.write(b"x" * 200_000)
        store.backup(["--", f"{self.t}/src/"])
        before = self.tree(store.root)
        store.squeeze()
        self.assertEqual([p for p in self.tree(store.root) if p != ".shared"], before)
