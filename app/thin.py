"""Deleting old encrypted backups. Only the client has the key, so only it can work out what to delete, yet a hacked client
must not be able to destroy backups. So for a short while it may delete, after the server has made a safety copy that it
cannot reach. The copy is made of hard links, which take no space until something is deleted."""
import base64
import hashlib
import http.server
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager

import httpx

from .core import digest

SAFE_DAYS = 14
IDLE = 1800  # seconds without a request before the server stops allowing deletions
HEADERS = ("accept", "range", "content-type", "content-length")
BACK = ("content-length", "content-type", "content-range", "accept-ranges")


class ThinError(Exception):
    pass


def safety_copy(storage, cid):
    """(folder, when it was made), or (None, None)"""
    for name in os.listdir(storage) if os.path.isdir(storage) else []:
        m = re.fullmatch(rf"{re.escape(cid)}\.undo-(\d+)", name)
        if m:
            return os.path.join(storage, name), int(m[1])
    return None, None


def put_back(storage, cid):
    """Returns deleted backups. What was added since is kept."""
    copy, _ = safety_copy(storage, cid)
    if not copy:
        raise ThinError("There is nothing to put back")
    for folder, _, files in os.walk(copy):
        here = os.path.join(storage, cid, os.path.relpath(folder, copy))
        os.makedirs(here, exist_ok=True)
        # Backups last, so that nothing is listed before its data is there.
        for f in files:
            if os.path.basename(folder) != "locks" and not os.path.exists(os.path.join(here, f)) and os.path.basename(folder) != "snapshots":
                os.link(os.path.join(folder, f), os.path.join(here, f))
    for f in os.listdir(os.path.join(copy, "snapshots")):
        if not os.path.exists(os.path.join(storage, cid, "snapshots", f)):
            os.link(os.path.join(copy, "snapshots", f), os.path.join(storage, cid, "snapshots", f))


class Sessions:
    """The server's side: a second storage service for one client at a time, on this machine only, that allows deleting."""

    def __init__(self, storage):
        self.storage, self.open, self.lock = storage, {}, threading.RLock()

    def start(self, cid):
        with self.lock:
            self.sweep()
            if cid in self.open:
                raise ThinError("Old backups are already being deleted")
            if safety_copy(self.storage, cid)[0]:
                raise ThinError(f"Old backups can be deleted once every {SAFE_DAYS} days")
            made = f"{cid}.undo-{int(time.time())}"
            part = os.path.join(self.storage, f".{made}.part")
            shutil.rmtree(part, ignore_errors=True)
            shutil.copytree(os.path.join(self.storage, cid), part, copy_function=os.link, ignore=shutil.ignore_patterns("locks"))
            os.rename(part, os.path.join(self.storage, made))
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            home, password = tempfile.mkdtemp(), secrets.token_urlsafe(32)
            with os.fdopen(os.open(os.path.join(home, "users"), os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
                f.write(f"{cid}:{{SHA}}{base64.b64encode(hashlib.sha1(password.encode()).digest()).decode()}\n")
            proc = subprocess.Popen(["rest-server", "--path", self.storage, "--listen", f"127.0.0.1:{port}", "--private-repos", "--htpasswd-file",
                                     os.path.join(home, "users")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.open[cid] = {"proc": proc, "home": home, "used": time.time(), "http": httpx.Client(base_url=f"http://127.0.0.1:{port}/{cid}/", auth=(cid, password), timeout=300)}
            for _ in range(100):
                try:
                    self.open[cid]["http"].head("config")
                    return
                except httpx.ConnectError:
                    time.sleep(0.05)
            self.finish(cid)
            raise ThinError("The storage service did not start")

    def finish(self, cid):
        with self.lock:
            s = self.open.pop(cid, None)
            if s:
                s["http"].close()
                s["proc"].terminate()
                s["proc"].wait()
                shutil.rmtree(s["home"], ignore_errors=True)

    def sweep(self):
        with self.lock:
            for cid in [c for c, s in self.open.items() if time.time() - s["used"] > IDLE]:
                self.finish(cid)

    def forward(self, cid, method, path, query, headers, body):
        """(status, headers, chunks). Only what deleting old backups needs is let through."""
        s, kind = self.open.get(cid), path.split("/")[0]
        writes = method in ("POST", "DELETE")
        if not s or ".." in path.split("/") or method not in ("GET", "HEAD", "POST", "DELETE") or (
                writes and (not re.fullmatch(r"(data|index|locks|snapshots)/[0-9a-f]{64}", path) or (method == "POST" and kind == "snapshots"))):
            return 403, {}, iter(())
        s["used"] = time.time()
        r = s["http"].send(s["http"].build_request(method, path, params=query, headers=headers, content=body if method == "POST" else None), stream=True)

        def chunks():
            try:
                yield from r.iter_raw()
            finally:
                r.close()
        return r.status_code, {k: v for k, v in r.headers.items() if k in BACK}, chunks()

    def close(self):
        for cid in list(self.open):
            self.finish(cid)


@contextmanager
def relay(on_server):
    """The client's side: an address for restic on this machine that leads to the server's web port. Yields the address."""
    token = secrets.token_urlsafe(24)

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def pass_on(self):
            path, _, query = self.path.partition("?")
            if not secrets.compare_digest(digest(path.split("/")[1]), digest(token)):
                return self.send_error(403)
            left = int(self.headers.get("content-length") or 0)

            def body():
                nonlocal left
                while left and (chunk := self.rfile.read(min(left, 1 << 20))):
                    left -= len(chunk)
                    yield chunk
            sending = {k: v for k, v in self.headers.items() if k.lower() in HEADERS}
            try:
                with client.stream(self.command, "/api/agent/thin/repo/" + path.split("/", 2)[2] + ("?" + query if query else ""),
                                   headers=sending, content=body() if self.command == "POST" else None, timeout=300) as r:
                    self.send_response(r.status_code)
                    for k, v in r.headers.items():
                        if k in BACK:
                            self.send_header(k, v)
                    if "content-length" not in r.headers:
                        self.send_header("Connection", "close")
                        self.close_connection = True
                    self.end_headers()
                    if self.command != "HEAD":
                        for chunk in r.iter_raw():
                            self.wfile.write(chunk)
            except (httpx.HTTPError, OSError):
                self.close_connection = True
            if left:
                self.close_connection = True
        do_GET = do_HEAD = do_POST = do_DELETE = pass_on

    with on_server() as client:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            yield f"rest:http://127.0.0.1:{srv.server_address[1]}/{token}/"
        finally:
            srv.shutdown()
            srv.server_close()
