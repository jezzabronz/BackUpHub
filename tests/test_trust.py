"""Keeping backups for ever, unusual changes, test restores, disk checks and safe copies of databases."""
import datetime, hashlib, os, random, shutil, sqlite3, tempfile, threading, time, unittest
from app import databases, pins, proof, scrub, server, unusual
from app.compact import PREFIX, Shelf
from app.core import DB
from app.readable import Readable
from app.retention import Keep

CID, UID = "c" + "0" * 12, "0a0b0c0d"


class BaseTestCase(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t, True)
        self.db = DB(f"{self.t}/db", server.SCHEMA)
        os.makedirs(f"{self.t}/storage")

    def write(self, path, data=b"x"):
        path = f"{self.t}/{path}"
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path


class Unusual(BaseTestCase):
    def test_what_counts(self):
        for changed, files, before, want in ((14000, 90000, [200, 150, 180], 200), (900, 90000, [200, 150, 180], None), (499, 500, [], None),
                                             (600, 1000, [], 0), (400, 90000, [1, 1, 1], None), (600, 90000, [], None), (14000, 90000, [200], None),
                                             (900, 1000, [800, 850, 900, 910], None)):
            self.assertEqual(unusual.judge(changed, files, before), want, (changed, files, before))

    def test_stays_until_someone_has_looked(self):
        w, numbers = unusual.Watch(self.db), {"b": 10, "c": 20, "d": 9000, "e": 5}
        count = lambda old, new: (numbers[new], 10000)
        w.look(CID, UID, list("abc"), count)
        self.assertEqual(w.waiting(CID), [])
        w.look(CID, UID, list("abcd"), count)
        w.look(CID, UID, list("abcde"), count)
        self.assertEqual([(r["snapshot"], r["changed"]) for r in w.waiting(CID, UID)], [("d", 9000)])
        self.assertEqual(w.waiting(CID, "other"), [])
        w.fine(CID, UID)
        w.look(CID, UID, list("abcde"), count)
        self.assertEqual(w.waiting(CID), [])

    def test_old_news_is_not_news(self):
        w, numbers = unusual.Watch(self.db), {"b": 9000, "c": 5}
        w.look(CID, UID, list("abc"), lambda old, new: (numbers[new], 10000))
        self.assertEqual(w.waiting(CID), [])


class Pins(BaseTestCase):
    def test_compact_backups_stay(self):
        kept = pins.Pins(self.db)
        shelf = Shelf(self.db, f"{self.t}/storage", kept.of)
        shelf.ready(CID)
        repo, ids, now = shelf.job(CID, UID), [], datetime.datetime.now()
        plain = repo.backup
        for age in (900, 800, 0):
            self.write("host/home/a", str(age).encode())
            repo.backup = lambda *a, options, **k: plain(*a, options=[*options, "--time", f"{now - datetime.timedelta(age):%Y-%m-%d %H:%M:%S}"], **k)
            ids.append(repo.save("Home", f"{self.t}/host", [f"{self.t}/host/home"], [], lambda p: None, [])[0]["snapshot_id"])
        kept.add(CID, PREFIX + UID, ids[0], "before the move")
        self.assertEqual(shelf.tidy(CID, Keep(), {UID}), 0)  # held back
        self.assertEqual(shelf.tidy(CID, Keep()), 1)
        self.assertEqual({s["id"] for s in repo.snapshots()}, {ids[0], ids[2]})
        # Cleaning up gives backups new ids, and the mark has to follow.
        self.write("host/home/junk")
        names = shelf.leave_out(CID, UID, ["a"], True)["renamed"]
        kept.renamed(CID, PREFIX + UID, names)
        self.assertEqual(set(kept.of(CID, PREFIX + UID)), {names[ids[0]]})
        self.assertEqual(shelf.tidy(CID, Keep()), 0)

    def test_limit(self):
        kept = pins.Pins(self.db)
        for i in range(pins.MOST):
            self.assertTrue(kept.add(CID, "", str(i), ""))
        self.assertFalse(kept.add(CID, "", "more", ""))
        self.assertTrue(kept.add(CID, "", "1", "new note"))
        self.assertTrue(kept.add("other", "", "1", ""))


