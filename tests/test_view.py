import unittest
from app import view


class View(unittest.TestCase):
    def test_kinds(self):
        for name, want in {"a.PDF": "media", "x.jpeg": "media", "p.html": "page", "d.svg": "page", "n.md": "text", "README": "text", ".bashrc": "text",
                           ".env": "text", "a.zip": None, "a.exe": None, "a.tar.gz": None, "b.docx": None}.items():
            self.assertEqual(view.kind(name), want, name)

    def test_nothing_can_run(self):
        for name in ("p.html", "p.HTM", "d.svg", "x.js", "x.xml", "README"):
            kind, extra = view.headers(name)
            self.assertTrue(extra["Content-Security-Policy"].startswith("sandbox;"), name)
            self.assertIn("frame-ancestors 'self'", extra["Content-Security-Policy"])
            self.assertNotIn("allow-", extra["Content-Security-Policy"])
        self.assertIn("frame-ancestors 'self'", view.headers("x.pdf")[1]["Content-Security-Policy"])
        self.assertEqual({view.headers(n)[0] for n in ("x.js", "x.xml", "x.css", "README")}, {"text/plain; charset=utf-8"})

    def test_text(self):
        for good in (b"", b"hi\n", "é".encode()[:1], "caf\xe9 ol\xe9 and more".encode("latin-1")):
            self.assertTrue(view.looks_like_text(good), good)
        for bad in (b"\x7fELF\0\0", bytes(range(1, 32)) + b"\xff"):
            self.assertFalse(view.looks_like_text(bad), bad)
