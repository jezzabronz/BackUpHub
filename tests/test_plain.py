import datetime, os, tempfile, unittest
from app.plain import Plain, PlainError

T = [datetime.datetime(2026, 1, d) for d in range(1, 10)]


class PlainTest(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.src = f"{self.t}/src"
        os.makedirs(f"{self.src}/sub")
        self.write("same.txt", "same")
        self.write("sub/edit.txt", "one")
        self.p = Plain(f"{self.t}/store")
        self.a, warnings = self.p.backup([self.src], now=T[0])
        self.assertEqual(warnings, [])

    def write(self, name, text):
        with open(f"{self.src}/{name}", "w") as f:
            f.write(text)

    def read(self, snap, name):
        with self.p.open_file(snap, f"{self.src}/{name}") as f:
            return f.read().decode()

    def test_incremental_history(self):
        self.write("sub/edit.txt", "two!")
        b, _ = self.p.backup([self.src], now=T[1])
        self.assertEqual((self.read(self.a, "sub/edit.txt"), self.read(b, "sub/edit.txt")), ("one", "two!"))
        ino = [os.stat(self.p.path(s, f"{self.src}/same.txt")).st_ino for s in (self.a, b)]
        self.assertEqual(ino[0], ino[1])
        os.remove(f"{self.src}/same.txt")
        c, _ = self.p.backup([self.src], now=T[2])
        self.assertEqual([n["name"] for n in self.p.ls(c, self.src)], ["sub"])
        self.p.delete(self.a)
        self.assertEqual(self.read(b, "same.txt"), "same")

    def test_exclude(self):
        b, _ = self.p.backup([self.src], ["sub"], now=T[1])
        self.assertEqual([n["name"] for n in self.p.ls(b, self.src)], ["same.txt"])

    def test_missing_source_is_reported(self):
        _, warnings = self.p.backup([self.src, f"{self.t}/nope"], now=T[1])
        self.assertTrue(warnings)

    def test_restore_is_a_copy(self):
        self.p.restore(self.a, f"{self.src}/same.txt", f"{self.t}/out")
        with open(f"{self.t}/out/same.txt", "w") as f:
            f.write("edited")
        self.assertEqual(self.read(self.a, "same.txt"), "same")

    def test_cannot_escape(self):
        os.symlink("/etc", f"{self.src}/link")
        b, _ = self.p.backup([self.src], now=T[1])
        for snap, path in ((b, "../../x"), ("..", "/"), (b, f"{self.src}/link/passwd")):
            with self.assertRaises(PlainError):
                self.p.path(snap, path)
        for f in (self.p.ls, self.p.open_file):
            with self.assertRaises(PlainError):
                f(b, f"{self.src}/link")
