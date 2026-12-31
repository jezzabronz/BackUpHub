import os, tempfile, threading, unittest
from unittest import mock
from app import convert
from app.encrypted import Restic
from app.readable import Readable, ReadableError


class Convert(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        os.makedirs(f"{self.t}/host/d")
        with open(f"{self.t}/host/d/a", "w") as f:
            f.write("hello")
        os.chmod(f"{self.t}/host/d/a", 0o640)
        os.chown(f"{self.t}/host/d/a", 1234, 1234)
        self.repo = Restic(f"{self.t}/repo", "x")
        self.repo.init()
        self.id = self.repo.backup([f"{self.t}/host/d"])[0]["snapshot_id"]
        self.store = Readable(f"{self.t}/store/job")

    def go(self, stop=False, progress=lambda p: None):
        e = threading.Event()
        if stop:
            e.set()
        return convert.convert(self.repo, {self.id}, self.store, f"{self.t}/host", progress, e)

    def test_keeps_owner_and_is_not_repeated(self):
        self.assertEqual((self.go(), self.go()), (1, 0))
        s = os.stat(self.store.path(self.store.snapshots()[0], "/d/a"))
        self.assertEqual((s.st_uid, s.st_gid, s.st_mode & 0o777), (1234, 1234, 0o640))
        self.assertEqual(len(self.repo.snapshots()), 1)

    def test_nothing_left_after_a_problem(self):
        G = 1 << 30
        with mock.patch("app.convert._room", return_value=(G, G)), self.assertRaisesRegex(ReadableError, "Not enough space"):
            self.go()
        self.assertEqual(os.listdir(self.store.root), [])
        with mock.patch.object(self.repo, "unpack", side_effect=lambda s, t, r, p: p(1, 2)), self.assertRaises(convert.Stopped):
            self.go(stop=True)
        self.assertEqual(os.listdir(self.store.root), [])
