import os, tempfile, time, unittest
from unittest import mock
from app import history
from app.encrypted import Restic
from app.readable import Readable


def snap(i, t, name="j", paths=("/d",)):
    return {"id": i, "time": t, "name": name, "paths": list(paths)}


class History(unittest.TestCase):
    def test_only_neighbours_of_the_same_job_are_compared(self):
        s = [snap("a1", 1), snap("b1", 2, "other"), snap("a2", 3), snap("b2", 4, "other"), snap("a3", 5), snap("c", 6, paths=["/x"])]
        self.assertEqual([(o["id"], n["id"]) for o, n in history.pairs(s, 0)], [("a2", "a3"), ("b1", "b2"), ("a1", "a2")])
        self.assertEqual([(o["id"], n["id"]) for o, n in history.pairs(s, 5)], [("a2", "a3")])

    def test_changes_are_merged_and_remembered(self):
        e = mock.Mock()
        e.diff.side_effect = lambda old, new: {"2": [["/h/f", "new"], ["/h/g", "replaced"]], "3": [["/h/f", "replaced"], ["/h/g", "deleted"]]}[new]
        d, s = history.Differ(), [snap("1", 1), snap("2", 2), snap("3", 3)]
        for _ in range(2):
            got, compared = d.changes(e, "x", s, 0, lambda p: p[2:])
            self.assertEqual((got, compared), ({"/f": {"what": "replaced", "time": 3, "times": 2}, "/g": {"what": "deleted", "time": 3, "times": 2}}, 2))
        self.assertEqual(e.diff.call_count, 2)

    def test_folder(self):
        c = lambda what, t: {"what": what, "time": t, "times": 1}
        ch = {"/a/x": c("replaced", 1), "/a/b/y": c("deleted", 5), "/a/b/n": c("new", 9), "/ab/z": c("replaced", 2)}
        top = history.folder(ch, "/", False)
        self.assertEqual([(f["path"], f["count"], f["time"]) for f in top["folders"]], [("/a", 2, 5), ("/ab", 1, 2)])
        a = history.folder(ch, "/a", True)
        self.assertEqual(([f["count"] for f in a["folders"]], [f["path"] for f in a["files"]]), ([2], ["/a/x"]))
        self.assertEqual([f["path"] for f in history.folder(ch, "/", False, "Y")["files"]], ["/a/b/y"])
        many = {f"/{i}": c("replaced", i) for i in range(history.SHOWN + 3)}
        self.assertEqual((len(history.folder(many, "/", False)["files"]), history.folder(many, "/", False)["more"]), (history.SHOWN, 3))

    def test_same_version_is_counted_once(self):
        v = lambda m: {"size": 1, "mtime": m}
        got = history.distinct([snap("1", 1), snap("2", 2), snap("3", 3), snap("4", 4)], {"1": v(7), "2": v(7), "4": v(8), "gone": v(9)})
        self.assertEqual([(g["snapshot"], g["first"], g["last"], g["backups"]) for g in got], [("4", 4, 4, 1), ("2", 1, 2, 2)])


class BothEngines(unittest.TestCase):
    """The two kinds of storage must give the same answers about the same files."""

    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.src = f"{self.t}/src"
        os.makedirs(f"{self.src}/sub")
        os.makedirs(f"{self.src}/turns")
        for f in ("same", "changed", "gone", "mode", "odd [1]*", "sub/é #1", "turns/in"):
            self.write(f, "one")

    def write(self, name, text):
        with open(f"{self.src}/{name}", "w") as f:
            f.write(text)

    def change(self):
        for f in ("changed", "odd [1]*", "sub/é #1"):
            self.write(f, "second")
        self.write("added", "x")
        os.remove(f"{self.src}/gone")
        os.chmod(f"{self.src}/mode", 0o600)
        os.remove(f"{self.src}/turns/in")
        os.rmdir(f"{self.src}/turns")
        self.write("turns", "now a file")

    def check(self, e, a, b, turned):
        self.assertEqual({p[len(self.src) + 1:]: w for p, w in e.diff(a, b)},
                         {"changed": "replaced", "odd [1]*": "replaced", "sub/é #1": "replaced", "added": "new", "gone": "deleted", **turned})
        self.assertEqual(e.diff(b, b), [])
        for f, sizes in (("odd [1]*", {a: 3, b: 6}), ("sub/é #1", {a: 3, b: 6}), ("gone", {a: 3}), ("added", {b: 1}), ("turns", {b: 10}), ("nope", {}), ("sub", {})):
            got = e.versions(f"{self.src}/{f}")
            self.assertEqual({k: v["size"] for k, v in got.items()}, sizes, f)
        v = e.versions(f"{self.src}/changed")
        self.assertAlmostEqual(v[b]["mtime"], os.stat(f"{self.src}/changed").st_mtime, places=3)
        self.assertLess(v[a]["mtime"], v[b]["mtime"])

    def test_readable(self):
        e = Readable(f"{self.t}/store")
        a, _ = e.backup(["--relative", "--", self.src])
        time.sleep(1.1)
        self.change()
        b, _ = e.backup(["--relative", "--", self.src])
        self.check(e, a, b, {"turns": "new", "turns/in": "deleted"})

    def test_encrypted(self):
        e = Restic(f"{self.t}/repo", "x")
        e.init()
        a = e.backup([self.src])[0]["snapshot_id"]
        time.sleep(0.05)
        self.change()
        # restic does not list what was in a folder that a file has replaced.
        self.check(e, a, e.backup([self.src])[0]["snapshot_id"], {"turns": "replaced"})
