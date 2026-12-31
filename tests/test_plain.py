import datetime, os, tempfile, unittest
from unittest import mock
from app.plain import Plain, PlainError, Progress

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

    def test_progress(self):
        with open(f"{self.src}/big é.bin", "wb") as f:
            f.write(os.urandom(300_000_000))
        os.link(f"{self.src}/same.txt", f"{self.src}/zz-hard.txt")
        self.write("skipme", "x" * 5000)
        seen = []
        b, warnings = self.p.backup([self.src], ["skipme"], now=T[1], on_progress=seen.append)
        self.assertEqual(warnings, [])
        size = 300_000_000 + 4 + 4 + 3
        self.assertEqual({(p["bytes_total"], p["files_total"]) for p in seen}, {(size, 4)})
        self.assertEqual([p["bytes_done"] for p in seen], sorted(p["bytes_done"] for p in seen))
        report = Progress(seen.append, 4, size)
        for line in (">f+++++++++ 100 /a b", "     32,768  10%    1.00kB/s", "hf          50 /same", ">f.st...... 7 /c"):
            report.line(line)
        report.publish()
        self.assertEqual((seen[-1]["bytes_done"], seen[-1]["files_done"], seen[-1]["current"]), (150, 3, ["/c"]))
        self.assertFalse(os.path.exists(f"{self.t}/store/.count"))
        self.assertTrue(os.path.exists(self.p.path(b, f"{self.src}/big é.bin")))

    def test_skip_is_exact(self):
        for d in ("odd [1]*", "odd 1x", "sub/odd [1]*"):
            os.makedirs(f"{self.src}/{d}", exist_ok=True)
            self.write(f"{d}/f", "x")
        b, _ = self.p.backup([self.src], skip=[f"{self.src}/odd [1]*"], now=T[1])
        self.assertEqual([n["name"] for n in self.p.ls(b, self.src)], ["odd 1x", "sub", "same.txt"])
        self.assertIn("odd [1]*", [n["name"] for n in self.p.ls(b, f"{self.src}/sub")])

    def test_never_fills_the_disk(self):
        store, G = f"{self.t}/store", 1 << 30
        self.write("new.bin", "x" * 100)
        with mock.patch("app.plain._room", return_value=(G, G)), self.assertRaisesRegex(PlainError, "Not enough space"):
            self.p.backup([self.src], now=T[1])
        self.assertEqual(os.listdir(store), [self.a])
        with mock.patch("app.plain._room", side_effect=[(9 * G, G), (0, G)]), self.assertRaisesRegex(PlainError, "nearly full"):
            self.p.backup([self.src], now=T[1])
        self.assertEqual(os.listdir(store), [self.a])

    def test_leftovers_are_replaced(self):
        os.makedirs(f"{self.t}/store/.partial/junk")
        b, _ = self.p.backup([self.src], now=T[1])
        self.assertEqual(sorted(os.listdir(f"{self.t}/store")), [self.a, b])
        self.assertNotIn("junk", os.listdir(f"{self.t}/store/{b}"))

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
