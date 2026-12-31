"""Client role: chooses what to back up, runs it, and browses and restores it."""
import base64
import datetime
import hashlib
import json
import os
import secrets
import shutil
import socket
import ssl
import threading
import time
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import monitor, places
from .browser import Browser
from .core import DB
from .encrypted import Restic, ResticError
from .plain import Plain
from .schedule import Schedule, around

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, paths TEXT, excludes TEXT,
  schedule TEXT, schedule_set REAL);
CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, job INTEGER, started REAL, finished REAL,
  status TEXT, snapshot TEXT, message TEXT);
"""


class PairCode(BaseModel):
    code: str = Field(max_length=2000)
    recovery_key: str = Field(default="", max_length=200)


class Job(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    kind: Literal["encrypted", "plain"]
    paths: list[str] = Field(min_length=1)
    excludes: list[str] = []
    schedule: Schedule = Schedule()


def pinned_context(pem):
    """Trust exactly this certificate, whatever address it is reached by."""
    ctx = ssl.create_default_context(cadata=pem)
    ctx.check_hostname = False
    return ctx


def fetch_cert(host, port, fingerprint):
    ctx = ssl._create_unverified_context()
    with socket.create_connection((host, port), 10) as raw, ctx.wrap_socket(raw) as s:
        der = s.getpeercert(True)
    if not secrets.compare_digest(hashlib.sha256(der).hexdigest(), fingerprint):
        raise HTTPException(400, "The server's identity does not match this code")
    return ssl.DER_cert_to_PEM_cert(der)


def build(data, require, port, web_cert_path):
    browser = Browser()
    inside, outside = browser.inside, browser.outside
    plain_root = os.environ.get("HUB_PLAIN", "/plain")
    db = DB(os.path.join(data, "client.db"), SCHEMA)
    db.q("UPDATE runs SET status='failed', finished=?, message='Interrupted by a restart' WHERE status='running'",
         time.time())
    cert = os.path.join(data, "remote.crt")
    progress, busy = {}, threading.Lock()
    ui = APIRouter(prefix="/api", dependencies=[Depends(require)])

    def restic():
        s = db.get("server")
        if not s:
            raise HTTPException(409, "Pair with a server first")
        return Restic(f"rest:https://{s['id']}:{s['password']}@{s['host']}:{s['store_port']}/{s['id']}/",
                      db.get("key"), cert, os.path.join(data, "cache"))

    def skipped(paths, kind):
        """Our own folders inside these paths. Copying the plain backups into themselves would fill the disk."""
        plain = places.seen_under(browser.root, plain_root)
        if kind == "plain" and any(places.below(p, own) is not None for p in paths for own in plain):
            raise HTTPException(400, "Plain backups cannot include the folder they are stored in")
        own = plain + places.seen_under(browser.root, os.path.join(data, "cache"))
        # An encrypted job may be pointed straight at the plain backups, to send them to the server.
        return [o for o in own if not any(places.below(p, o) is not None for p in paths)]

    def check(body):
        skipped([inside(p) for p in body.paths], body.kind)

    def same_disk(j):
        """Plain backups on the same disk as the originals are lost with it."""
        try:
            return j["kind"] == "plain" and any(os.stat(inside(p)).st_dev == os.stat(plain_root).st_dev for p in j["paths"])
        except OSError:
            return False

    def job_row(jid):
        rows = db.q("SELECT * FROM jobs WHERE id=?", jid)
        if not rows:
            raise HTTPException(404, "No such job")
        j = rows[0]
        return {**j, "paths": json.loads(j["paths"]), "excludes": json.loads(j["excludes"]),
                "schedule": json.loads(j["schedule"])}

    def engine(j):
        return restic() if j["kind"] == "encrypted" else Plain(os.path.join(plain_root, str(j["id"])))

    contact = {"ok_at": time.time(), "error": "", "reply": None}
    wake, stopping = threading.Event(), threading.Event()

    def job_status(j):
        """Uses the last finished run, so a retry in progress does not hide a failure."""
        done = db.q("SELECT * FROM runs WHERE job=? AND status!='running' ORDER BY id DESC LIMIT 1", j["id"])
        good = db.q("SELECT max(finished) AS t FROM runs WHERE job=? AND status IN ('ok','warning')", j["id"])[0]["t"]
        running = bool(db.q("SELECT 1 FROM runs WHERE job=? AND status='running'", j["id"]))
        schedule, now = Schedule(**j["schedule"]), datetime.datetime.now()
        late, _ = around(schedule, now - datetime.timedelta(hours=2))
        _, following = around(schedule, now)
        overdue = bool(late and not running and late.timestamp() > j["schedule_set"] and (good or 0) < late.timestamp())
        last = done[0] if done else {}
        return {"id": j["id"], "name": j["name"], "kind": j["kind"],
                "status": "running" if running else last.get("status", "never"), "failing": last.get("status") == "failed",
                "overdue": overdue, "message": (last.get("message") or "")[:500], "last_run": last.get("finished"),
                "last_success": good, "next": following and following.timestamp()}

    def all_jobs():
        return [job_status(job_row(r["id"])) for r in db.q("SELECT id FROM jobs ORDER BY name")]

    def check_in():
        """Tell the server how things are. This is also how each side notices the other has gone."""
        s = db.get("server")
        if not s:
            return
        try:
            with httpx.Client(verify=pinned_context(s["web_cert"]), timeout=10) as c:
                r = c.post(f"https://{s['host']}:{s['port']}/api/agent/report",
                           headers={"Authorization": f"Bearer {s['token']}"}, json={"jobs": all_jobs()})
            if r.status_code == 401:
                contact.update(error="the server no longer accepts this machine", ok_at=0)
                return
            r.raise_for_status()
            contact.update(ok_at=time.time(), error="", reply=r.json())
        except (OSError, ValueError, httpx.HTTPError) as e:
            contact["error"] = type(e).__name__

    def heartbeat():
        while not stopping.is_set():
            try:
                check_in()
            except Exception as e:
                print(f"Check-in problem: {e!r}", flush=True)
            wake.wait(float(os.environ.get("HUB_HEARTBEAT", "60")))
            wake.clear()

    def status():
        jobs, warn, s = all_jobs(), db.get("storage_warn"), db.get("server")
        out = {"jobs": jobs, "problems": monitor.job_problems(jobs), "server": None, "storage": None, "plain_storage": None}
        if s:
            connected = time.time() - contact["ok_at"] <= monitor.CONTACT_GRACE
            out["server"] = {"address": s["host"], "connected": connected, "last_contact": contact["ok_at"] or None}
            if not connected:
                out["problems"].append(f"Cannot reach the backup server at {s['host']}" + (f" ({contact['error']})" if contact["error"] else ""))
            reply = contact["reply"]
            if reply:
                out["storage"] = reply["storage"]
                out["problems"] += monitor.low_disk("Backup server storage", reply["storage"])
                if connected and not reply["store_running"]:
                    out["problems"].append("The storage service on the backup server is not running")
        if any(j["kind"] == "plain" for j in jobs):
            out["plain_storage"] = monitor.disk(plain_root, warn)
            out["problems"] += monitor.low_disk("Plain backup disk", out["plain_storage"])
        return out

    def execute(j, run):
        snapshot, message = None, ""

        def on_progress(p):
            total, done = p["bytes_total"], p["bytes_done"]
            # Between files there is nothing current, so keep showing the last one.
            current = [outside(f) for f in p["current"]] or progress.get(run, {}).get("current", [])
            # Only a finished run is 100%: restic still has its index to save after the last file.
            percent = None if p["counting"] or not total else min(99, int(100 * done / total))
            progress[run] = {**p, "current": current, "percent": percent}

        try:
            paths = [inside(p) for p in j["paths"]]
            missing = [outside(p) for p in paths if not os.path.lexists(p)]
            if missing:
                raise ResticError("Not found: " + ", ".join(missing))
            skip = skipped(paths, j["kind"])
            if j["kind"] == "encrypted":
                summary, warnings = engine(j).backup(paths, j["excludes"], on_progress, tag=j["name"], skip=skip)
                snapshot = summary["snapshot_id"]
            else:
                snapshot, warnings = engine(j).backup(paths, j["excludes"], on_progress=on_progress, skip=skip)
            status, message = ("warning" if warnings else "ok"), "\n".join(warnings[:50])
        except Exception as e:
            status, message = "failed", getattr(e, "detail", None) or str(e) or type(e).__name__
        finally:
            busy.release()
            progress.pop(run, None)
        db.q("UPDATE runs SET finished=?, status=?, snapshot=?, message=? WHERE id=?",
             time.time(), status, snapshot, message, run)
        wake.set()

    def launch(j):
        """Start a job, or return None if another is still running."""
        if not busy.acquire(blocking=False):
            return None
        try:
            run = db.q("INSERT INTO runs(job,started,status) VALUES(?,?,'running') RETURNING id", j["id"], time.time())[0]["id"]
            threading.Thread(target=execute, args=(j, run), daemon=True).start()
            return run
        except BaseException:
            busy.release()
            raise

    def with_next(j):
        _, following = around(Schedule(**j["schedule"]), datetime.datetime.now())
        return {**j, "next": following and following.timestamp(), "same_disk": same_disk(j)}

    @ui.get("/client")
    def overview():
        s = db.get("server")
        return {"server": s and {"host": s["host"], "id": s["id"]}, "problems": status()["problems"],
                "clock": time.strftime("%H:%M %Z"),
                "jobs": [with_next(job_row(r["id"])) for r in db.q("SELECT id FROM jobs ORDER BY name")],
                "runs": [{**r, "progress": progress.get(r["id"])}
                         for r in db.q("SELECT * FROM runs ORDER BY id DESC LIMIT 50")]}

    @ui.get("/client/progress")
    def live():
        """What is being backed up right now. Small, because the page asks every second."""
        rows = db.q("SELECT r.id, r.started, j.name FROM runs r JOIN jobs j ON j.id=r.job WHERE r.status='running' ORDER BY r.id DESC LIMIT 1")
        return {"running": {**rows[0], "elapsed": max(0, time.time() - rows[0]["started"]), "progress": progress.get(rows[0]["id"])} if rows else None}

    @ui.post("/client/pair")
    def pair(body: PairCode):
        if db.get("server"):
            raise HTTPException(409, "Already paired")
        try:
            c = json.loads(base64.urlsafe_b64decode(body.code.strip()))
            host, port, fp, secret = str(c["h"]), int(c["p"]), str(c["f"]), str(c["s"])
            replacing = bool(c.get("r"))
        except (ValueError, KeyError, TypeError):
            raise HTTPException(400, "That is not a valid pairing code") from None
        key = body.recovery_key.strip()
        if replacing and not key:
            raise HTTPException(400, "This code replaces a lost machine, so its recovery key is needed too")
        if key and not replacing:
            raise HTTPException(400, "A recovery key only goes with a code made by Replace this machine")
        try:
            web_cert = fetch_cert(host, port, fp)
            with httpx.Client(verify=pinned_context(web_cert), timeout=20) as http:
                res = http.post(f"https://{host}:{port}/api/agent/pair", json={"secret": secret})
        except (OSError, httpx.HTTPError) as e:
            raise HTTPException(502, f"Could not reach the server: {e}") from None
        if res.status_code != 200:
            raise HTTPException(400, res.json().get("detail", "The server refused"))
        r = res.json()
        with open(cert, "w") as f:
            f.write(r.pop("store_cert"))
        db.set("key", key or db.get("key") or secrets.token_urlsafe(32))
        db.set("server", {**r, "host": host, "port": port, "web_cert": web_cert})
        for attempt in range(10):
            try:
                restic().check_connection() if replacing else restic().init()
                break
            except ResticError as e:
                if attempt == 9:
                    db.q("DELETE FROM settings WHERE k='server'")
                    if replacing:
                        db.q("DELETE FROM settings WHERE k='key'")
                        raise HTTPException(400, f"Could not open the old backups. Check the recovery key, then make a new code. {e}") from None
                    raise HTTPException(502, f"Could not create the storage: {e}") from None
                time.sleep(0.3)
        contact.update(ok_at=time.time(), error="", reply=None)
        wake.set()
        return {"recovery_key": db.get("key")}

    @ui.get("/client/recovery-key")
    def recovery_key():
        return {"recovery_key": db.get("key")}

    @ui.get("/client/files")
    def files(path: str = "/"):
        try:
            with os.scandir(inside(path)) as it:
                return sorted(({"name": e.name, "path": outside(e.path), "dir": e.is_dir(follow_symlinks=False)}
                               for e in it), key=lambda n: (not n["dir"], n["name"].lower()))
        except OSError as e:
            raise HTTPException(400, e.strerror) from None

    @ui.post("/client/jobs")
    def add_job(body: Job):
        check(body)
        # Never reuse the number of a deleted job, because its plain backups may still be in that folder.
        used = [r["id"] for r in db.q("SELECT id FROM jobs")]
        used += [int(n) for n in (os.listdir(plain_root) if os.path.isdir(plain_root) else []) if n.isdecimal()]
        return db.q("INSERT INTO jobs(id,name,kind,paths,excludes,schedule,schedule_set) VALUES(?,?,?,?,?,?,?) RETURNING id",
                    max(used, default=0) + 1, body.name, body.kind, json.dumps(body.paths), json.dumps(body.excludes),
                    body.schedule.model_dump_json(), time.time())[0]

    @ui.put("/client/jobs/{jid}")
    def edit_job(jid: int, body: Job):
        old = job_row(jid)
        if body.kind != old["kind"]:
            raise HTTPException(400, "The storage type cannot be changed. Add a new job instead")
        check(body)
        since = old["schedule_set"] if body.schedule.model_dump() == old["schedule"] else time.time()
        db.q("UPDATE jobs SET name=?, paths=?, excludes=?, schedule=?, schedule_set=? WHERE id=?", body.name, json.dumps(body.paths),
             json.dumps(body.excludes), body.schedule.model_dump_json(), since, jid)
        return {"ok": True}

    @ui.delete("/client/jobs/{jid}")
    def delete_job(jid: int):
        """Forgets the job. Its finished backups stay where they are."""
        j = job_row(jid)
        # Holding this means no backup can be running, or start while the job goes away.
        if not busy.acquire(blocking=False):
            raise HTTPException(409, "Wait for the running backup to finish first")
        try:
            db.q("DELETE FROM jobs WHERE id=?", jid)
            db.q("DELETE FROM runs WHERE job=?", jid)
            if j["kind"] == "plain" and not engine(j).snapshots():
                shutil.rmtree(os.path.join(plain_root, str(jid)), ignore_errors=True)
        finally:
            busy.release()
        return {"ok": True}

    @ui.post("/client/jobs/{jid}/run")
    def run_job(jid: int):
        run = launch(job_row(jid))
        if run is None:
            raise HTTPException(409, "A backup is already running")
        return {"run": run}

    def engine_for(src):
        if src == "remote":
            return restic()
        if not src.isdigit():
            raise HTTPException(404, "No such job")
        return engine(job_row(int(src)))

    def snapshots_for(src):
        if src == "remote":
            return restic().listing(browser.outside)
        j = job_row(int(src)) if src.isdigit() else engine_for(src)
        return [{"id": r["snapshot"], "time": r["started"], "name": j["name"], "paths": j["paths"], "status": r["status"]}
                for r in db.q("SELECT * FROM runs WHERE job=? AND snapshot IS NOT NULL ORDER BY id DESC", j["id"])]

    browser.attach(ui, "/client/sources/{src}", engine_for, snapshots_for)

    def scheduler():
        while not stopping.wait(5):
            try:
                for r in db.q("SELECT id FROM jobs"):
                    j = job_row(r["id"])
                    due, _ = around(Schedule(**j["schedule"]), datetime.datetime.now())
                    last = db.q("SELECT max(started) AS t FROM runs WHERE job=?", j["id"])[0]["t"] or 0
                    # A run missed while this machine was off, or busy, starts as soon as it can.
                    if due and due.timestamp() > max(last, j["schedule_set"]):
                        launch(j)
            except Exception as e:
                print(f"Scheduler problem: {e!r}", flush=True)

    threading.Thread(target=scheduler, daemon=True).start()
    threading.Thread(target=heartbeat, daemon=True).start()

    def stop():
        stopping.set()
        wake.set()

    return [ui, *monitor.routers(db, require, "client", port, web_cert_path, status)], stop
