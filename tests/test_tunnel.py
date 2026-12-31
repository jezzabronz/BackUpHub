"""What a client's sender shows to the server, using the real rsync."""
import os, subprocess, tempfile, unittest
from app import tunnel
from app.readable import ReadableError


class Rules(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        for f in ("home/me/docs/a.txt", "home/me/docs/é #1.txt", "home/me/docs/b.tmp", "home/me/odd [1]*/f", "home/me/odd 1x/f", "home/me/cache/c",
                  "home/me/sub/cache/c", "home/other/x", "etc/shadow", "solo.txt", "solo.txt2"):
            os.makedirs(os.path.dirname(f"{self.t}/host/{f}"), exist_ok=True)
            with open(f"{self.t}/host/{f}", "w") as h:
                h.write(f)
        os.symlink("/etc/shadow", f"{self.t}/host/home/me/docs/link")

    def pull(self, rules, what="", options=()):
        with open(f"{self.t}/rules", "w") as f:
            f.write(rules)
        with open(f"{self.t}/conf", "w") as f:
            f.write(tunnel.config(f"{self.t}/host", f"{self.t}/rules"))
        with open(f"{self.t}/rsh", "w") as f:
            f.write(f"#!/bin/sh\nexec rsync --server --daemon --config={self.t}/conf .\n")
        os.chmod(f"{self.t}/rsh", 0o755)
        out = tempfile.mkdtemp()
        p = subprocess.run(["rsync", "-a", *options, "-e", f"{self.t}/rsh", f"x::backup/{what}", out + "/"], capture_output=True)
        return p.returncode, sorted(os.path.relpath(os.path.join(d, f), out) for d, _, fs in os.walk(out) for f in fs)

    def test_only_chosen_paths(self):
        rules = tunnel.rules(["/home/me/docs", "/solo.txt", "/home/me/odd [1]*"], ["*.tmp"], [])
        self.assertEqual(self.pull(rules), (0, ["home/me/docs/a.txt", "home/me/docs/link", "home/me/docs/é #1.txt", "home/me/odd [1]*/f", "solo.txt"]))
        for other in ("etc/", "home/other/", "home/me/cache/", "home/me/docs/", "../etc/", "solo.txt2"):
            code, got = self.pull(rules, other)
            self.assertNotEqual(code, 0, other)
            self.assertEqual(got, [], other)

    def test_links_lead_nowhere(self):
        os.symlink("/etc", f"{self.t}/host/home/me/docs/etc")
        rules = tunnel.rules(["/home/me/docs"], [], [])
        self.assertEqual(self.pull(rules)[0], 0)
        for what, options in (("", ["-L"]), ("", ["-k"]), ("", ["--copy-unsafe-links"]), ("home/me/docs/etc/", []), ("home/me/docs/etc/shadow", [])):
            code, got = self.pull(rules, what, options)
            self.assertNotEqual(code, 0, (what, options))
            self.assertEqual(got, [], (what, options))

    def test_skip_and_everything(self):
        rules = tunnel.rules(["/home/me"], [], ["/home/me/cache"])
        got = self.pull(rules)[1]
        self.assertNotIn("home/me/cache/c", got)
        self.assertIn("home/me/sub/cache/c", got)
        self.assertEqual(len(self.pull(tunnel.rules(["/"], [], []))[1]), 12)

    def test_line_breaks_are_refused(self):
        for bad in ((["/a\n+ /etc/***"], []), (["/a"], ["x\n+ /etc"])):
            with self.assertRaises(ReadableError):
                tunnel.rules(*bad, [])
