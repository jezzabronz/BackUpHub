"""Optional Tailscale connection, so that machines on different networks can reach each other.

It runs without any special rights. Programs here go out through its SOCKS proxy, and it passes connections that
come in from the tailnet on to the same port on 127.0.0.1.
"""
import datetime
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .core import guarded_name

SOCKS_PORT = int(os.environ.get("HUB_SOCKS_PORT", "1055"))
# How long it may be offline before it counts as stuck.
STUCK_SECONDS = float(os.environ.get("HUB_TAILSCALE_STUCK", "120"))
CONTROL = os.environ.get("HUB_TAILSCALE_LOGIN_SERVER") or "https://controlplane.tailscale.com"


class TailnetError(Exception):
    pass


class Join(BaseModel):
    auth_key: str = Field(min_length=8, max_length=500, pattern=r"^\s*[\w-]+\s*$")


class Tailnet:
    def __init__(self, data, role):
        self.dir, self.role = os.path.join(data, "tailscale"), role
        self.joined_file = os.path.join(self.dir, "joined")
        # The socket is not kept in the data folder, because some filesystems cannot hold one.
        self.run = tempfile.mkdtemp()
        self.socket = os.path.join(self.run, "sock")
        self.proc, self.lock, self.closing = None, threading.RLock(), threading.Event()
        self.state, self.started = {}, time.time()
        self.online_at, self.patience = time.time(), STUCK_SECONDS
        if self.joined:
            self._start()
        threading.Thread(target=self._watch, daemon=True).start()

    @property
    def joined(self):
        return os.path.exists(self.joined_file)

    @property
    def address(self):
        """This machine's own tailnet address, or None. It stays the same through short breaks, so those do not matter."""
        return self.state.get("address") if self.joined else None

    def _start(self):
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        self.proc = subprocess.Popen(["tailscaled", "--tun=userspace-networking", f"--statedir={self.dir}", f"--socket={self.socket}",
                                      f"--socks5-server=127.0.0.1:{SOCKS_PORT}", "--no-logs-no-support"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _stop(self):
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.proc = None

    def _tailscale(self, *args, timeout=15):
        try:
            p = subprocess.run(["tailscale", f"--socket={self.socket}", *args], capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise TailnetError("Tailscale did not answer in time") from None
        if p.returncode:
            raise TailnetError(p.stderr.strip()[-500:] or "Tailscale reported a problem")
        return p.stdout

    def refresh(self):
        try:
            s = json.loads(self._tailscale("status", "--json"))
        except (TailnetError, ValueError) as e:
            self.state = {**self.state, "connected": False, "error": str(e)}
            return
        me = s.get("Self") or {}
        expiry = me.get("KeyExpiry")
        self.state = {"connected": s.get("BackendState") == "Running" and bool(me.get("Online")), "error": "; ".join(s.get("Health") or []),
                      "address": next((i for i in s.get("TailscaleIPs") or [] if ":" not in i), None), "tags": me.get("Tags") or [],
                      "expires": datetime.datetime.fromisoformat(expiry).timestamp() if expiry else None,
                      "needs_login": s.get("BackendState") == "NeedsLogin"}

    def _watch(self):
        ticks = 0
        while not self.closing.wait(1):
            ticks += 1
            try:
                if not self.joined:
                    continue
                with self.lock:
                    if self.joined and not self.closing.is_set() and (not self.proc or self.proc.poll() is not None):
                        print("Tailscale stopped. Starting it again.", flush=True)
                        self.state["connected"] = False
                        self._start()
                if self.state.get("connected") and ticks % 15:
                    continue
                self.refresh()
                self._unstick()
            except Exception as e:
                print(f"Tailscale problem: {e!r}", flush=True)

    def _unstick(self):
        """After a change of network, Tailscale can lose touch with its control service for good. Machines that already know
        each other still connect, but new ones cannot. Starting it again helps, but would break those connections if the
        control service itself is down, so check that first."""
        if self.state.get("connected"):
            self.online_at, self.patience = time.time(), STUCK_SECONDS
        elif time.time() - self.online_at > self.patience and not self.state.get("needs_login"):
            try:
                httpx.get(CONTROL, timeout=5)
            except httpx.HTTPError:
                return
            print("Tailscale has lost touch with its control service. Starting it again.", flush=True)
            self.online_at, self.patience = time.time(), min(self.patience * 2, 3600)
            with self.lock:
                if self.joined and not self.closing.is_set():
                    self._stop()
                    self._start()

    def join(self, auth_key):
        with self.lock:
            if self.joined:
                raise TailnetError("Already connected. Disconnect first to use another key")
            self._stop()
            shutil.rmtree(self.dir, ignore_errors=True)
            self._start()
            try:
                for _ in range(50):
                    if os.path.exists(self.socket):
                        break
                    time.sleep(0.1)
                key_file = os.path.join(self.run, "key")
                with os.fdopen(os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                    f.write(auth_key.strip())
                try:
                    self._tailscale("up", f"--auth-key=file:{key_file}", f"--hostname=backuphub-{self.role}-{guarded_name(socket.gethostname())}",
                                    "--accept-dns=false", "--netfilter-mode=off", "--timeout=40s",
                                    # Nothing ever needs to connect to a client.
                                    f"--shields-up={'true' if self.role == 'client' else 'false'}",
                                    f"--login-server={CONTROL}", timeout=50)
                finally:
                    os.remove(key_file)
                open(self.joined_file, "w").close()
            except BaseException:
                self._stop()
                shutil.rmtree(self.dir, ignore_errors=True)
                raise
            self.started = self.online_at = time.time()
        for _ in range(20):
            self.refresh()
            if self.state["connected"]:
                break
            time.sleep(0.5)

    def leave(self):
        with self.lock:
            try:
                self._tailscale("logout")
            except TailnetError:
                pass  # it can still be removed in Tailscale's own console
            self._stop()
            shutil.rmtree(self.dir, ignore_errors=True)
            self.state = {}

    def close(self):
        self.closing.set()
        with self.lock:
            self._stop()

    def problems(self):
        if not self.joined:
            return []
        if self.state.get("needs_login"):
            return ["Tailscale needs a new key. Disconnect it on the BackUpHub page and connect again"]
        # Allow for a restart, or a short break in the internet connection.
        if self.state.get("connected"):
            self.started = time.time()
        elif time.time() - self.started > 600:
            return ["Tailscale is not connected"]
        expires = self.state.get("expires")
        if expires and expires < time.time() + 14 * 86400:
            return [f"This machine's Tailscale login ends on {time.strftime('%d %b %Y', time.localtime(expires))}. Use a key with a tag to avoid this"]
        return []

    def open(self, address, port, timeout=10):
        """A socket to another machine on the tailnet."""
        s = socket.create_connection(("127.0.0.1", SOCKS_PORT), timeout)
        try:
            def read(n):
                data = b""
                while len(data) < n:
                    if not (more := s.recv(n - len(data))):
                        raise OSError("Tailscale closed the connection")
                    data += more
                return data
            s.sendall(b"\x05\x01\x00")
            if read(2) != b"\x05\x00":
                raise OSError("Tailscale's proxy refused")
            s.sendall(b"\x05\x01\x00\x01" + socket.inet_aton(address) + port.to_bytes(2, "big"))
            reply = read(4)
            if reply[1]:
                raise OSError("The server cannot be reached through Tailscale")
            read({1: 4, 4: 16}.get(reply[3]) or read(1)[0])
            read(2)
            s.settimeout(None)
            return s
        except BaseException:
            s.close()
            raise

    def router(self, require, on_change=lambda: None):
        ui = APIRouter(prefix="/api", dependencies=[Depends(require)])

        @ui.get("/tailnet")
        def show():
            return {"joined": self.joined, "available": bool(shutil.which("tailscaled")), **{k: self.state.get(k) for k in ("connected", "address", "tags", "expires", "needs_login", "error")}}

        @ui.post("/tailnet")
        def join(body: Join):
            try:
                self.join(body.auth_key)
            except TailnetError as e:
                raise HTTPException(400, f"Could not connect to Tailscale: {e}") from None
            on_change()
            return show()

        @ui.delete("/tailnet")
        def leave():
            self.leave()
            on_change()
            return {"ok": True}
        return ui
