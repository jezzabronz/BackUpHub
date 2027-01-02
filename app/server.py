"""Server role: approves clients and stores their backups."""
import asyncio
import base64
import contextvars
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import alerts, certs, compact, convert, forecast, leaveout, monitor, pins, scrub, thin, tunnel, unusual, usage
from .tailnet import Tailnet
from .browser import Browser, chunks, guarded
from .core import DB, GUIDED, digest, restart
from .encrypted import Restic
from .readable import IN_TRASH, STAMP, Readable, ReadableError
from .retention import Keep, expired, old_snapshots
from .storage import Place, StorageError

SCHEMA = """
CREATE TABLE IF NOT EXISTS invites(secret TEXT PRIMARY KEY, name TEXT, expires REAL, client TEXT);
CREATE TABLE IF NOT EXISTS clients(id TEXT PRIMARY KEY, name TEXT, pw_sha1 TEXT, token TEXT,
  created REAL, last_seen REAL, last_status TEXT, revoked INTEGER DEFAULT 0);
""" + usage.SCHEMA + compact.SCHEMA + pins.SCHEMA + unusual.SCHEMA


class Address(BaseModel):
    address: str = Field(pattern=r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


class Quota(BaseModel):
    quota: int | None = Field(default=None, ge=1 << 20, le=1 << 60)  # bytes, or None for no limit


class Limits(Quota):
    encrypted_only: bool | None = None  # None leaves it as it is


class Invite(Quota):
    name: str = Field(min_length=1, max_length=60)
    encrypted_only: bool = False


class Choice(BaseModel):
    disk: str = Field(max_length=1000)
    folder: str = Field(default="backuphub", max_length=300)


class Unlock(BaseModel):
    recovery_key: str = Field(min_length=1, max_length=200)


class Pair(BaseModel):
    secret: str = Field(max_length=100)


class LeaveOut(BaseModel):
    patterns: list[str] = Field(max_length=500)
    go: bool = False


class Pin(BaseModel):
    snapshot: str = Field(pattern=r"^([0-9a-f]{64}|\d{4}-\d\d-\d\d_\d{6})$")
    note: str = Field(default="", max_length=100)
    keep: bool = True


class AgentPin(Pin):
    src: str = Field(default="", pattern=r"^((compact-)?[0-9a-f]{8})?$")  # "" for encrypted backups


class Proof(BaseModel):
    ok: bool
    at: float
    files: int = 0
    compared: int = 0
    message: str = Field(default="", max_length=1000)


class JobStatus(BaseModel):
    id: int
    uid: str = Field(default="", max_length=20)
    excludes: list[str] = Field(default=[], max_length=1000)
    name: str = Field(max_length=100)
    kind: str = Field(max_length=20)
    status: str = Field(max_length=20)
    failing: bool
    overdue: bool
    message: str = Field(default="", max_length=500)
    proof: Proof | None = None
    last_run: float | None = None
    last_success: float | None = None
    next: float | None = None


class Convert(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    recovery_key: str = Field(min_length=1, max_length=200)
    snapshots: list[str] = Field(min_length=1, max_length=10000)


class Delete(BaseModel):
    snapshots: list[str] = Field(min_length=1, max_length=10000)


ENCRYPTED_ONLY = "The server only accepts encrypted backups from this machine. Change the job's storage to Encrypted"


class Report(BaseModel):
    jobs: list[JobStatus] = Field(max_length=200)


class Store:
    """Runs rest-server in append-only mode, so clients can add backups but never delete them."""

    def __init__(self, db, data, place, port):
        self.db, self.data, self.place, self.storage, self.port = db, data, place, place.path, port
        self.cert, self.key, self.users = (os.path.join(data, n) for n in ("store.crt", "store.key", "htpasswd"))
        self.proc, self.lock, self.closing, self.blocked = None, threading.RLock(), threading.Event(), set()

    def restart(self):
        with self.lock:
            self.stop()
            if not self.db.get("address") or not self.place.ok():
                return
            # Written fresh each time, and restarted, so a revoked client is cut off at once.
            with os.fdopen(os.open(self.users, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                for c in self.db.q("SELECT id, pw_sha1, encrypted_only FROM clients WHERE revoked=0"):
                    if c["id"] not in self.blocked:
                        # Each name only reaches the folder of the same name.
                        for end in [""] if c["encrypted_only"] else ["", compact.END]:
                            f.write(f"{c['id']}{end}:{{SHA}}{c['pw_sha1']}\n")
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
                if not self.place.ok():
                    self.stop()  # or backups would go to whatever is underneath the missing disk
                elif self.db.get("address") and not self.running() and not self.closing.is_set():
                    print("The storage service stopped. Starting it again.", flush=True)
                    self.restart()

    def close(self):
        self.closing.set()
        self.stop()

    def running(self):
        return bool(self.proc and self.proc.poll() is None)


def build(data, require, port, web_cert):
    store_port = int(os.environ.get("HUB_STORE_PORT", "8200"))
    db = DB(os.path.join(data, "server.db"), SCHEMA)
    for table, column, kind in (("invites", "quota", "INTEGER"), ("clients", "quota", "INTEGER"), ("clients", "quota_base", "INTEGER"),
                                ("clients", "encrypted_bytes", "INTEGER"), ("clients", "keep", "TEXT"),
                                ("invites", "encrypted_only", "INTEGER"), ("clients", "encrypted_only", "INTEGER")):
        if column not in {c["name"] for c in db.q(f"PRAGMA table_info({table})")}:
            db.q(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    browser, unlocked = Browser(), {}
    place = Place(db, data, os.environ.get("HUB_STORAGE", "/storage"), browser.targets_root, os.environ.get("HUB_STORAGE_NAME", ""))
    try:
        place.adopt(sure=not GUIDED)
    except (OSError, StorageError) as e:
        print(f"The storage folder cannot be used: {e}", flush=True)
    storage = place.active = place.path
    store = Store(db, data, place, store_port)
    store.restart()
    threading.Thread(target=store.watch, daemon=True).start()
    caller = contextvars.ContextVar("caller")

    async def remember(request: Request):  # async, or the endpoint would not see the value
        caller.set(request.state.session)

    ui, public = APIRouter(prefix="/api", dependencies=[Depends(require), Depends(remember)]), APIRouter(prefix="/api/agent")

    deleting = thin.Sessions(storage)

    def ready():
        if problem := place.problem():
            raise HTTPException(503, problem)

    readable_root = os.path.join(storage, "readable")

    def folders(where, end):
        """Folders are named for people, and end with an id so that a rename or a repeated name does no harm."""
        if not os.path.isdir(where):
            return []
        found = [(re.fullmatch(rf"(.*)-({end})", n), n) for n in sorted(os.listdir(where))]
        return [(m[2], m[1], os.path.join(where, n)) for m, n in found if m and os.path.isdir(os.path.join(where, n))]

    def readable_jobs(cid):
        """[(job id, name, folder)] of this client's readable backups, including those of deleted jobs."""
        return [j for _, _, folder in folders(readable_root, re.escape(cid)) for j in folders(folder, "[0-9a-f]{8}")]

    def enforce():
        over = space.cut_off()
        if over != store.blocked:
            store.blocked = over
            store.restart()

    receiving, converting, reading = {}, set(), {}

    def keep_for(cid):
        """Clients from before this existed have nothing removed until someone turns it on."""
        r = db.q("SELECT keep FROM clients WHERE id=?", cid)
        return Keep(**json.loads(r[0]["keep"])) if r and r[0]["keep"] else Keep(enabled=False)

    kept, watch = pins.Pins(db), unusual.Watch(db)

    def removable(cid, uid, folder, keep):
        store = Readable(folder)
        return sorted(expired(store.times(), keep) - set(kept.of(cid, uid))), [IN_TRASH + d for d in store.old_trash(keep.longest)]

    def wanted(cid, uid):
        """Whether the client still backs this file up. Files that were just left out of a job have not been lost."""
        match = leaveout.matcher([x for j in jobs_of(cid) if j.get("uid") == uid for x in j.get("excludes", [])])

        def still(path):
            parts = path.strip("/").split("/")
            return not any(match("/" + "/".join(parts[:i]), i < len(parts)) for i in range(1, len(parts) + 1))
        return still

    def look_for_unusual(cid, uid, folder):
        store, still = Readable(folder), wanted(cid, uid)

        def count(old, new):
            changed = sum(what != "new" and still(path) for path, what in store.diff(old, new))
            return changed, sum(len(files) for _, _, files in os.walk(store.path(old))) if changed >= unusual.FEW else 0
        watch.look(cid, uid, store.snapshots(), count)
        return bool(watch.waiting(cid, uid))

    def tidy(cid):
        keep = keep_for(cid)
        tidy_compact(cid, keep)
        for uid, _, folder in readable_jobs(cid):
            if (cid, uid) in converting:
                continue
            # Always before anything is removed, so that the last copy of a deleted file is never lost with it.
            Readable(folder).collect_trash()
            hold = look_for_unusual(cid, uid, folder)
            if keep.enabled and not hold and not reading.get((cid, uid)) and not any(r["status"] == "running" for r in browser.restores):
                backups, trash = removable(cid, uid, folder, keep)
                Readable(folder).remove([*backups, *trash])
                if backups or trash:
                    print(f"Removed {len(backups)} old backups and {len(trash)} dates from the trash can in {folder}", flush=True)
            if not reading.get((cid, uid)):
                Readable(folder).squeeze(space.closing.is_set)

    shelf, shelf_busy = compact.Shelf(db, storage, kept.of), threading.Lock()

    def jobs_of(cid):
        """What the client last said about its jobs."""
        return [j for r in db.q("SELECT last_status FROM clients WHERE id=?", cid) for j in json.loads(r["last_status"] or "[]")]

    def sending_compact(cid):
        """Whether the client said so lately. One that died half-way through a backup must not look busy for ever."""
        seen = db.q("SELECT last_seen FROM clients WHERE id=?", cid)
        return bool(seen) and time.time() - (seen[0]["last_seen"] or 0) < 300 and any(j["kind"] == "compact" and j["status"] == "running" for j in jobs_of(cid))

    def tidy_compact(cid, keep):
        # Deleting needs the storage to itself, so it waits for a time when nothing uses it.
        if (sending_compact(cid) or any(r["status"] == "running" for r in browser.restores)
                or not shelf_busy.acquire(blocking=False)):
            return
        try:
            for uid, (made, compare) in shelf.changes(cid).items():
                still = wanted(cid, uid)

                def count(old, new, compare=compare, still=still):
                    gone, files = compare(old, new)
                    return sum(map(still, gone)), files
                watch.look(cid, compact.PREFIX + uid, made, count)
            if n := shelf.tidy(cid, keep, {r["src"].removeprefix(compact.PREFIX) for r in watch.waiting(cid) if r["src"].startswith(compact.PREFIX)}):
                print(f"Removed {n} old compact backups of {cid}", flush=True)
        except Exception as e:  # must not hold up the other storage
            print(f"Could not tidy the compact backups of {cid}: {e}", flush=True)
        finally:
            shelf_busy.release()

    def hourly():
        deleting.sweep()
        for c in db.q("SELECT id FROM clients"):
            copy, made = thin.safety_copy(storage, c["id"])
            if copy and c["id"] not in deleting.open and time.time() - made > thin.SAFE_DAYS * 86400:
                shutil.rmtree(copy)

    scrubber = scrub.Scrub(db, data, storage, readable_jobs)

    def scrubbing():
        wait = float(os.environ.get("HUB_SCRUB_WAIT", "600"))  # a machine that has just started has enough to do
        while not scrubber.closing.wait(wait):
            try:
                if place.ok():
                    scrubber.daily([c["id"] for c in db.q("SELECT id FROM clients")])
            except Exception as e:
                print(f"Could not check the backup disk: {e!r}", flush=True)
    threading.Thread(target=scrubbing, daemon=True).start()

    def name_of(cid, src):
        names = {i: n for i, n, _ in readable_jobs(cid)} | {compact.PREFIX + j["uid"]: j["name"] for j in shelf.jobs(cid)}
        return names.get(src, "a job")

    def strange(cid):
        """Backups with far more changes than usual that nobody has looked at, the newest of each job"""
        rows = {}
        for r in watch.waiting(cid):
            rows.setdefault(r["src"], r)
        return [{"src": src, "name": name_of(cid, src), "text": unusual.sentence(name_of(cid, src), r), "at": r["at"]} for src, r in rows.items()]

    def damage(cid):
        return (scrubber.last(cid) or {}).get("damaged", 0)

    space = usage.Usage(db, storage, readable_jobs, enforce, tidy, shelf)
    space.ready, space.hourly = place.ok, hourly
    space.start()
    tailnet = Tailnet(data, "server")

    def readable(cid, uid):
        for i, _, folder in readable_jobs(cid):
            if i == uid:
                return Readable(folder)
        raise HTTPException(404, "There are no backups here yet")

    def new_folder(client, uid, name):
        def safe(s, otherwise):
            return re.sub(r"[^\w .()-]", "_", s).strip(" .")[:60] or otherwise
        mine = folders(readable_root, re.escape(client["id"]))
        top = mine[0][2] if mine else os.path.join(readable_root, f"{safe(client['name'], 'client')}-{client['id']}")
        return os.path.join(top, f"{safe(name, 'backup')}-{uid}")

    def engine_for(src):
        """The recovery key is only ever held in memory, for the browser that gave it, until it leaves the page or 30 minutes pass without use."""
        cid, _, uid = src.partition(".")
        if uid.startswith(compact.PREFIX):
            if uid.removeprefix(compact.PREFIX) not in {j["uid"] for j in shelf.jobs(cid)}:
                raise HTTPException(404, "There are no backups here yet")
            return shelf.job(cid, uid.removeprefix(compact.PREFIX))
        if uid:
            return readable(cid, uid)
        for k, v in list(unlocked.items()):
            if v[1] < time.time():
                unlocked.pop(k, None)
        mine = (caller.get(), cid)
        found = unlocked.get(mine)
        if not found:
            raise HTTPException(423, "Enter the recovery key to open these backups")
        unlocked[mine] = (found[0], time.time() + 1800)
        return found[0]

    def lock_all(session):
        for k in list(unlocked):
            if k[0] == session:
                unlocked.pop(k, None)
    require.signed_out.append(lock_all)

    def snapshots_for(src):
        cid, _, job = src.partition(".")
        marked = kept.of(cid, job)
        e = engine_for(src)
        return [{**s, "pinned": marked.get(s["id"])} for s in e.listing(*([] if job else [browser.outside if e.prefixed else str]))]

    browser.attach(ui, "/server/sources/{src}", engine_for, snapshots_for)

    def set_pin(cid, src, body):
        if not body.keep:
            kept.remove(cid, src, body.snapshot)
        elif not kept.add(cid, src, body.snapshot, body.note.strip()):
            raise HTTPException(409, f"Only {pins.MOST} backups of one machine can be kept for ever")
        space.request(cid)
        return {"ok": True}

    @ui.put("/server/sources/{src}/pin")
    def pin(src: str, body: Pin):
        """Keeps one backup whatever the settings for old backups say."""
        cid, _, job = src.partition(".")
        if body.keep and body.snapshot not in {s["id"] for s in guarded(snapshots_for, src)}:
            raise HTTPException(404, "That backup is no longer there")
        return set_pin(cid, job, body)

    @ui.post("/server/sources/{src}/fine")
    def fine(src: str):
        """Someone has looked at an unusual backup, so old ones may be deleted again."""
        cid, _, job = src.partition(".")
        watch.fine(cid, job)
        space.request(cid)
        return {"ok": True}

    @ui.post("/server/scrub")
    def scrub_now():
        ready()
        if scrubber.busy.locked():
            raise HTTPException(409, "The disk is being checked already")
        threading.Thread(target=scrubber.daily, args=([c["id"] for c in db.q("SELECT id FROM clients")], True), daemon=True).start()
        return {"ok": True}

    def adopt_unknown():
        """List backups found on the disk even if this server's own database was lost."""
        for name in os.listdir(storage) if place.ok() else []:
            if re.fullmatch(r"c[0-9a-f]{12}", name) and os.path.isfile(os.path.join(storage, name, "config")):
                db.q("INSERT OR IGNORE INTO clients(id,name,pw_sha1,token,created,revoked) VALUES(?,?,'','',?,1)",
                     name, f"Found on disk ({name})", time.time())
        for cid in shelf.clients() if place.ok() else []:
            if db.q("INSERT OR IGNORE INTO clients(id,name,pw_sha1,token,created,revoked) VALUES(?,?,'','',?,1) RETURNING id", cid, f"Found on disk ({cid})", time.time()):
                space.request(cid)
        for cid, name, _ in folders(readable_root, "c[0-9a-f]{12}"):
            db.q("INSERT OR IGNORE INTO clients(id,name,pw_sha1,token,created,revoked) VALUES(?,?,'','',?,1)",
                 cid, f"{name}, found on disk", time.time())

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
        # Backups of Windows and Mac have the machine's own paths, and those of Docker have /host in front.
        newest = max(guarded(repo.snapshots), key=lambda s: s["time"], default=None)
        repo.prefixed = not newest or any(p == browser.root or p.startswith(browser.root + "/") for p in newest["paths"])
        unlocked[caller.get(), cid] = (repo, time.time() + 1800)
        return {"ok": True}

    @ui.post("/server/lock")
    def lock():
        lock_all(caller.get())
        return {"ok": True}

    @ui.post("/server/sources/{cid}/delete")
    def delete_encrypted(cid: str, body: Delete):
        """Only for someone signed in to the server. A client must never be able to delete backups."""
        client_row(cid)
        repo = engine_for(cid)
        guarded(repo.delete, body.snapshots)
        space.request(cid)
        return {"ok": True}

    def filling(cid=""):
        """Days until the disk, or this client's quota, is full"""
        limit = (space.storage_for(cid) or {}).get("total") if cid else monitor.disk(storage, 100)["total"]
        return forecast.days_left(space.history(cid), limit)

    @ui.get("/server")
    def overview():
        adopt_unknown()
        for c in db.q("SELECT id FROM clients WHERE encrypted_bytes IS NULL"):
            space.request(c["id"])
        d = monitor.disk(storage, 100)
        return {"full_in": forecast.words(filling()), "scrub": {"now": scrubber.now, "busy": scrubber.busy.locked(), "days": scrub.DAYS}, "address": db.get("address"), "store_running": store.running(), "disk_total": d["total"], "disk_free": d["free"],
                "storage": {"chosen": bool(place.saved), "name": place.shown(storage) if place.saved else None, "problem": place.problem()}, "undo_days": thin.SAFE_DAYS,
                "clients": [{**c, "unusual": strange(c["id"]), "scrub": scrubber.last(c["id"]), "undo": thin.safety_copy(storage, c["id"])[1], "used": space.used(c["id"]), "parts": space.parts(c["id"]), "encrypted": os.path.isfile(os.path.join(storage, c["id"], "config")),
                             "readable": [{"id": i, "name": n, "compact": False} for i, n, _ in readable_jobs(c["id"])]
                             + [{"id": compact.PREFIX + j["uid"], "name": j["name"], "compact": True} for j in shelf.jobs(c["id"])]}
                            for c in db.q("SELECT id,name,created,last_seen,last_status,revoked,quota,encrypted_only FROM clients ORDER BY name")]}

    @ui.get("/server/clients/{cid}/keep")
    def show_keep(cid: str):
        client_row(cid)
        return keep_for(cid)

    @ui.post("/server/clients/{cid}/keep/preview")
    def preview_keep(cid: str, body: Keep):
        """What these settings would delete now. Changes nothing."""
        client_row(cid)
        out = []
        for uid, name, folder in readable_jobs(cid):
            Readable(folder).collect_trash() if (cid, uid) not in converting else None
            backups, trash = removable(cid, uid, folder, body)
            out.append({"name": name, "total": len(Readable(folder).snapshots()), "backups": backups, "trash": len(trash)})
        if shelf.exists(cid):
            out += [{"name": j["name"], "total": j["total"], "backups": [j["times"][b].strftime(STAMP) for b in j["backups"]], "trash": len(j["trash"])}
                    for j in guarded(shelf.old, cid, body)]
        return out

    tasks, looked = {}, {}

    def task(src, title, work):
        """Runs work(say) in the background. Its progress and result are shown on the page."""
        cid, _, uid = src.partition(".")
        if any(t["status"] == "running" for t in tasks.values()):
            raise HTTPException(409, "Something else is still being worked on. Try again when it is done")
        client_row(cid)
        ready()
        bare = uid.removeprefix(compact.PREFIX)
        if (bare != uid and sending_compact(cid)) or ((lock := receiving.get((cid, bare))) and lock.locked()) or reading.get((cid, bare)):
            raise HTTPException(409, "This job is in use right now. Try again when it is done")
        t = tasks[src] = {"src": src, "title": title, "status": "running", "message": "Getting ready", "result": None, "started": time.time()}
        converting.add((cid, bare))

        def run():
            try:
                with shelf_busy:
                    t["result"] = work(lambda text: t.update(message=text))
                t.update(status="ok", message="")
            except Exception as e:
                t.update(status="failed", message=str(getattr(e, "detail", None) or e or type(e).__name__)[:2000])
            finally:
                converting.discard((cid, bare))
                space.request(cid)
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    def folder_of(cid, uid):
        """(name, folder) of a job kept in normal folders"""
        found = [(n, f) for i, n, f in readable_jobs(cid) if i == uid]
        if not found:
            raise HTTPException(404, "There are no normal folders for this job")
        return found[0]

    @ui.get("/server/tasks")
    def show_tasks():
        return list(tasks.values())

    @ui.post("/server/sources/{src}/leave-out")
    def leave_out(src: str, body: LeaveOut):
        """Deletes what these patterns match from every backup of one job. Only after someone has seen what that is."""
        try:
            patterns = leaveout.check(body.patterns)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        cid, _, uid = src.partition(".")
        engine = engine_for(src) if uid else None
        if engine is None:
            raise HTTPException(400, "The server cannot open encrypted backups by itself")
        if body.go and looked.get(src) != patterns:
            raise HTTPException(409, "Look at what would be deleted first")

        def work(say):
            if isinstance(engine, compact.Compact):
                result = shelf.leave_out(cid, engine.uid, patterns, body.go, say)
                names = result.pop("renamed", {})
                kept.renamed(cid, uid, names)
                watch.renamed(cid, uid, names)
            else:
                engine.collect_trash()
                result = engine.leave_out(patterns, body.go, say)
                if body.go:
                    db.q("DELETE FROM sizes WHERE client=? AND job=?", cid, uid)
            looked.pop(src, None)
            if not body.go:
                looked[src] = patterns
            return {**result, "deleted": body.go}
        return task(src, "Deleting files from old backups" if body.go else "Looking for files in old backups", work)

    @ui.post("/server/sources/{src}/to-compact")
    def to_compact(src: str):
        cid, _, uid = src.partition(".")
        name, folder = folder_of(cid, uid)
        if client_row(cid)["encrypted_only"]:
            raise HTTPException(409, ENCRYPTED_ONLY)

        def work(say):
            store = Readable(folder)
            store.collect_trash()
            copied, marked = shelf.convert(cid, uid, name, store, say), kept.of(cid, uid)
            for s in shelf.job(cid, uid).listing() if marked else []:
                if (date := time.strftime(STAMP, time.localtime(s["time"]))) in marked:
                    kept.add(cid, compact.PREFIX + uid, s["id"], marked[date])
            return {"copied": copied}
        return task(src, "Copying normal folders to compact storage", work)

    @ui.post("/server/sources/{src}/delete-folders")
    def delete_folders(src: str):
        """Only once every backup in them has a compact copy, and the job no longer adds to them."""
        cid, _, uid = src.partition(".")
        _, folder = folder_of(cid, uid)
        if any(j.get("uid") == uid and j["kind"] == "readable" for j in jobs_of(cid)):
            raise HTTPException(409, "This job still saves to these folders. Change its storage to Compact on the client first")

        def work(say):
            if left := shelf.missing(cid, uid, Readable(folder)):
                raise ReadableError(f"{len(left)} of these backups have no compact copy yet. Nothing was deleted")
            say("Checking the compact copies")
            shelf.job(cid, uid)._run("check")
            say("Deleting the folders")
            doomed = os.path.join(storage, f".deleting-{uid}")
            os.rename(folder, doomed)  # so that a half-deleted job never looks like a whole one
            shutil.rmtree(doomed)
            return {"deleted_folders": True}
        return task(src, "Deleting the old normal folders", work)

    @ui.put("/server/clients/{cid}/keep")
    def set_keep(cid: str, body: Keep):
        client_row(cid)
        db.q("UPDATE clients SET keep=? WHERE id=?", body.model_dump_json(), cid)
        space.request(cid)
        return {"ok": True}

    @ui.get("/server/sources/{cid}/old")
    def old_encrypted(cid: str):
        """Encrypted backups that the same settings would delete. The server has no key, so someone must do it by hand."""
        client_row(cid)
        marked = kept.of(cid, "")
        return [i for i in old_snapshots(guarded(engine_for(cid).listing, browser.outside), keep_for(cid)) if i not in marked]

    @ui.post("/server/clients/{cid}/undo")
    def undo(cid: str):
        """Returns encrypted backups that the client deleted."""
        client_row(cid)
        ready()
        if cid in deleting.open:
            raise HTTPException(409, "Old backups are being deleted right now. Try again when that is done")
        try:
            thin.put_back(storage, cid)
        except thin.ThinError as e:
            raise HTTPException(409, str(e)) from None
        space.request(cid)
        return {"ok": True}

    @ui.get("/server/storage")
    def storage_options():
        return place.options()

    @ui.post("/server/storage")
    def choose_storage(body: Choice):
        if not GUIDED:
            raise HTTPException(409, "STORAGE_PATH decides this. Remove HUB_ROLE from docker-compose.yml to choose here")
        restart.check()
        try:
            place.choose(body.disk, body.folder)
        except StorageError as e:
            raise HTTPException(409, str(e)) from None
        restart()
        return {"ok": True}

    @ui.get("/server/usage")
    def usage_history():
        return {"disk": space.history(""), "clients": {c["id"]: space.history(c["id"]) for c in db.q("SELECT id FROM clients")}}

    @ui.put("/server/clients/{cid}/quota")
    def set_quota(cid: str, body: Limits):
        client_row(cid)
        if body.encrypted_only is not None:
            changed = bool(client_row(cid)["encrypted_only"]) != body.encrypted_only
            db.q("UPDATE clients SET encrypted_only=? WHERE id=?", body.encrypted_only, cid)
            if changed:
                store.restart()
        db.q("UPDATE clients SET quota=?, quota_base=? WHERE id=?", body.quota, space.used(cid) or 0, cid)
        enforce()
        return {"ok": True}

    @ui.put("/server/address")
    def set_address(body: Address):
        ready()
        if db.get("address") != body.address:
            if db.q("SELECT 1 FROM clients WHERE revoked=0"):
                raise HTTPException(409, "Clients are already paired to the current address")
            certs.create(store.cert, store.key, body.address)
            db.set("address", body.address)
            store.restart()
        return {"ok": True}

    def make_code(name, cid=None, quota=None, encrypted_only=False):
        ready()
        if not db.get("address"):
            raise HTTPException(409, "Set this server's address first")
        secret = secrets.token_urlsafe(24)
        db.q("DELETE FROM invites WHERE expires<?", time.time())
        db.q("INSERT INTO invites(secret,name,expires,client,quota,encrypted_only) VALUES(?,?,?,?,?,?)", digest(secret), name, time.time() + 3600, cid, quota, encrypted_only)
        code = json.dumps({"h": db.get("address"), "p": port, "f": monitor.fingerprint(web_cert), "s": secret,
                           "r": bool(cid), **({"t": tailnet.address} if tailnet.address else {})})
        return {"code": base64.urlsafe_b64encode(code.encode()).decode(), "expires_in": 3600}

    @ui.post("/server/invites")
    def invite(body: Invite):
        return make_code(body.name, quota=body.quota, encrypted_only=body.encrypted_only)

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
        ready()
        rows = db.q("DELETE FROM invites WHERE secret=? AND expires>? RETURNING name, client, quota, encrypted_only", digest(body.secret), time.time())
        if not rows:
            raise HTTPException(403, "This code is wrong, expired or already used")
        cid, pw, token = rows[0]["client"] or "c" + secrets.token_hex(6), secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        sha = base64.b64encode(hashlib.sha1(pw.encode()).digest()).decode()
        # A machine that takes over from another keeps the quota it had.
        db.q("INSERT INTO clients(id,name,pw_sha1,token,created,quota,encrypted_bytes,keep,encrypted_only) VALUES(?,?,?,?,?,?,0,?,?) ON CONFLICT(id) DO UPDATE SET "
             "pw_sha1=excluded.pw_sha1, token=excluded.token, revoked=0",
             cid, rows[0]["name"], sha, digest(token), time.time(), rows[0]["quota"], Keep().model_dump_json(), rows[0]["encrypted_only"])
        store.restart()
        with open(store.cert) as f:
            return {"id": cid, "password": pw, "token": token, "store_port": store_port, "store_cert": f.read()}

    def agent(request, use_disk=True):
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        rows = db.q("SELECT id, name, encrypted_only FROM clients WHERE token=? AND revoked=0", digest(token)) if token else []
        if not rows:
            raise HTTPException(401, "Unknown client")
        if use_disk:
            ready()
        return rows[0]

    def job_store(client, uid, name):
        known = [f for i, _, f in readable_jobs(client["id"]) if i == uid]
        return Readable(known[0] if known else new_folder(client, uid, name), lambda: space.left(client["id"]))

    def busy():
        if converting or deleting.open or any(x.locked() for x in receiving.values()):
            return "A client is using this server right now. Try again when it is done"
        return "A restore is running. Try again when it is done" if any(r["status"] == "running" for r in browser.restores) else None
    restart.blockers.append(busy)

    def converted(client, uid):
        converting.discard((client["id"], uid))
        space.request(client["id"])

    @public.post("/readable/{uid}/convert")
    def convert_job(uid: str, body: Convert, request: Request):
        """The client sends its key for this. It is used for this request only and not kept."""
        client = agent(request)
        if not re.fullmatch(r"[0-9a-f]{8}", uid):
            raise HTTPException(400, "Invalid job")
        if client["encrypted_only"]:
            raise HTTPException(403, ENCRYPTED_ONLY)
        repo, mine = Restic(os.path.join(storage, client["id"]), body.recovery_key), (client["id"], uid)
        guarded(repo.check_connection)
        lock = receiving.get(mine)
        if mine in converting or (lock and lock.locked()):
            raise HTTPException(409, "The server is still busy with the last attempt. Try again shortly")
        converting.add(mine)
        return StreamingResponse(convert.stream(repo, set(body.snapshots), job_store(client, uid, body.name), browser.root,
                                                lambda: converted(client, uid)), media_type="application/x-ndjson")

    @public.websocket("/readable/{uid}")
    async def receive(ws: WebSocket, uid: str, name: str):
        try:
            client = agent(ws, use_disk=False)
        except HTTPException:
            return await ws.close(1008)
        if not re.fullmatch(r"[0-9a-f]{8}", uid):
            return await ws.close(1008)
        await ws.accept()
        refused = place.problem() or (ENCRYPTED_ONLY if client["encrypted_only"] else None)
        lock = receiving.setdefault((client["id"], uid), asyncio.Lock())
        if refused:
            await ws.send_text(json.dumps({"type": "failed", "message": refused}))
        elif lock.locked() or (client["id"], uid) in converting:
            await ws.send_text(json.dumps({"type": "failed", "message": "The server is still tidying up the last attempt. Try again shortly"}))
        else:
            async with lock:
                try:
                    await tunnel.receive(ws, job_store(client, uid, name))
                finally:
                    space.request(client["id"])
        try:
            await ws.close()
        except RuntimeError:
            pass  # the client had already gone

    @public.get("/readable/")
    def readable_list(request: Request):
        return [{"id": i, "name": n} for i, n, _ in readable_jobs(agent(request)["id"])]

    @public.get("/readable/{uid}/snapshots")
    def readable_snapshots(uid: str, request: Request):
        return readable(agent(request)["id"], uid).listing()

    @public.get("/readable/{uid}/{snap}/files")
    def readable_files(uid: str, snap: str, path: str, request: Request):
        return guarded(readable(agent(request)["id"], uid).ls, snap, path)

    @public.get("/readable/{uid}/{snap}/diff")
    def readable_diff(uid: str, snap: str, old: str, request: Request):
        return guarded(readable(agent(request)["id"], uid).diff, old, snap)

    @public.get("/readable/{uid}/search")
    def readable_search(uid: str, q: str, request: Request):
        cid = agent(request)["id"]
        e = readable(cid, uid)
        return browser.find(e, f"{cid}.{uid}", e.listing(), q[:200])

    @public.get("/readable/{uid}/photos")
    def readable_photos(uid: str, request: Request, month: str = ""):
        cid = agent(request)["id"]
        e = readable(cid, uid)
        return browser.album(e, f"{cid}.{uid}", e.listing(), month[:10])

    @public.get("/readable/{uid}/trash")
    def readable_trash(uid: str, path: str, request: Request):
        return guarded(readable(agent(request)["id"], uid).trash, path)

    def held(key, source):
        """Nothing is tidied away from a job while someone is copying files out of it."""
        reading[key] = reading.get(key, 0) + 1
        try:
            yield from chunks(source)
        finally:
            reading[key] -= 1

    @public.get("/readable/{uid}/versions")
    def readable_versions(uid: str, path: str, request: Request):
        return guarded(readable(agent(request)["id"], uid).versions, path)

    @public.get("/readable/{uid}/{snap}/file")
    def readable_file(uid: str, snap: str, path: str, request: Request):
        return StreamingResponse(held((agent(request)["id"], uid), guarded(readable(agent(request)["id"], uid).open_file, snap, path)), media_type="application/octet-stream")

    @public.get("/readable/{uid}/{snap}/tar")
    def readable_tar(uid: str, snap: str, path: str, request: Request):
        return StreamingResponse(held((agent(request)["id"], uid), guarded(readable(agent(request)["id"], uid).open_archive, snap, path)), media_type="application/octet-stream")

    @public.get("/compact")
    def compact_list(request: Request):
        return [{"id": j["uid"], "name": j["name"]} for j in shelf.jobs(agent(request)["id"])]

    @public.post("/compact")
    def compact_ready(request: Request):
        """Before a compact backup, the client makes sure that there is somewhere to send it."""
        client = agent(request)
        if client["encrypted_only"]:
            raise HTTPException(403, ENCRYPTED_ONLY)
        guarded(shelf.ready, client["id"])
        return {"ok": True}

    @public.get("/pins")
    def own_pins(request: Request):
        cid = agent(request)["id"]
        out = {}
        for r in db.q("SELECT src, snapshot, note FROM pins WHERE client=?", cid):
            out.setdefault(r["src"], {})[r["snapshot"]] = r["note"]
        return out

    @public.put("/pins")
    def own_pin(body: AgentPin, request: Request):
        """A client may keep a backup, but only let go of encrypted ones, which it can delete by itself in any case."""
        cid = agent(request)["id"]
        if not body.keep and body.src:
            raise HTTPException(403, "For safety, this can only be undone on the server's page")
        if body.keep and not (os.path.isfile(os.path.join(storage, cid, "snapshots", body.snapshot)) if not body.src
                              else body.snapshot in {s["id"] for s in guarded(engine_for(f"{cid}.{body.src}").listing)}):
            raise HTTPException(404, "That backup is no longer there")
        return set_pin(cid, body.src, body)

    @public.get("/usage")
    def own_usage(request: Request):
        return space.history(agent(request)["id"])

    @public.get("/parts")
    def own_parts(request: Request):
        return space.parts(agent(request)["id"])

    @public.get("/thin")
    def thinning(request: Request):
        """What the client needs to know before it deletes its old encrypted backups."""
        cid = agent(request)["id"]
        made = thin.safety_copy(storage, cid)[1]
        return {"keep": keep_for(cid).model_dump(), "next": made and made + thin.SAFE_DAYS * 86400, "days": thin.SAFE_DAYS, "pins": list(kept.of(cid, ""))}

    @public.post("/thin/start")
    def start_thinning(request: Request):
        cid = agent(request)["id"]
        if not keep_for(cid).enabled:
            raise HTTPException(409, "Deleting old backups is turned off on the server")
        try:
            deleting.start(cid)
        except (thin.ThinError, OSError) as e:
            raise HTTPException(409, str(e)) from None
        return {"ok": True}

    @public.post("/thin/finish")
    def finish_thinning(request: Request):
        cid = agent(request)["id"]
        deleting.finish(cid)
        space.request(cid)
        return {"ok": True}

    @public.api_route("/thin/repo/{path:path}", methods=["GET", "HEAD", "POST", "DELETE"])
    async def thin_repo(path: str, request: Request):
        cid, body = agent(request)["id"], await request.body() if request.method == "POST" else None
        status, headers, parts = await asyncio.to_thread(deleting.forward, cid, request.method, path, dict(request.query_params),
                                                         {k: v for k, v in request.headers.items() if k in thin.HEADERS}, body)
        return StreamingResponse(parts, status_code=status, headers=headers)

    measured = {}

    @public.post("/report")
    def report(body: Report, request: Request):
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        rows = db.q("UPDATE clients SET last_seen=?, last_status=? WHERE token=? AND revoked=0 RETURNING id, encrypted_only",
                    time.time(), json.dumps(body.model_dump()["jobs"]), digest(token))
        if not rows:
            raise HTTPException(401, "Unknown client")
        cid = rows[0]["id"]
        # Encrypted data arrives without passing through here, so measure it while a job runs and once it ends.
        runs = [(j.id, j.last_run) for j in body.jobs if j.kind in ("encrypted", "compact")]
        if measured.get(cid) != runs or any(j.kind in ("encrypted", "compact") and j.status == "running" for j in body.jobs):
            measured[cid] = runs
            space.request(cid)
        return {"storage": space.storage_for(cid) or monitor.disk(storage, db.get("storage_warn")), "used": space.used(cid),
                "tail": tailnet.address, "store_running": store.running(), "encrypted_only": bool(rows[0]["encrypted_only"]), "compact": True, "pins": True,
                "unusual": [s["text"] for s in strange(cid)], "damaged": damage(cid)}

    started = time.time()

    def status():
        d = monitor.disk(storage, db.get("storage_warn"))
        problems = monitor.low_disk("Backup storage", d) + tailnet.problems()
        if missing := place.saved and place.problem():
            problems.append(missing)
        elif (days := filling()) is not None and days < 14 and not d["low"]:
            problems.append(f"Backup storage will be full in {forecast.words(days)}, if it goes on like this")
        if not missing and db.get("address") and not store.running():
            problems.append("The storage service is not running")
        clients = []
        for c in db.q("SELECT * FROM clients WHERE revoked=0 ORDER BY name"):
            # After a restart, give clients time to check in before calling them missing.
            seen = max(c["last_seen"] or c["created"], started)
            connected = time.time() - seen <= monitor.CONTACT_GRACE
            jobs = [{k: v for k, v in j.items() if k not in ("uid", "excludes")} for j in json.loads(c["last_status"] or "[]")]
            if not connected:
                problems.append(f"{c['name']} has stopped checking in")
            problems += monitor.job_problems(jobs, c["name"])
            problems += [f"{c['name']}: {s['text']}. Old backups of it are kept until you have looked" for s in strange(c["id"])]
            problems += monitor.damaged(damage(c["id"]), f"the backup disk, in backups of {c['name']}")
            quota = space.storage_for(c["id"])
            problems += monitor.quota_problems(quota, f"{c['name']}'s quota")
            clients.append({"id": c["id"], "storage": quota, "name": c["name"], "connected": connected, "last_seen": c["last_seen"], "jobs": jobs})
        return {"problems": problems, "storage": d, "clients": clients}

    def summary():
        """Lines for the weekly message"""
        s, d = status(), monitor.disk(storage, 100)
        full, out = forecast.words(filling()), []
        out.append("Everything is fine." if not s["problems"] else "Needs a look:\n" + "\n".join("- " + p for p in s["problems"]))
        out.append(f"\nBackup disk: {d['used_percent']}% full, {monitor.gib(d['free'])} free." + (f" Full in {full}, if it goes on like this." if full else ""))
        for c in s["clients"]:
            out.append(f"\n{c['name']}, {monitor.gib(space.used(c['id']) or 0)}")
            out += [monitor.job_line(j) for j in c["jobs"]] or ["- No jobs yet"]
        return out

    messages = alerts.Alerts(db, lambda: "server", lambda: status()["problems"], summary)
    messages.start()

    return [ui, public, messages.router(require), tailnet.router(require), *monitor.routers(db, require, "server", port, web_cert, status)], lambda: (tailnet.close(), messages.closing.set(), scrubber.close(), space.close(), deleting.close(), store.close())
