"""Finds a way from a client to its server: directly, or through Tailscale.

Everything that talks to the server (our own requests, rsync's tunnel and restic) uses the server's usual address and
goes through the small proxy here, which carries it by whichever way works. So nothing else has to know, and the
certificates stay valid when the server moves to another network.
"""
import hashlib
import socket
import socketserver
import ssl
import threading
import time

from . import native
from .speed import Bucket

# The first contact between two machines on a tailnet can take several seconds to set up.
PROBE_SECONDS, REMEMBER_SECONDS = {"direct": 4, "tailscale": 15}, 300


class Route:
    def __init__(self, server, tailnet, limit=lambda: None):
        """server() gives {host, port, store_port, tail, fingerprint}, or None when not paired. limit() is how
        many bytes a second may be sent now, or None."""
        self.bucket, self.limited = Bucket(limit), lambda: False
        self.cloud = lambda: None  # (host, port) of cloud storage, which may be slowed down too
        self.server, self.tailnet = server, tailnet
        self.trial = None  # a server that is being paired with
        self.via, self.found_at, self.lock = None, 0, threading.Lock()
        self.proxy = None

    def target(self):
        return self.trial or self.server()

    def needed(self):
        t = self.target()
        # Outside Docker, the machine's own Tailscale app can do it.
        return bool(t and t.get("tail") and (self.tailnet.joined or native.ON))

    def url(self):
        """Where programs should send their requests to this server, or None to connect by themselves."""
        if not self.needed() and not (self.target() and self.limited()):
            return None
        return self._started()

    def slow_url(self):
        """The same for cloud storage, which is only in here when there is a speed limit."""
        return self._started() if self.limited() else None

    def _started(self):
        with self.lock:
            if not self.proxy:
                self.proxy = socketserver.ThreadingTCPServer(("127.0.0.1", 0), self._handler())
                self.proxy.daemon_threads = True
                threading.Thread(target=self.proxy.serve_forever, daemon=True).start()
            return f"http://127.0.0.1:{self.proxy.server_address[1]}"

    def forget(self):
        self.found_at = 0

    def _connect(self, t, via, port, timeout):
        if via == "tailscale" and not self.tailnet.joined:
            s = socket.create_connection((t["tail"], port), timeout)
            s.settimeout(None)
            return s
        if via == "tailscale":
            return self.tailnet.open(t["tail"], port, timeout)
        s = socket.create_connection((t["host"], port), timeout)
        s.settimeout(None)
        return s

    def certificate(self, t, via):
        """The server's certificate, in binary. Raises OSError if something else answers at that address."""
        ctx = ssl._create_unverified_context()
        with self._connect(t, via, t["port"], PROBE_SECONDS[via]) as raw:
            raw.settimeout(15)
            with ctx.wrap_socket(raw) as s:
                der = s.getpeercert(True)
        if hashlib.sha256(der).hexdigest() != t["fingerprint"]:
            raise OSError("The machine at that address is not the backup server")
        return der

    def find(self, t):
        """Directly if possible, which is faster. Another network may have a different machine at the same address,
        so each way is checked by the server's certificate."""
        errors = []
        for via in ("direct", "tailscale"):
            try:
                return via, self.certificate(t, via)
            except OSError as e:
                errors.append(f"{via}: {e}")
        raise OSError("; ".join(errors))

    def open(self, port):
        t = self.target()
        if not self.needed():  # only here to be slowed down
            return self._connect(t, "direct", port, 10)
        for fresh in (False, True):
            if fresh or time.time() - self.found_at > REMEMBER_SECONDS:
                self.via, self.found_at = None, 0
                self.via = self.find(t)[0]
                self.found_at = time.time()
            try:
                return self._connect(t, self.via, port, 10)
            except OSError:
                if fresh:
                    raise

    def _handler(route):
        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.settimeout(30)
                head = b""
                while b"\r\n\r\n" not in head:
                    if len(head) > 8192 or not (more := self.request.recv(4096)):
                        return
                    head += more
                t, line = route.target(), head.split(b"\r\n")[0].decode(errors="replace").split()
                allowed = [f"{t['host']}:{p}" for p in (t["port"], t["store_port"]) if p] if t else []
                name, _, port = line[1].rpartition(":") if len(line) == 3 else ("", "", "")
                cloud = route.cloud()
                # Some put the name of the bucket in front of their own.
                outside = bool(cloud) and port == str(cloud[1]) and (name == cloud[0] or name.endswith("." + cloud[0]))
                if len(line) != 3 or line[0] != "CONNECT" or not (outside or line[1] in allowed):
                    return self.request.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                try:
                    far = socket.create_connection((name, int(port)), 30) if outside else route.open(int(port))
                    far.settimeout(None)
                except OSError:
                    return self.request.sendall(b"HTTP/1.1 502 Cannot reach the server\r\n\r\n")
                with far:
                    self.request.settimeout(None)
                    self.request.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                    other = threading.Thread(target=pump, args=(far, self.request), daemon=True)
                    other.start()
                    if route.limited():
                        # Or a few seconds' worth would wait in here, and the other side would seem to be gone.
                        far.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 131072)
                        self.request.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 131072)
                    pump(self.request, far, route.bucket.take)
                    other.join()
        return Handler


def pump(a, b, wait=lambda n: None):
    try:
        while data := a.recv(65536):
            wait(len(data))
            b.sendall(data)
        b.shutdown(socket.SHUT_WR)
    except OSError:
        # One direction broke, so the other is no use either.
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
