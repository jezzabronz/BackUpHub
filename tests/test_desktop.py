"""The parts of the desktop app that need no screen. tests/desktop_check.py opens the real window."""
import http.server
import os
import ssl
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import certs, tray

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "native"))
import desktop  # noqa: E402


class Desktop(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.t = t.name

    def test_it_only_trusts_our_certificate(self):
        for n in ("ours", "other"):
            certs.create(f"{self.t}/{n}.crt", f"{self.t}/{n}.key", "backuphub")

        class Page(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"a": 1}')

            def log_message(self, *_):
                pass
        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
        s.handle_error = lambda *_: None
        c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        c.load_cert_chain(f"{self.t}/ours.crt", f"{self.t}/ours.key")
        s.socket = c.wrap_socket(s.socket, server_side=True)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        with mock.patch.object(desktop, "BASE", f"https://127.0.0.1:{s.server_port}"):
            with mock.patch.dict(os.environ, HUB_CERT=f"{self.t}/ours.crt"):
                self.assertEqual(desktop.ask("/"), {"a": 1})
            for other in ("other.crt", "missing.crt"):
                with mock.patch.dict(os.environ, HUB_CERT=f"{self.t}/{other}"):
                    self.assertRaises(OSError, desktop.ask, "/")

    def test_a_second_start_reaches_the_first(self):
        with mock.patch.dict(os.environ, HUB_DESKTOP=self.t):
            self.assertFalse(desktop.tell("tray", "open"))
            open(f"{self.t}/tray.sock", "w").close()  # left behind
            got = []
            desktop.listen("tray", got.append)
            self.assertTrue(desktop.tell("tray", "open é"))
            for _ in range(50):
                if got:
                    break
                time.sleep(0.05)
            self.assertEqual(got, ["open é"])
            with mock.patch.object(desktop, "shared_key", lambda: b"not the key"):
                self.assertFalse(desktop.tell("tray", "open"))
            self.assertEqual(os.stat(f"{self.t}/key").st_mode & 0o777, 0o600)

    def test_the_setup_code_is_used_once(self):
        with mock.patch.dict(os.environ, HUB_DESKTOP=self.t):
            with open(f"{self.t}/setup-code", "w") as f:
                f.write("ab12\n")
            self.assertEqual([desktop.setup_code(), desktop.setup_code()], ["ab12", ""])
        self.assertTrue(desktop.page("ab12").endswith("#setup=ab12"))
        self.assertNotIn("#", desktop.page("'><script>"))

    def test_what_the_icon_says(self):
        s = {"running": False, "jobs": 1, "problems": 0, "last": 1}
        for setup, change, want in ((True, {}, "idle"), (False, {"running": True}, "running"), (False, {"problems": 2}, "problem"), (False, {}, "ok"), (False, {"last": None}, "idle")):
            self.assertEqual(desktop.describe(setup, {**s, **change})[0], want)
        self.assertEqual(desktop.describe(False, None), ("idle", "The BackUpHub service is not running"))
        noon = time.mktime((2027, 1, 2, 12, 0, 0, 0, 0, -1))
        self.assertEqual([desktop.ago(noon - d, noon) for d in (3600, 86400, 5 * 86400)], ["today at 11:00", "yesterday at 12:00", "28 Dec 2026"])
        for state in desktop.COLOURS:
            self.assertEqual(desktop.drawing(state).size, (64, 64))

    def test_strangers_learn_little_and_web_pages_nothing(self):
        ran, app = [], FastAPI()
        job = {"name": "Secret plans", "status": "ok", "last_success": 5.0}
        app.include_router(tray.router(lambda: {"jobs": [job, {**job, "last_success": None}], "problems": ["Secret plans failed"]}, lambda: ran.append(1) or True))
        c = TestClient(app)
        self.assertEqual([c.get("/api/tray").status_code, c.post("/api/tray/run").status_code, ran], [403, 403, []])
        ours = {"X-BackUpHub": "tray"}
        self.assertEqual(c.get("/api/tray", headers=ours).json(), {"running": False, "jobs": 2, "problems": 1, "last": 5.0})
        self.assertEqual((c.post("/api/tray/run", headers=ours).status_code, ran), (200, [1]))


if __name__ == "__main__":
    unittest.main()