class Scrub(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.folder = f"{self.t}/storage/readable/home-{CID}/r-{UID}"
        self.s = scrub.Scrub(self.db, self.t, f"{self.t}/storage", lambda cid: [(UID, "r", self.folder)] if os.path.isdir(self.folder) else [])

    def damage(self, path):
        """Changes one byte, as a failing disk does: without a trace."""
        s = os.stat(path)
        with open(path, "r+b") as f:
            f.seek(s.st_size // 2)
            b = f.read(1)
            f.seek(s.st_size // 2)
            f.write(bytes([b[0] ^ 1]))
        os.utime(path, ns=(s.st_atime_ns, s.st_mtime_ns))

    def check(self):
        self.assertTrue(self.s.daily([CID], True))
        return self.s.last(CID)

    def test_normal_folders(self):
        for name in ("one", "é\n two"):
            self.write(f"src/{name}", os.urandom(5000))
        store = Readable(self.folder)
        store.backup(["--", f"{self.t}/src/"], datetime.datetime(2026, 1, 1))
        first = self.check()
        self.assertEqual((first["files"], first["damaged"]), (2, 0))
        store.backup(["--", f"{self.t}/src/"], datetime.datetime(2026, 1, 2))
        store.remove(["2026-01-01_000000"])  # the same file under another date is still known
        self.damage(store.path("2026-01-02_000000", "é\n two"))
        for _ in range(2):  # and it stays damaged
            r = self.check()
            self.assertEqual((r["damaged"], len(r["paths"])), (1, 1))
        self.assertIn("2026-01-02_000000", r["paths"][0])
        # A file that was really changed is a new file, which is not damage.
        self.write("src/one", b"other")
        store.backup(["--", f"{self.t}/src/"], datetime.datetime(2026, 1, 3))
        self.assertEqual(self.check()["damaged"], 1)

    def test_repositories_need_no_key(self):
        from app.encrypted import Restic
        self.write("host/a", os.urandom(300_000))
        for name, key in ((CID, "secret"), (CID + "-compact", None)):
            repo = Restic(f"{self.t}/storage/{name}", key)
            repo.init()
            repo.backup([f"{self.t}/host"])
        self.assertEqual(self.check()["damaged"], 0)
        packs = [os.path.join(d, f) for d, _, fs in os.walk(f"{self.t}/storage/{CID}/data") for f in fs]
        for p in packs:
            os.chmod(p, 0o600)
        self.damage(packs[0])
        self.assertEqual(self.check()["damaged"], 1)
        os.unlink(packs[0])  # nothing to worry about once it is gone
        self.assertEqual(self.check()["damaged"], 0)

    def test_a_share_each_day(self):
        for i in range(30):
            self.write(f"src/{i}", os.urandom(1000))
        Readable(self.folder).backup(["--", f"{self.t}/src/"], datetime.datetime(2026, 1, 1))
        self.s.least = 10_000
        seen = [self.s.run(CID)[0] for _ in range(3)]
        self.assertEqual(seen, [10, 10, 10])
        self.assertEqual(sqlite3.connect(self.s.file).execute("SELECT count(*) FROM files").fetchone()[0], 30)  # not the same ones again
        self.assertTrue(self.s.daily([CID]))
        at = self.s.last(CID)["at"]
        self.s.daily([CID])
        self.assertEqual(self.s.last(CID)["at"], at)  # once a day


class Proof(BaseTestCase):
    def prove(self, store, name, **options):
        return proof.run(store, name, time.time() + 5, ["/"], lambda p: (f"{self.t}/src{p}", p), random.Random(1), **options)

    def test_finds_what_is_wrong(self):
        for i in range(12):
            self.write(f"src/d{i % 3}/f{i}", os.urandom(2000))
        os.makedirs(f"{self.t}/src/empty")
        os.symlink("d0", f"{self.t}/src/link")
        store = Readable(f"{self.t}/r")
        name, _ = store.backup(["--", f"{self.t}/src/"])
        r = self.prove(store, name)
        self.assertEqual((r["ok"], r["files"] > 8, r["compared"]), (True, True, r["files"]), r)
        # An original that has changed since is no reason for an alarm, but a changed copy is.
        self.write("src/d0/f0", b"new")
        r = self.prove(store, name)
        self.assertTrue(r["ok"] and r["compared"] < r["files"], r)
        for i in range(1, 12):
            p = store.path(name, f"d{i % 3}/f{i}")
            s = os.stat(p)
            self.write(os.path.relpath(p, self.t), os.urandom(2000))
            os.utime(p, ns=(s.st_atime_ns, s.st_mtime_ns))
        r = self.prove(store, name)
        self.assertFalse(r["ok"])
        self.assertIn("came back different", r["message"])
        self.assertLessEqual(len(r["message"]), 500)

    def test_missing_folder(self):
        self.write("src/a")
        store = Readable(f"{self.t}/r")
        name, _ = store.backup(["--", f"{self.t}/src/"])
        with self.assertRaisesRegex(ValueError, "/gone is not in the backup"):
            proof.run(store, name, time.time(), ["/gone"], lambda p: (p, p))


class Sqlite(BaseTestCase):
    def setUp(self):
        super().setUp()
        databases.RESERVE = 0

    def make(self, path, wal, rows=2000):
        os.makedirs(os.path.dirname(f"{self.t}/{path}"), exist_ok=True)
        c = sqlite3.connect(f"{self.t}/{path}", check_same_thread=False)
        self.addCleanup(c.close)
        c.execute(f"PRAGMA journal_mode={'WAL' if wal else 'DELETE'}")
        c.execute("CREATE TABLE t(a INTEGER, b INTEGER)")
        c.executemany("INSERT INTO t VALUES(?,?)", [(0, 0)] * rows)
        c.commit()
        return c

    def test_while_in_use(self):
        busy = [self.make("host/app/wal.db", True), self.make("host/app/plain.sqlite3", False)]
        stop = threading.Event()

        def work(c):
            n = 0
            while not stop.is_set():  # both columns always change together
                n += 1
                try:
                    c.execute("UPDATE t SET a=?, b=?", (n, n))
                    c.commit()
                except sqlite3.OperationalError:
                    pass
                time.sleep(0.005)
        threads = [threading.Thread(target=work, args=(c,)) for c in busy]
        for x in threads:
            x.start()
        try:
            n, warnings = databases.export(f"{self.t}/out", f"{self.t}/host", [f"{self.t}/host/app"], [])
        finally:
            stop.set()
            for x in threads:
                x.join()
        self.assertEqual((n, warnings), (2, []))
        for name in ("wal.db", "plain.sqlite3"):
            c = sqlite3.connect(f"{self.t}/out/sqlite/app/{name}")
            self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(c.execute("SELECT count(*), count(DISTINCT a), min(a=b) FROM t").fetchone(), (2000, 1, 1))
            c.close()
            self.assertFalse(os.path.exists(f"{self.t}/out/sqlite/app/{name}-wal"))

    def test_left_by_a_crash_and_read_only(self):
        c = self.make("live/x.db", True)
        for end in ("", "-wal"):  # as a power cut leaves it: what was saved last is only in the log
            os.makedirs(f"{self.t}/host/app", exist_ok=True)
            shutil.copy(f"{self.t}/live/x.db{end}", f"{self.t}/host/app/x#1 %41?.db{end}")
        before = sorted(os.listdir(f"{self.t}/host/app"))
        n, warnings = databases.export(f"{self.t}/out", f"{self.t}/host", [f"{self.t}/host"], [])
        self.assertEqual((n, warnings), (1, []))
        self.assertEqual(sqlite3.connect(f"{self.t}/out/sqlite/app/x#1 %41?.db").execute("SELECT count(*) FROM t").fetchone()[0], 2000)
        self.assertEqual(sorted(os.listdir(f"{self.t}/host/app")), before)

    def test_choosing_and_updating(self):
        c = self.make("host/app/a.db", False)
        self.make("host/app/cache/b.db", False)
        self.write("host/app/notes.db", b"not a database")
        export = lambda *x: databases.export(f"{self.t}/out", f"{self.t}/host", [f"{self.t}/host"], *x)
        self.assertEqual(export(["cache"]), (1, []))
        target = f"{self.t}/out/sqlite/app/a.db"
        first = os.stat(target).st_ino
        export(["cache"])
        self.assertEqual(os.stat(target).st_ino, first)  # unchanged, so it was not written again
        c.execute("DELETE FROM t")
        c.commit()
        export(["cache"])
        self.assertEqual(sqlite3.connect(target).execute("SELECT count(*) FROM t").fetchone()[0], 0)
        self.assertEqual(export([]), (2, []))
        # A broken one keeps its last good copy, and says so.
        with open(f"{self.t}/host/app/a.db", "r+b") as f:
            f.seek(4096)
            f.write(os.urandom(8192))
        n, warnings = export([])
        self.assertEqual((n, len(warnings)), (2, 1), warnings)
        self.assertIn("/app/a.db", warnings[0])
        os.unlink(f"{self.t}/host/app/a.db")
        self.assertEqual(export([])[0], 1)
        self.assertFalse(os.path.exists(target))


class InABackup(BaseTestCase):
    """The copies have to end up in the backup, which needs our own folder to be on the disk that is backed up."""

    def test_databases_in_a_backup(self):
        from tests.test_e2e import E2E, PW
        e = E2E()
        self.addCleanup(e.doCleanups)
        os.environ.update(HUB_RESERVE="0")
        e.setUp()
        e.procs["client"].terminate()
        e.procs["client"].wait()
        os.rename(e.cd, f"{e.t}/host/hub")
        os.symlink(f"{e.t}/host/hub", e.cd)
        e.c, _ = e.start("client", 9444, HUB_DATA=f"{e.t}/host/hub", HUB_HOST_ROOT=f"{e.t}/host", HUB_TARGETS=f"{e.t}/targets")
        e.ok(e.c.post("/login", json={"password": PW}))
        e.pair()
        c = sqlite3.connect(f"{e.t}/host/docs/app.db")
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("CREATE TABLE t(a)")
        c.execute("INSERT INTO t VALUES('precious')")
        c.commit()  # and it stays open
        for kind in ("compact", "readable"):
            jid = e.ok(e.c.post("/client/jobs", json={"name": kind, "kind": kind, "paths": ["/docs"], "databases": True}))["id"]
            r = e.run_job(jid)
            self.assertEqual(r["status"], "ok", r)
            uid = next(j["uid"] for j in e.ok(e.c.get("/client"))["jobs"] if j["id"] == jid)
            got = e.c.get(f"/client/sources/{jid}/{r['snapshot']}/download", params={"path": f"/hub/exports/{uid}/sqlite/docs/app.db"})
            self.assertEqual(got.status_code, 200, got.text)
            with open(f"{self.t}/got.db", "wb") as f:
                f.write(got.content)
            self.assertEqual(sqlite3.connect(f"{self.t}/got.db").execute("SELECT a FROM t").fetchall(), [("precious",)])
            e.ok(e.c.delete(f"/client/jobs/{jid}"))
            self.assertFalse(os.path.exists(f"{e.t}/host/hub/exports/{uid}"))
