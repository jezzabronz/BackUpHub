"""Compact storage on the server: retention, trash can, cleaning up and moving from normal folders."""
import datetime, os, subprocess, tempfile, threading, time, unittest
from app import history, server
from app.compact import END, Shelf, merge_trash
from app.core import DB
from app.encrypted import ResticError
from app.readable import Readable
from app.retention import Keep

CID, UID, DAY = "c" + "0" * 12, "0a0b0c0d", datetime.timedelta(days=1)


class Compact(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.host, self.now = f"{self.t}/host", datetime.datetime.now().replace(microsecond=0)
        os.makedirs(f"{self.t}/storage")
        self.db = DB(f"{self.t}/db", server.SCHEMA)
        self.shelf = Shelf(self.db, f"{self.t}/storage")
        self.write("home/same.txt", "same")

    def write(self, name, text):
        os.makedirs(os.path.dirname(f"{self.host}/{name}"), exist_ok=True)
        with open(f"{self.host}/{name}", "w") as f:
            f.write(text)

    def backup(self, age=0, uid=UID, excludes=(), name="Home, sweet", skip=()):
        self.shelf.ready(CID)
        repo = self.shelf.job(CID, uid)
        if age:  # the client cannot choose this, so the test adds it where the command is made
            plain = repo.backup
            repo.backup = lambda *a, options, **k: plain(*a, options=[*options, "--time", f"{self.now - age * DAY}"], **k)
        summary, warnings = repo.save(name, self.host, [f"{self.host}/home"], excludes, lambda p: None, skip)
        self.assertEqual(warnings, [])
        return summary["snapshot_id"]

    def names(self, snap, path="/home", uid=UID):
        return [n["name"] for n in self.shelf.job(CID, uid).ls(snap, path)]

    def trash(self, uid=UID):
        e = self.shelf.job(CID, uid)
        return merge_trash(history.Differ().deleted(e, "x", e.listing(), str), e, {})

    def test_waits_while_something_else_reads(self):
        for age in (900, 0):
            self.write("home/a", str(age))
            self.backup(age)
        repo = self.shelf.job(CID, UID)
        # A backup that is being sent holds a lock for as long as it lasts.
        other = subprocess.Popen([*repo.base, "backup", "--stdin", "--host", "x"], env=repo.env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        self.addCleanup(other.wait)
        locks = f"{self.shelf.path(CID)}/locks"
        while not os.listdir(locks):
            time.sleep(0.05)
        threading.Timer(4, other.stdin.close).start()
        started = time.time()
        repo._run("check")
        self.assertGreater(time.time() - started, 2)
        self.assertEqual(self.shelf.tidy(CID, Keep()), 1)

    def test_paths_excludes_and_sharing(self):
        for n in ("cache/x", "keep/cache/y", "skip/z", "deep/a.log"):
            self.write("home/" + n, n)
        big = os.urandom(3_000_000)
        for n in ("one.bin", "deep/two.bin"):
            with open(f"{self.host}/home/{n}", "wb") as f:
                f.write(big)
        s = self.backup(excludes=["/home/cache", "*.log"], skip=[f"{self.host}/home/skip"])
        self.assertEqual(self.names(s), ["deep", "keep", "one.bin", "same.txt"])
        self.assertEqual((self.names(s, "/home/keep"), self.names(s, "/home/deep")), (["cache"], ["two.bin"]))
        self.backup(uid="11111111")
        self.shelf.measure(CID)
        jobs = self.shelf.jobs(CID)
        self.assertEqual([(j["uid"], j["name"], j["backups"]) for j in jobs], [(UID, "Home  sweet", 1), ("11111111", "Home  sweet", 1)])
        self.assertLess(sum(j["bytes"] for j in jobs), 4_500_000)  # with about 1 MB of folders, and the random file once
        self.assertGreater(min(j["bytes"] for j in jobs), 1_000_000)
        self.shelf.job(CID, UID).restore(s, "/home/same.txt", f"{self.t}/out")
        self.assertTrue(os.path.exists(f"{self.t}/out/home/same.txt"))

    def test_old_backups_go_and_deleted_files_stay_in_the_trash(self):
        odd = "gone $HOME [1]* .txt "
        self.write("home/" + odd, "odd"); self.write("home/dir/a", "a"); self.write("home/dir/b", "b"); self.write("home/edit", "1")
        self.backup(40)
        os.remove(f"{self.host}/home/{odd}"); os.remove(f"{self.host}/home/dir/a"); os.remove(f"{self.host}/home/dir/b"); os.rmdir(f"{self.host}/home/dir"); self.write("home/edit", "22")
        self.backup(39)
        last = self.backup()
        keep = Keep(recent=1, daily=1, weekly=0, monthly=0, months=6)
        self.assertEqual([(j["total"], len(j["backups"])) for j in self.shelf.old(CID, keep)], [(3, 2)])
        self.assertEqual(self.shelf.tidy(CID, Keep(enabled=False)), 0)
        self.shelf.tidy(CID, keep)
        e = self.shelf.job(CID, UID)
        self.assertEqual([s["id"] for s in e.listing()], [last])
        gone = self.trash()
        self.assertEqual(set(gone), {"/home/" + odd, "/home/dir/a", "/home/dir/b"})  # not edit, which still exists
        when, snap = gone["/home/" + odd]
        self.assertAlmostEqual(when, (self.now - 39 * DAY).timestamp(), delta=2)
        self.assertEqual(e.open_file(snap, "/home/" + odd).communicate()[0], b"odd")
        self.assertEqual(os.listdir(f"{self.t}/storage"), [CID + END])
        self.assertEqual(self.shelf.tidy(CID, keep), 0)
        self.assertEqual(self.shelf.tidy(CID, keep.model_copy(update={"months": 1})), 1)  # deleted longer ago than that
        self.assertEqual(self.trash(), {})
        e._run("check")

    def test_a_client_cannot_age_real_backups(self):
        real = [self.backup()]
        self.shelf.measure(CID)
        real.append(self.backup(excludes=["nothing"]))
        self.shelf.measure(CID)
        for age in (-4000, 30, 400):  # far in the future, and made to look older than they are
            self.backup(age)
        keep = Keep(recent=2, daily=1, weekly=1, monthly=1, months=6)
        self.assertEqual([j["backups"] for j in self.shelf.old(CID, keep)], [[]])
        self.shelf.tidy(CID, keep)
        self.assertLessEqual(set(real), {s["id"] for s in self.shelf.job(CID, UID).listing()})

    def test_leave_out(self):
        self.write("home/node_modules/x", "x" * 5000); self.write("home/a/node_modules/y", "y"); self.write("home/.cache/z", "z"); self.write("home/a/.cache", "keep")
        other = self.backup(uid="11111111")
        self.backup(3); self.backup(excludes=["node_modules"])
        patterns = ["node_modules", "/home/.cache"]
        before = {s["time"] for s in self.shelf.job(CID, UID).listing()}
        seen = self.shelf.leave_out(CID, UID, patterns)
        self.assertEqual((seen["backups"], seen["total"]), (2, 3))
        self.assertEqual([i["path"] for i in seen["items"]], ["/home/node_modules", "/home/.cache", "/home/a/node_modules"])
        self.assertIn("/home/node_modules/x", self.trash())
        self.shelf.leave_out(CID, UID, patterns, go=True)
        listing = self.shelf.job(CID, UID).listing()
        self.assertEqual({s["time"] for s in listing}, before)
        for s in listing:
            self.assertEqual((self.names(s["id"]), self.names(s["id"], "/home/a")), (["a", "same.txt"], [".cache"]))
        self.assertEqual(self.trash(), {})
        self.assertIn("node_modules", self.names(other, uid="11111111"))  # only the chosen job
        ages = {s["id"]: t for j in self.shelf.old(CID, Keep()) for t, s in j["made"]}
        self.assertEqual({round(t.timestamp()) for i, t in ages.items() if i != other}, {round(t) for t in before})
        self.assertEqual(self.shelf.leave_out(CID, UID, patterns)["backups"], 0)

    def test_from_normal_folders(self):
        store = Readable(f"{self.t}/store")
        self.write("home/été", "é"); os.chmod(f"{self.host}/home/été", 0o640); os.chown(f"{self.host}/home/été", 1234, 1234); self.write("home/gone", "gone"); self.write("home/edit", "1")
        os.symlink("été", f"{self.host}/home/link"); os.utime(f"{self.host}/home/été", (1e9, 1e9))
        dates = [store.backup(["--", self.host + "/"], self.now - n * DAY)[0] for n in (9,)]
        os.remove(f"{self.host}/home/gone"); self.write("home/edit", "22")
        dates.append(store.backup(["--", self.host + "/"], self.now - 8 * DAY)[0])
        store.collect_trash()
        self.assertEqual(self.shelf.missing(CID, UID, store), [*dates, dates[1]])
        self.assertEqual(self.shelf.convert(CID, UID, "Home", store), 3)
        self.assertEqual((self.shelf.convert(CID, UID, "Home", store), self.shelf.missing(CID, UID, store)), (0, []))
        e = self.shelf.job(CID, UID)
        new, old = e.listing()
        self.assertEqual([old["time"], new["time"]], [(self.now - n * DAY).timestamp() for n in (9, 8)])
        for s, d in ((old, dates[0]), (new, dates[1])):
            e.restore(s["id"], "/", f"{self.t}/r-{d}")
            p = subprocess.run(["rsync", "-aHAXnci", "--delete", f"{store.root}/{d}/", f"{self.t}/r-{d}/"], capture_output=True, text=True)
            self.assertEqual([x for x in p.stdout.splitlines() if not x.startswith(".d")], [], p.stderr)
        self.assertEqual(list(self.trash()), ["/home/gone"])
        # The client's next backup follows on, and its times are still those of the folders.
        os.utime(f"{self.host}/home/same.txt")
        self.backup()
        self.assertEqual(len(self.shelf.job(CID, UID).listing()), 3)
        self.assertEqual([round((self.now - t).total_seconds() / 86400) for j in self.shelf.old(CID, Keep()) for t, _ in j["made"]], [9, 8, 0])

    def test_a_full_disk_stops_the_copy(self):
        store = Readable(f"{self.t}/store")
        store.backup(["--", self.host + "/"], self.now)
        from unittest import mock
        with mock.patch("app.compact._room", return_value=(1, 2)), self.assertRaisesRegex(ResticError, "nearly full"):
            self.shelf.convert(CID, UID, "Home", store)
        self.assertEqual(self.shelf.job(CID, UID).listing(), [])
