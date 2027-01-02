"""The parts for Windows and Mac that can be tried on Linux. tests/native_check.py does the real thing."""
import os
import tempfile
import unittest
from unittest import mock

from app import browser, encrypted, native


class Native(unittest.TestCase):
    def test_the_top_of_a_machine_without_a_container(self):
        b = browser.Browser()
        b.root = ""
        self.assertEqual((b.inside("/"), b.real("/"), b.outside("/"), b.inside("/Users//me")), ("/", "/", "/", "/Users/me"))
        b.root = "/host"
        self.assertEqual((b.inside("/"), b.outside("/host")), ("/host", "/"))

    def test_windows_paths(self):
        with mock.patch.object(native, "WINDOWS", True):
            self.assertEqual(native.real("/c/Users/me"), "C:\\Users\\me")
            self.assertEqual(native.shown("C:\\Users\\me"), "/C/Users/me")
            for bad in ("/", "/Users", "/C/a:b", "/C/a\\..\\b"):
                self.assertRaises(ValueError, native.real, bad)

    def test_a_failed_download_says_why(self):
        with tempfile.TemporaryDirectory() as t:
            with open(f"{t}/file.txt", "w") as f:
                f.write("kea")
            r = encrypted.Restic(f"{t}/repo", "key")
            r.init()
            s = r.backup([f"{t}/file.txt"])[0]["snapshot_id"]
            self.assertEqual(b"".join(browser.chunks(r.open_file(s, f"{t}/file.txt"))), b"kea")
            with self.assertRaisesRegex(encrypted.ResticError, r"part-way\. .*missing\.txt"):
                list(browser.chunks(r.open_file(s, f"{t}/missing.txt")))
            self.assertEqual(os.listdir(t).count("file.txt"), 1)
