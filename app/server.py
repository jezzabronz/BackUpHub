"""Server role: approves clients and stores their encrypted backups."""
import base64
import hashlib
import json
import os
import re
import secrets
import subprocess
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import certs, monitor
from .browser import Browser, guarded
from .core import DB, digest
from .encrypted import Restic

SCHEMA = """
CREATE TABLE IF NOT EXISTS invites(secret TEXT PRIMARY KEY, name TEXT, expires REAL, client TEXT);
CREATE TABLE IF NOT EXISTS clients(id TEXT PRIMARY KEY, name TEXT, pw_sha1 TEXT, token TEXT,
  created REAL, last_seen REAL, last_status TEXT, revoked INTEGER DEFAULT 0);
"""


class Address(BaseModel):
    address: str = Field(pattern=r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


class Invite(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class Unlock(BaseModel):
    recovery_key: str = Field(min_length=1, max_length=200)


class Pair(BaseModel):
    secret: str = Field(max_length=100)


class JobStatus(BaseModel):
    id: int
    name: str = Field(max_length=100)
    kind: str = Field(max_length=20)
    status: str = Field(max_length=20)
    failing: bool
    overdue: bool
    message: str = Field(default="", max_length=500)
    last_run: float | None = None
    last_success: float | None = None
    next: float | None = None


class Report(BaseModel):
    jobs: list[JobStatus] = Field(max_length=200)


class Store:
    """Runs rest-server in append-only mode, so clients can add backups but never delete them."""

    def __init__(self, db, data, storage, port):
        self.db, self.data, self.storage, self.port = db, data, storage, port
        self.cert, self.key, self.users = (os.path.join(data, n) for n in ("store.crt", "store.key", "htpasswd"))
        self.proc, self.lock, self.closing = None, threading.RLock(), threading.Event()

    def restart(self):
        with self.lock:
            self.stop()
            if not self.db.get("address"):
                return
            # Written fresh each time, and restarted, so a revoked client is cut off at once.
            with os.fdopen(os.open(self.users, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                for c in self.db.q("SELECT id, pw_sha1 FROM clients WHERE revoked=0"):
                    f.write(f"{c['id']}:{{SHA}}{c['pw_sha1']}\n")
            self.proc = subprocess.Popen([
                "rest-server", "--path", self.storage, "--listen", f":{self.port}", "--append-only",
                "--private-repos", "--htpasswd-file", self.users,
                "--tls", "--tls-cert", self.cert, "--tls-key", self.key])

    def stop(self):
        with self.lock:
            if self.proc:
                self.proc.terminate()
                self.proc.wait()
                self.proc = None

    def watch(self):
        """Bring the storage service back if it ever dies."""
        while not self.closing.wait(5):
            with self.lock:
                if self.db.get("address") and not self.running() and not self.closing.is_set():
                    print("The storage service stopped. Starting it again.", flush=True)
                    self.restart()

    def close(self):
        self.closing.set()
        self.stop()

    def running(self):
        return bool(self.proc and self.proc.poll() is None)


def build(data, require, port, web_cert):
    storage = os.environ.get("HUB_STORAGE", "/storage")
    store_port = int(os.environ.get("HUB_STORE_PORT", "8200"))
    db = DB(os.path.join(data, "server.db"), SCHEMA)
    store = Store(db, data, storage, store_port)
    store.restart()
    threading.Thread(target=store.watch, daemon=True).start()
    ui, public = APIRouter(prefix="/api", dependencies=[Depends(require)]), APIRouter(prefix="/api/agent")

    browser, unlocked = Browser(), {}

    def engine_for(cid):
        """The recovery key is only ever held in memory, for 30 minutes after its last use."""
        for k in [k for k, v in unlocked.items() if v[1] < time.time()]:
            unlocked.pop(k, None)
        if cid not in unlocked:
            raise HTTPException(423, "Enter the recovery key to open these backups")
        repo = unlocked[cid][0]
        unlocked[cid] = (repo, time.time() + 1800)
        return repo

    browser.attach(ui, "/server/sources/{src}", engine_for, lambda cid: engine_for(cid).listing(browser.outside))

    def adopt_unknown():
        """List backups found on the disk even if this server's own database was lost."""
        for name in os.listdir(storage):
            if re.fullmatch(r"c[0-9a-f]{12}", name) and os.path.isfile(os.path.join(storage, name, "config")):
                db.q("INSERT OR IGNORE INTO clients(id,name,pw_sha1,token,created,revoked) VALUES(?,?,'','',?,1)",
                     name, f"Found on disk ({name})", time.time())

    def client_row(cid):
        rows = db.q("SELECT * FROM clients WHERE id=?", cid)
        if not rows:
            raise HTTPException(404, "No such client")
        return rows[0]

    @ui.post("/server/sources/{cid}/unlock")
    def unlock(cid: str, body: Unlock):
        client_row(cid)
        repo = Restic(os.path.join(storage, cid), body.recovery_key.strip())
        guarded(repo.check_connection)
        unlocked[cid] = (repo, time.time() + 1800)
        return {"ok": True}

    @ui.post("/server/sources/{cid}/lock")
    def lock(cid: str):
        unlocked.pop(cid, None)
        return {"ok": True}

    @ui.get("/server")
    def overview():
        adopt_unknown()
        fs = os.statvfs(storage)
        return {"address": db.get("address"), "store_running": store.running(),
                "disk_total": fs.f_blocks * fs.f_frsize, "disk_free": fs.f_bavail * fs.f_frsize,
                "clients": db.q("SELECT id,name,created,last_seen,last_status,revoked FROM clients ORDER BY name")}

    @ui.put("/server/address")
    def set_address(body: Address):
        if db.get("address") != body.address:
            if db.q("SELECT 1 FROM clients WHERE revoked=0"):
                raise HTTPException(409, "Clients are already paired to the current address")
            certs.create(store.cert, store.key, body.address)
            db.set("address", body.address)
            store.restart()
        return {"ok": True}

    def make_code(name, cid=None):
        if not db.get("address"):
            raise HTTPException(409, "Set this server's address first")
        secret = secrets.token_urlsafe(24)
        db.q("DELETE FROM invites WHERE expires<?", time.time())
        db.q("INSERT INTO invites VALUES(?,?,?,?)", digest(secret), name, time.time() + 3600, cid)
        code = json.dumps({"h": db.get("address"), "p": port, "f": monitor.fingerprint(web_cert), "s": secret,
                           "r": bool(cid)})
        return {"code": base64.urlsafe_b64encode(code.encode()).decode(), "expires_in": 3600}

    @ui.post("/server/invites")
    def invite(body: Invite):
        return make_code(body.name)

    @ui.post("/server/clients/{cid}/replace")
    def replace(cid: str):
        """A code that lets a new machine take over this client's existing backups."""
        return make_code(client_row(cid)["name"], cid)

    @ui.delete("/server/clients/{cid}")
    def revoke(cid: str):
        """Cuts off access. Existing backups stay on the disk."""
        db.q("UPDATE clients SET revoked=1, token='' WHERE id=?", cid)
        db.q("DELETE FROM invites WHERE client=?", cid)
        store.restart()
        return {"ok": True}

    @public.post("/pair")
    def pair(body: Pair):
        rows = db.q("DELETE FROM invites WHERE secret=? AND expires>? RETURNING name, client", digest(body.secret), time.time())
        if not rows:
            raise HTTPException(403, "This code is wrong, expired or already used")
        cid, pw, token = rows[0]["client"] or "c" + secrets.token_hex(6), secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        sha = base64.b64encode(hashlib.sha1(pw.encode()).digest()).decode()
        db.q("INSERT INTO clients(id,name,pw_sha1,token,created) VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
             "pw_sha1=excluded.pw_sha1, token=excluded.token, revoked=0",
             cid, rows[0]["name"], sha, digest(token), time.time())
        store.restart()
        with open(store.cert) as f:
            return {"id": cid, "password": pw, "token": token, "store_port": store_port, "store_cert": f.read()}

    @public.post("/report")
    def report(body: Report, request: Request):
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        rows = db.q("UPDATE clients SET last_seen=?, last_status=? WHERE token=? AND revoked=0 RETURNING id",
                    time.time(), json.dumps(body.model_dump()["jobs"]), digest(token))
        if not rows:
            raise HTTPException(401, "Unknown client")
        return {"storage": monitor.disk(storage, db.get("storage_warn")), "store_running": store.running()}

    started = time.time()

    def status():
        d = monitor.disk(storage, db.get("storage_warn"))
        problems = monitor.low_disk("Backup storage", d)
        if db.get("address") and not store.running():
            problems.append("The storage service is not running")
        clients = []
        for c in db.q("SELECT * FROM clients WHERE revoked=0 ORDER BY name"):
            # After a restart, give clients time to check in before calling them missing.
            seen = max(c["last_seen"] or c["created"], started)
            connected = time.time() - seen <= monitor.CONTACT_GRACE
            jobs = json.loads(c["last_status"] or "[]")
            if not connected:
                problems.append(f"{c['name']} has stopped checking in")
            problems += monitor.job_problems(jobs, c["name"])
            clients.append({"id": c["id"], "name": c["name"], "connected": connected, "last_seen": c["last_seen"], "jobs": jobs})
        return {"problems": problems, "storage": d, "clients": clients}

    return [ui, public, *monitor.routers(db, require, "server", port, web_cert, status)], store.close
