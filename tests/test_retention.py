"""The trash can, and which old backups are removed. Mistakes here lose data."""
import datetime as dt, os, random, tempfile, unittest
from app import usage
from app.readable import STAMP, Readable, ReadableError
from app.retention import Keep, expired

NOW = dt.datetime(2027, 6, 30, 18, 0)


class Expired(unittest.TestCase):
    def test_a_year_of_backups(self):
        times = {i: NOW - dt.timedelta(hours=6 * i) for i in range(4 * 365)}
        keep = Keep()
        left = sorted(set(times) - expired(times, keep))
        self.assertEqual(left[:9], list(range(9)))  # all of the last two days
        self.assertTrue(all(NOW - times[i] <= keep.longest for i in left))
        days = {times[i].date() for i in left}
        self.assertTrue({NOW.date() - dt.timedelta(days=d) for d in range(14)} <= days)
        self.assertEqual({times[i].month for i in left}, {1, 2, 3, 4, 5, 6})
        self.assertLess(len(left), 40)

    def test_day_by_day_gives_the_same_as_all_at_once(self):
        """Thinning after every backup must not eat the ones meant to be kept for longer."""
        kept, keep = {}, Keep()
        for i in range(400, -1, -1):
            kept[i] = NOW - dt.timedelta(days=i)
            for x in expired(kept, keep):
                del kept[x]
        self.assertEqual(len({(t.year, t.month) for t in kept.values()}), 6)
        self.assertEqual(len([t for t in kept.values() if NOW - t < dt.timedelta(days=14)]), 14)

    def test_an_absent_machine_loses_nothing_more(self):
        times = {i: dt.datetime(2020, 1, 1) + dt.timedelta(days=i) for i in range(5)}
        self.assertEqual(expired(times, Keep()), set())
        self.assertEqual(expired({}, Keep()), set())

    def test_newest_always_stays(self):
        rnd = random.Random(1)
        for _ in range(200):
            times = {i: NOW - dt.timedelta(hours=rnd.randrange(20000)) for i in range(rnd.randrange(1, 30))}
            keep = Keep(recent=1, daily=rnd.randrange(3), weekly=rnd.randrange(3), monthly=rnd.randrange(3), months=rnd.randrange(1, 9))
            self.assertNotIn(max(times, key=lambda i: times[i]), expired(times, keep))


class Trash(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.src, self.r = f"{self.t}/src", Readable(f"{self.t}/store")
        os.makedirs(f"{self.src}/d/sub")

    def write(self, name, text):
        with open(f"{self.src}/{name}", "w") as f:
            f.write(text)

    def backup(self, days_ago):
        return self.r.backup([self.src + "/"], NOW - dt.timedelta(days=days_ago))[0]

    def read(self, n):
        with self.r.open_file(n["snapshot"], n["path"]) as f:
            return f.read().decode()

    def test_deleted_files_outlive_their_backups(self):
        for f in ("keep", "d/gone", "d/sub/deep", "twice"):
            self.write(f, f + " v1")
        os.symlink("nowhere", f"{self.src}/d/link")
        self.backup(300)
        self.write("d/gone", "newer v2")
        first = self.backup(299)
        for f in ("d/gone", "d/sub/deep", "d/link", "twice"):
            os.remove(f"{self.src}/{f}")
        os.rmdir(f"{self.src}/d/sub")
        self.backup(298)
        self.write("twice", "again")
        self.backup(297)
        os.remove(f"{self.src}/twice")
        self.write("brief", "only once")
        self.backup(296)
        os.remove(f"{self.src}/brief")
        self.backup(250)
        for _ in range(2):  # doing it again changes nothing
            self.r.collect_trash()
        names = lambda p: [(n["name"], n["type"]) for n in self.r.trash(p)]
        self.assertEqual(names("/"), [("d", "dir"), ("brief", "file"), ("twice", "file"), ("twice", "file")])
        self.assertEqual(sorted(names("/d")), [("gone", "file"), ("link", "symlink"), ("sub", "dir")])
        self.assertEqual([self.read(n) for n in self.r.trash("/")[1:]], ["only once", "again", "twice v1"])
        gone = next(n for n in self.r.trash("/d") if n["name"] == "gone")
        # No extra space while a backup holds it, and still there once none does.
        self.assertEqual(os.stat(self.r.path(gone["snapshot"], "/d/gone")).st_ino, os.stat(self.r.path(first, "/d/gone")).st_ino)
        self.assertLessEqual(usage.trash_size(f"{self.r.root}/Trash"), 4096)  # its own small marker file
        old = self.r.snapshots()
        self.r.remove(old[:-1])
        self.assertEqual(self.r.snapshots(), old[-1:])
        self.assertEqual(self.read(gone), "newer v2")
        self.assertGreater(usage.trash_size(f"{self.r.root}/Trash"), 4096)
        self.r.restore(gone["snapshot"], "/d/sub", f"{self.t}/out")
        self.assertTrue(os.path.exists(f"{self.t}/out/sub/deep"))
        # The purge time counts from the newest backup, not from today.
        self.assertEqual(self.r.old_trash(Keep().longest), [])
        self.backup(0)
        self.r.collect_trash()
        self.r.remove(["trash_" + d for d in self.r.old_trash(Keep().longest)])
        self.assertEqual(self.r.trash("/"), [])

    def test_removing_is_careful(self):
        self.write("a", "a")
        self.backup(2), self.backup(1)
        with self.assertRaises(ReadableError):
            self.r.remove(self.r.snapshots()[-1:])
        for bad in ("../src", "trash_../..", "Trash", ".", "trash_"):
            with self.assertRaises(ReadableError):
                self.r.remove([bad])
        self.assertEqual(len(self.r.snapshots()), 2)
        self.assertEqual(self.r.ls(self.r.snapshots()[0], "/")[-1]["name"], "a")

    def test_sizes_stay_right_after_removal(self):
        from app import server
        from app.core import DB
        db = DB(f"{self.t}/db", server.SCHEMA)
        for c in ("quota", "quota_base", "encrypted_bytes"):
            db.q(f"ALTER TABLE clients ADD COLUMN {c} INTEGER")
        db.q("INSERT INTO clients(id) VALUES('c')")
        u = usage.Usage(db, self.t, lambda cid: [("j", "j", self.r.root)], lambda: None)
        for day, name in ((9, "one"), (8, "two"), (7, "three")):
            with open(f"{self.src}/{name}", "wb") as f:
                f.write(os.urandom(1 << 20))
            if name == "three":
                os.remove(f"{self.src}/one")
            self.backup(day)
            self.r.collect_trash()
            u.measure("c")
        whole = lambda: usage.tree_size(self.r.root)
        self.assertAlmostEqual(u.used("c"), whole(), delta=100_000)
        self.r.remove(self.r.snapshots()[:2])
        u.measure("c")
        self.assertAlmostEqual(whole() / (1 << 20), 3, delta=.2)
        self.assertAlmostEqual(u.used("c"), whole(), delta=100_000)
