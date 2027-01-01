"""Measuring space, and cutting off a client that ignores its quota."""
import os, tempfile, time, unittest
from app import server, usage
from app.core import DB


class Usage(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.db = DB(f"{self.t}/db", server.SCHEMA)
        for c in ("quota", "quota_base", "encrypted_bytes", "keep"):
            self.db.q(f"ALTER TABLE clients ADD COLUMN {c} INTEGER")
        self.u = usage.Usage(self.db, self.t, lambda cid: [], lambda: None)

    def test_added_size(self):
        for d in ("one/d", "two/d"):
            os.makedirs(f"{self.t}/{d}")
        for name in ("one/d/same", "one/d/changed", "two/d/changed", "two/d/twin"):
            with open(f"{self.t}/{name}", "wb") as f:
                f.write(os.urandom(1 << 20))
        os.link(f"{self.t}/one/d/same", f"{self.t}/two/d/same")
        os.link(f"{self.t}/two/d/twin", f"{self.t}/two/d/twin2")
        os.sync()
        self.assertAlmostEqual(usage.tree_size(f"{self.t}/one") / (1 << 20), 2, delta=0.1)
        self.assertAlmostEqual(usage.added_size(f"{self.t}/two", f"{self.t}/one") / (1 << 20), 2, delta=0.1)

    def test_cut_off(self):
        G = 1 << 30
        add = lambda cid, quota, base, used: self.db.q("INSERT INTO clients(id,quota,quota_base,encrypted_bytes) VALUES(?,?,?,?)", cid, quota, base, used)
        add("unlimited", None, 0, 900 * G)
        add("just-over", 100 * G, 0, 101 * G)
        add("lowered", 10 * G, 100 * G, 100 * G)
        add("rogue", 100 * G, 0, 120 * G)
        add("unmeasured", 100 * G, 0, None)
        self.assertEqual(self.u.cut_off(), {"rogue"})

    def test_parts(self):
        self.u.readable_jobs = lambda cid: [("aa", "Photos", ""), ("bb", "Not measured", "")]
        self.db.q("INSERT INTO clients(id) VALUES('c')")
        self.assertEqual(self.u.parts("c"), [])
        self.db.q("UPDATE clients SET encrypted_bytes=5")
        for snapshot, size in (("one", 10), ("two", 3), (usage.TRASH, 2)):
            self.db.q("INSERT INTO sizes VALUES('c','aa',?,?)", snapshot, size)
        self.assertEqual([(p["name"], p["bytes"], p["backups"]) for p in self.u.parts("c")], [("Encrypted backups", 5, None), ("Photos", 13, 2), ("Trash can", 2, None)])
        self.assertEqual(sum(p["bytes"] for p in self.u.parts("c")), self.u.used("c"))

    def test_history_is_thinned(self):
        now = int(time.time() // 3600)
        with self.db.c:
            self.db.c.executemany("INSERT INTO history VALUES('',?,1)", [(h,) for h in range(now - 24 * 70, now)])
        self.u.closing.set()
        self.u._tick()
        self.assertAlmostEqual(len(self.u.history("")), 24 * 60 + 10, delta=3)
