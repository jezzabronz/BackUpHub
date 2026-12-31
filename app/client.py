"""Client role: chooses what to back up, runs it, and browses and restores it."""
import base64
import datetime
import hashlib
import json
import os
import secrets
import socket
import ssl
import threading
import time
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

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


def build(data, require):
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

    def job_row(jid):
        rows = db.q("SELECT * FROM jobs WHERE id=?", jid)
        if not rows:
            raise HTTPException(404, "No such job")
        j = rows[0]
        return {**j, "paths": json.loads(j["paths"]), "excludes": json.loads(j["excludes"]),
                "schedule": json.loads(j["schedule"])}

    def engine(j):
        return restic() if j["kind"] == "encrypted" else Plain(os.path.join(plain_root, str(j["id"])))

    def report(j, status, message):
        s = db.get("server")
        if not s:
            return
        try:
            with httpx.Client(verify=pinned_context(s["web_cert"]), timeout=10) as c:
                c.post(f"https://{s['host']}:{s['port']}/api/agent/report",
                       headers={"Authorization": f"Bearer {s['token']}"},
                       json={"status": status, "job": j["name"], "message": message[:500]}).raise_for_status()
        except httpx.HTTPError as e:
            print(f"Could not report to the server: {type(e).__name__}", flush=True)

    def execute(j, run):
        snapshot, message = None, ""
        try:
            paths = [inside(p) for p in j["paths"]]
            missing = [outside(p) for p in paths if not os.path.lexists(p)]
            if missing:
                raise ResticError("Not found: " + ", ".join(missing))
            if j["kind"] == "encrypted":
                summary, warnings = engine(j).backup(paths, j["excludes"],
                                                     lambda m: progress.__setitem__(run, m.get("percent_done", 0)),
                                                     tag=j["name"])
                snapshot = summary["snapshot_id"]
            else:
                snapshot, warnings = engine(j).backup(paths, j["excludes"])
            status, message = ("warning" if warnings else "ok"), "\n".join(warnings[:50])
        except Exception as e:
            status, message = "failed", getattr(e, "detail", None) or str(e) or type(e).__name__
        finally:
            busy.release()
            progress.pop(run, None)
        db.q("UPDATE runs SET finished=?, status=?, snapshot=?, message=? WHERE id=?",
             time.time(), status, snapshot, message, run)
        report(j, status, message)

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
        return {**j, "next": following and following.timestamp()}

    @ui.get("/client")
    def overview():
        s = db.get("server")
        return {"server": s and {"host": s["host"], "id": s["id"]},
                "clock": time.strftime("%H:%M %Z"),
                "jobs": [with_next(job_row(r["id"])) for r in db.q("SELECT id FROM jobs ORDER BY name")],
                "runs": [{**r, "progress": progress.get(r["id"])}
                         for r in db.q("SELECT * FROM runs ORDER BY id DESC LIMIT 50")]}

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
        for p in body.paths:
            inside(p)
        return db.q("INSERT INTO jobs(name,kind,paths,excludes,schedule,schedule_set) VALUES(?,?,?,?,?,?) RETURNING id",
                    body.name, body.kind, json.dumps(body.paths), json.dumps(body.excludes),
                    body.schedule.model_dump_json(), time.time())[0]

    @ui.put("/client/jobs/{jid}/schedule")
    def set_schedule(jid: int, body: Schedule):
        job_row(jid)
        db.q("UPDATE jobs SET schedule=?, schedule_set=? WHERE id=?", body.model_dump_json(), time.time(), jid)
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

    stopping = threading.Event()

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
    return [ui], stopping.set
