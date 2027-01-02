"""Client role: chooses what to back up, runs it, and browses and restores it."""
import base64
import datetime
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import ssl
import threading
import time
import urllib.parse
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import alerts, cloud, copies, databases, forecast, monitor, native, places, proof, rescue, speed, suggest, thin, tray, tunnel, unusual
from .browser import Browser, guarded
from .compact import END, PREFIX, Compact
from .core import DB, restart
from .encrypted import Restic, ResticError
from .remote import RemoteReadable
from .retention import Keep, old_snapshots
from .route import Route
from .schedule import Schedule, around
from .tailnet import Tailnet

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, paths TEXT, excludes TEXT,
  schedule TEXT, schedule_set REAL, uid TEXT, convert TEXT);
CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, job INTEGER, started REAL, finished REAL,
  status TEXT, snapshot TEXT, message TEXT);
""" + unusual.SCHEMA


class Auto(BaseModel):
    auto: bool


class PairCode(BaseModel):
    code: str = Field(max_length=2000)
    recovery_key: str = Field(default="", max_length=200)


class Pin(BaseModel):
    snapshot: str = Field(max_length=64)
    note: str = Field(default="", max_length=100)
    keep: bool = True


class Look(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=1000)
    excludes: list[str] = Field(default=[], max_length=1000)


SECRET = ("encrypted", "cloud")  # the server must not learn what is in these


class DockerAccess(BaseModel):
    docker: bool


class Job(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    kind: Literal["encrypted", "compact", "readable", "copies", "cloud"]
    paths: list[str] = []  # not used by copies, which are of the server on this machine
    excludes: list[str] = []
    schedule: Schedule = Schedule()
    databases: bool = False  # make safe copies of databases first
    unencrypt: bool = False  # when switching to readable, also convert the backups already made


def pinned_context(pem):
    """Trust exactly this certificate, whatever address it is reached by."""
    ctx = ssl.create_default_context(cadata=pem)
    ctx.check_hostname = False
    return ctx


def build(data, require, port, web_cert_path):
    browser = Browser()
    outside = browser.outside
    db = DB(os.path.join(data, "client.db"), SCHEMA)
    for column in {"uid", "convert", "databases"} - {c["name"] for c in db.q("PRAGMA table_info(jobs)")}:
        db.q(f"ALTER TABLE jobs ADD COLUMN {column} TEXT")
    db.q("UPDATE jobs SET uid=lower(hex(randomblob(4))) WHERE uid IS NULL")
    db.q("UPDATE runs SET status='failed', finished=?, message='Interrupted by a restart' WHERE status='running'",
         time.time())
    cert = os.path.join(data, "remote.crt")
    progress, busy = {}, threading.Lock()
    ui = APIRouter(prefix="/api", dependencies=[Depends(require)])

    watch, docker = unusual.Watch(db), databases.Docker(browser.root)

    def target():
        s = db.get("server")
        return s and {"host": s["host"], "port": s["port"], "store_port": s["store_port"], "tail": s.get("tail"),
                      "fingerprint": hashlib.sha256(ssl.PEM_cert_to_DER_cert(s["web_cert"])).hexdigest()}

    tailnet = Tailnet(data, "client")
    route = Route(target, tailnet, lambda: speed.Limit(**(db.get("speed") or {})).rate())
    route.limited = lambda: bool((db.get("speed") or {}).get("enabled"))

    def restic():
        s = db.get("server")
        if not s:
            raise HTTPException(409, "Pair with a server first")
        return Restic(f"rest:https://{s['id']}:{s['password']}@{s['host']}:{s['store_port']}/{s['id']}/",
                      db.get("key"), cert, os.path.join(data, "cache"), proxy=route.url())

    def in_cloud():
        place = db.get("cloud")
        if not place:
            raise HTTPException(409, "Set up cloud storage under Settings first")
        return cloud.Cloud(place, os.path.join(data, "cache"), route.slow_url(), route.bucket.rate())
    route.cloud = lambda: db.get("cloud") and cloud.host(db.get("cloud"))

    def compact(uid):
        s = db.get("server")
        if not s:
            raise HTTPException(409, "Pair with a server first")
        return Compact(f"rest:https://{s['id']}{END}:{s['password']}@{s['host']}:{s['store_port']}/{s['id']}{END}/", uid, cacert=cert,
                       cache_dir=os.path.join(data, "cache"), proxy=route.url())

    def compact_ready():
        """The server makes the storage the first time."""
        with on_server() as c:
            r = c.post("/api/agent/compact", timeout=120)
        if r.status_code != 200:
            raise ResticError("The server needs the newest BackUpHub version for compact backups" if r.status_code in (404, 405) else r.json().get("detail", "The server refused"))

    def on_server(**options):
        """An HTTP client for the server, signed in as this machine."""
        s = db.get("server")
        if not s:
            raise HTTPException(409, "Pair with a server first")
        return httpx.Client(base_url=f"https://{s['host']}:{s['port']}", verify=pinned_context(s["web_cert"]),
                            headers={"Authorization": f"Bearer {s['token']}"}, timeout=60, proxy=route.url(), **options)

    server_data = os.environ.get("HUB_SERVER_DATA")  # set when this machine is a server too

    def send_folder(uid, name, root, filter_text, on_progress):
        s = db.get("server")
        if not s:
            raise HTTPException(409, "Pair with a server first")
        return tunnel.send(f"wss://{s['host']}:{s['port']}/api/agent/readable/{uid}?name={urllib.parse.quote(name, safe='')}",
                           pinned_context(s["web_cert"]), s["token"], root, filter_text, on_progress, route.url())

    def send_readable(j, paths, skip, on_progress):
        return send_folder(j["uid"], j["name"], browser.root, tunnel.rules([outside(p) for p in paths], j["excludes"], [outside(p) for p in skip]), on_progress)

    def send_copies(run):
        """Returns warnings. One job that cannot be sent does not hold up the others."""
        if not server_data:
            raise ResticError("There is no backup server on this machine any more")
        kept = copies.storage_of(server_data)
        todo, failed, warnings = copies.parts(kept, server_data) if kept else [], [], []
        if not todo:
            raise ResticError("This server has no backups to copy yet")
        for n, (uid, name, folder) in enumerate(todo, 1):
            shown = name.removesuffix(copies.MARK)

            def on_progress(p, n=n, shown=shown):
                done, total = p["bytes_done"], p["bytes_total"]
                progress[run] = {**p, "percent": min(99, int(100 * done / total)) if total else None, "step": f"Copying {n} of {len(todo)}: {shown}"}
            try:
                # Restic's locks come and go all the time, and mean nothing in a copy.
                locks = ["/locks/*"] if os.path.isfile(os.path.join(folder, "config")) else []
                warnings += [f"{shown}: {w}" for w in send_folder(uid, name, folder, tunnel.rules(["/"], locks, []), on_progress)[1]]
            except Exception as e:
                failed.append(f"{shown}: {getattr(e, 'detail', None) or e or type(e).__name__}")
        if failed:
            raise ResticError(f"{len(failed)} of {len(todo)} copies failed. " + "\n".join(failed))
        return warnings

    def job_row(jid):
        rows = db.q("SELECT * FROM jobs WHERE id=?", jid)
        if not rows:
            raise HTTPException(404, "No such job")
        j = rows[0]
        return {**j, "paths": json.loads(j["paths"]), "excludes": json.loads(j["excludes"]),
                "schedule": json.loads(j["schedule"]), "databases": bool(int(j["databases"] or 0))}

    def engine(j):
        if j["kind"] == "encrypted":
            return restic()
        if j["kind"] == "cloud":
            return in_cloud()
        if j["kind"] == "compact":
            return compact(j["uid"])
        if j["kind"] == "readable":
            return RemoteReadable(on_server, j["uid"])
        raise HTTPException(400, "This job kept its copies on this machine, which is no longer offered. Delete it and add a new one")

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
                "last_success": good, "proof": db.get("proof-" + j["uid"]), "next": following and following.timestamp()}

    def all_jobs():
        return [job_status(job_row(r["id"])) for r in db.q("SELECT id FROM jobs ORDER BY name")]

    def check_in():
        """Tell the server how things are. This is also how each side notices the other has gone."""
        s = db.get("server")
        if not s:
            return
        # The patterns are only for the server to suggest when someone there cleans up old backups. Those of encrypted jobs
        # stay here, because they can name files and folders that the server must not know about.
        more = {r["id"]: {"uid": r["uid"], "excludes": [] if r["kind"] in SECRET else json.loads(r["excludes"])} for r in db.q("SELECT id, uid, kind, excludes FROM jobs")}

        def told(j):
            """Problems with an encrypted job can name its files, which the server must not know."""
            if j["kind"] not in SECRET:
                return j
            return {**j, "message": "See that machine's own page" if j["message"] else "",
                    "proof": j["proof"] and {**j["proof"], "message": "" if j["proof"]["ok"] else "See that machine's own page"}}
        try:
            with on_server() as c:
                r = c.post("/api/agent/report", json={"jobs": [{**told(j), **more[j["id"]]} for j in all_jobs() if j["id"] in more]}, timeout=10)
            if r.status_code == 401:
                contact.update(error="the server no longer accepts this machine", ok_at=0)
                return
            r.raise_for_status()
            contact.update(ok_at=time.time(), error="", reply=r.json())
            tail = contact["reply"].get("tail")
            # Remembered for the day the server can only be reached that way. Not forgotten when Tailscale is briefly off.
            if tail and tail != s.get("tail"):
                db.set("server", {**s, "tail": tail})
        except (OSError, ValueError, httpx.HTTPError) as e:
            contact["error"] = type(e).__name__
            route.forget()  # the server may have moved, or something else may have its old address

    def heartbeat():
        while not stopping.is_set():
            try:
                check_in()
            except Exception as e:
                print(f"Check-in problem: {e!r}", flush=True)
            wake.wait(float(os.environ.get("HUB_HEARTBEAT", "60")))
            wake.clear()

    def status():
        jobs, s = all_jobs(), db.get("server")
        cleaned = db.get("cloud-thin") or {}
        out = {"jobs": jobs, "problems": monitor.job_problems(jobs) + tailnet.problems(), "server": None, "storage": None}
        for r in watch.waiting(""):
            name = next((j["name"] for j in db.q("SELECT name, uid FROM jobs") if j["uid"] == r["src"]), None)
            if name:
                out["problems"].append(unusual.sentence(name, r) + ". Old encrypted backups are kept until you have looked. Open it under Jobs")
        if cleaned.get("error"):
            out["problems"].append("Old backups in cloud storage could not be deleted: " + cleaned["error"])
        if s:
            connected = time.time() - contact["ok_at"] <= monitor.CONTACT_GRACE
            out["server"] = {"address": s["host"], "connected": connected, "last_contact": contact["ok_at"] or None}
            if not connected:
                out["problems"].append(f"Cannot reach the backup server at {s['host']}" + (f" ({contact['error']})" if contact["error"] else ""))
            reply = contact["reply"]
            if reply:
                out["storage"] = reply["storage"]
                out["problems"] += [t + ". Look at it on the server's page" for t in reply.get("unusual", [])] + monitor.damaged(reply.get("damaged", 0), "the server's disk, in this machine's backups")
                out["problems"] += (monitor.quota_problems(reply["storage"]) if reply["storage"].get("quota")
                                    else monitor.low_disk("Backup server storage", reply["storage"]))
                if connected and not reply["store_running"]:
                    out["problems"].append("The storage service on the backup server is not running")
        return out

    def check_quota():
        """The server refuses readable backups itself. Encrypted ones go straight to its storage service, so stop here."""
        if ((contact["reply"] or {}).get("storage") or {}).get("full"):
            raise ResticError("The backup quota is full. Ask whoever runs the backup server for a bigger quota.")

    def unencrypt(j, run):
        """Has the server convert this job's older encrypted backups. A problem must not hold up the new backup, so it is
        returned as a warning, and the next run tries again."""
        if not j["convert"]:
            return None

        def on_progress(p):
            progress[run] = {"counting": False, "bytes_done": p["bytes_done"], "bytes_total": p["bytes_total"], "files_done": 0, "files_total": 0,
                             "seconds_left": None, "percent": min(99, int(100 * p["bytes_done"] / (p["bytes_total"] or 1))),
                             "current": [], "step": f"Unencrypting backup {p['number']} of {p['of']} on the server"}
        try:
            engine(j).convert(j["name"], db.get("key"), json.loads(j["convert"]), on_progress)
        except Exception as e:
            return f"The older backups are not unencrypted yet, and the next backup will try again: {getattr(e, 'detail', None) or e}"
        finally:
            progress.pop(run, None)
        db.q("UPDATE jobs SET convert=NULL WHERE id=?", j["id"])
        return None

    exports = os.path.join(data, "exports")

    def save_databases(j, run, paths, skip):
        """Returns (folders to back up as well, warnings). A database that cannot be copied does not hold up the backup."""
        def say(text):
            progress[run] = {"counting": False, "bytes_done": 0, "bytes_total": 0, "files_done": 0, "files_total": 0, "seconds_left": None, "percent": None, "current": [], "step": text}
        folder = os.path.join(exports, j["uid"])
        try:
            say("Looking for databases")
            n, warnings = databases.export(folder, browser.root, paths, j["excludes"], skip, docker if db.get("docker") else None, say)
            found = places.seen_under(browser.root, folder)[:1]
            if n and not found:
                return [], [*warnings, "The safe copies of databases could not be added to this backup"]
            return found if n else [], warnings
        except Exception as e:
            return [], [f"Databases were not copied safely: {e or type(e).__name__}"]
        finally:
            progress.pop(run, None)

    def notice(j, summary):
        """Compares an encrypted backup with the one before it. The server does this for the other kinds."""
        total = summary.get("files_changed", 0) + summary.get("files_unmodified", 0)
        now = {"files": total + summary.get("files_new", 0), "what": [j["paths"], j["excludes"], j["databases"]]}
        last = db.get("files-" + j["uid"])
        db.set("files-" + j["uid"], now)
        if last and last["what"] == now["what"]:
            watch.record("", j["uid"], summary["snapshot_id"], summary.get("files_changed", 0) + max(0, last["files"] - total), last["files"])

    def prove(j, snapshot, run=None):
        """A test restore of some files. What goes wrong is a problem of its own, and not of the backup that has just run."""
        def say(n, of):
            if run:
                progress[run] = {"counting": False, "bytes_done": 0, "bytes_total": 0, "files_done": 0, "files_total": 0, "seconds_left": None,
                                 "percent": None, "current": [], "step": f"Testing a restore, file {n} of {of}"}
        try:
            e = engine(j)
            made = next(s["time"] for s in (e.listing(outside) if e.prefixed else e.listing()) if s["id"] == snapshot)
            result = proof.run(e, snapshot, made, [browser.stored(e, p) for p in j["paths"]],
                               lambda p: (native.real(p if e.prefixed else browser.root + p), outside(p) if e.prefixed else p), on_progress=say)
        except Exception as x:
            result = {"ok": False, "files": 0, "compared": 0, "bytes": 0, "message": str(getattr(x, "detail", None) or x or type(x).__name__)[:500]}
        db.set("proof-" + j["uid"], {**result, "at": time.time()})
        return result

    def proof_due(j):
        last = db.get("proof-" + j["uid"])
        return not last or not last["ok"] or time.time() - last["at"] > proof.EVERY

    def execute(j, run):
        snapshot, message = None, ""

        def on_progress(p):
            if j["kind"] in ("encrypted", "compact"):
                check_quota()
            total, done = p["bytes_total"], p["bytes_done"]
            # Between files there is nothing current, so keep showing the last one.
            current = [outside(f) for f in p["current"]] or progress.get(run, {}).get("current", [])
            # Only a finished run is 100%: restic still has its index to save after the last file.
            percent = None if p["counting"] or not total else min(99, int(100 * done / total))
            progress[run] = {**p, "current": current, "percent": percent}

        try:
            paths = [browser.real(p) for p in j["paths"]]
            missing = [outside(p) for p in paths if not os.path.lexists(p)]
            if missing:
                raise ResticError("Not found: " + ", ".join(missing))
            skip = places.seen_under(browser.root, os.path.join(data, "cache"))
            if server_data and (kept := copies.storage_of(server_data)):
                skip += places.seen_under(browser.root, kept)  # other machines' backups, which have a copy job of their own
            check_in()  # the quota may have changed a moment ago
            for _ in range(3):
                if j["kind"] != "cloud" and contact["error"] and route.needed():
                    stopping.wait(4)  # Tailscale may be starting, or the server may have moved
                    check_in()
            problems = []
            if j["databases"] and j["kind"] != "copies":
                more, problems = save_databases(j, run, paths, skip)
                paths = [*paths, *more]
            if j["kind"] in ("encrypted", "compact"):
                check_quota()
                for wait in (6, 0):  # it may only be starting
                    if (contact["reply"] or {}).get("store_running", True):
                        break
                    if not wait:
                        raise ResticError("The storage service on the backup server is not running. Its backup disk may be missing")
                    stopping.wait(wait)
                    check_in()
                if j["kind"] == "compact":
                    compact_ready()
                    summary, warnings = engine(j).save(j["name"], browser.root, paths, j["excludes"], on_progress, skip)
                else:
                    summary, warnings = engine(j).backup(paths, j["excludes"], on_progress, tag=j["name"], skip=skip, root=browser.root)
                    notice(j, summary)
                snapshot = summary["snapshot_id"]
            elif j["kind"] == "cloud":
                summary, warnings = engine(j).backup(paths, j["excludes"], on_progress, tag=j["name"], skip=skip, root=browser.root)
                notice(j, summary)
                snapshot = summary["snapshot_id"]
            elif j["kind"] == "copies":
                warnings = send_copies(run)
            else:
                engine(j)
                problem = unencrypt(j, run)
                snapshot, warnings = send_readable(j, paths, skip, lambda p: on_progress({**p, "current": [browser.root + f for f in p["current"]]}))
                warnings = [problem, *warnings] if problem else warnings
            warnings = [*problems, *warnings]
            status, message = ("warning" if warnings else "ok"), "\n".join(warnings[:50])
            if snapshot and proof_due(j):
                prove(j, snapshot, run)
            if j["kind"] == "cloud":
                tidy_cloud(run)
            if j["kind"] == "encrypted" and db.get("thin_auto"):
                delete_old(run)
        except Exception as e:
            status, message = "failed", getattr(e, "detail", None) or str(e) or type(e).__name__
        finally:
            busy.release()
            progress.pop(run, None)
        db.q("UPDATE runs SET finished=?, status=?, snapshot=?, message=? WHERE id=?",
             time.time(), status, snapshot, message, run)
        wake.set()

    def tidy_cloud(run=None):
        """Deletes old backups from the cloud, at most once a day. What goes wrong is a problem of its own."""
        last, keep = db.get("cloud-thin") or {}, Keep(**(db.get("cloud-keep") or {}))
        try:
            e = in_cloud()
            if keep.enabled and not watch.waiting("") and time.time() - last.get("at", 0) > cloud.AGAIN:
                marked = db.get("cloud-pins") or {}
                old = [i for i in old_snapshots(e.listing(outside), keep) if i not in marked]
                if old:
                    if run:
                        progress[run] = {"counting": False, "bytes_done": 0, "bytes_total": 0, "files_done": 0, "files_total": 0, "seconds_left": None,
                                         "percent": None, "current": [], "step": f"Deleting {len(old)} old backups from the cloud"}
                    e.delete(old)
                    last = {"at": time.time(), "count": len(old)}
            db.set("cloud-size", e.stored())
            db.set("cloud-thin", {**last, "error": None})
        except Exception as x:
            db.set("cloud-thin", {**last, "error": str(getattr(x, "detail", None) or x or type(x).__name__)[:500]})

    def old_backups():
        """(what the server says about deleting, ids to delete, how many there are)"""
        with on_server() as c:
            r = c.get("/api/agent/thin")
        if r.status_code != 200:
            raise ResticError("Update BackUpHub on the server first" if r.status_code == 404 else r.json().get("detail", "The server refused"))
        listing = restic().listing(outside)
        marked = set(r.json().get("pins", []))
        return r.json(), [i for i in old_snapshots(listing, Keep(**r.json()["keep"])) if i not in marked], len(listing)

    def delete_old(run=None):
        """Deletes the old encrypted backups that the server's settings no longer need. The key never leaves this machine."""
        try:
            if run and watch.waiting(""):
                return  # far more changed than usual, so nothing goes until someone has looked
            info, old, _ = old_backups()
            if not old or not info["keep"]["enabled"] or (info["next"] or 0) > time.time():
                return
            if run:
                progress[run] = {"counting": False, "bytes_done": 0, "bytes_total": 0, "files_done": 0, "files_total": 0, "seconds_left": None,
                                 "percent": None, "current": [], "step": f"Deleting {len(old)} old backups"}
            with on_server() as c:
                r = c.post("/api/agent/thin/start", timeout=300)
                if r.status_code != 200:
                    raise ResticError(r.json().get("detail", "The server refused"))
                try:
                    with thin.relay(on_server) as address:
                        Restic(address, db.get("key"), cache_dir=os.path.join(data, "cache")).delete(old)
                finally:
                    c.post("/api/agent/thin/finish")
            db.set("thin", {"at": time.time(), "count": len(old), "error": None})
        except Exception as e:
            db.set("thin", {"at": time.time(), "count": 0, "error": str(getattr(e, "detail", None) or e or type(e).__name__)[:500]})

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
        s, now = db.get("server"), status()
        quota = now["storage"] if (now["storage"] or {}).get("quota") else None
        return {"full_in": forecast.words(forecast.days_left(ask_usage(), quota["total"])) if quota else None, "native": native.ON, "rescue": rescue.ON, "can_pin": bool((contact["reply"] or {}).get("pins")), "cloud": bool(db.get("cloud")), "status": {j["id"]: j for j in now["jobs"]}, "unusual": [r["src"] for r in watch.waiting("")], "has_server": bool(server_data), "encrypted_only": bool((contact["reply"] or {}).get("encrypted_only")), "can_compact": bool((contact["reply"] or {}).get("compact")), "thin": {**(db.get("thin") or {}), "auto": bool(db.get("thin_auto")), "running": bool(thinning)}, "server": s and {"host": s["host"], "id": s["id"], "tail": s.get("tail"), "via": route.via if route.needed() else "direct"}, "problems": now["problems"], "storage": now["storage"], "used": (contact["reply"] or {}).get("used"),
                "clock": time.strftime("%H:%M %Z"),
                "jobs": [with_next(job_row(r["id"])) for r in db.q("SELECT id FROM jobs ORDER BY name")],
                "runs": [{**r, "progress": progress.get(r["id"])}
                         for r in db.q("SELECT * FROM runs ORDER BY id DESC LIMIT 50")],
                "recent": db.q("SELECT job, started, finished, status FROM runs WHERE started>? ORDER BY id DESC LIMIT 1500", time.time() - 14 * 86400)}

    @ui.get("/client/cloud")
    def show_cloud():
        place = db.get("cloud")
        return {"place": place and {k: place[k] for k in ("url", "bucket", "folder", "region", "key_id")}, "keep": Keep(**(db.get("cloud-keep") or {})),
                "size": db.get("cloud-size"), "last": db.get("cloud-thin"), "paired": bool(db.get("server"))}

    @ui.put("/client/cloud")
    def set_cloud(body: cloud.Place):
        old = db.get("cloud") or {}
        new = body.model_dump()
        given = (new.pop("recovery_key") or "").strip()
        same = all(old.get(k) == new[k] for k in ("url", "bucket", "folder"))
        if not new["secret"]:
            # A saved secret only goes to the address that it was entered for.
            if old.get("url") != new["url"] or old.get("key_id") != new["key_id"]:
                raise HTTPException(422, "Enter the secret key")
            new["secret"] = old["secret"]
        if old and not same and db.q("SELECT 1 FROM jobs WHERE kind='cloud'"):
            raise HTTPException(409, "Jobs are using this storage. Delete them, or change where they are stored, first")
        new["key"] = given or (same and old["key"]) or db.get("key") or secrets.token_urlsafe(32)
        if not busy.acquire(blocking=False):
            raise HTTPException(409, "A backup is running. Try again when it is done")
        try:
            if given:
                try:
                    cloud.Cloud(new).check_connection()  # never start new backups with a mistyped key
                except ResticError as e:
                    raise HTTPException(400, "That recovery key does not open the backups there" if e.code == 12 else "There are no backups in that folder" if e.code == 10 else str(e)) from None
            found = guarded(cloud.Cloud(new).prepare)
            db.set("cloud", new)
            if not db.get("key"):
                db.set("key", new["key"])
            if not same:
                db.q("DELETE FROM settings WHERE k IN ('cloud-pins','cloud-size','cloud-thin')")
        finally:
            busy.release()
        return {"found": found, "recovery_key": new["key"]}

    @ui.put("/client/cloud/keep")
    def keep_in_cloud(body: Keep):
        db.set("cloud-keep", body.model_dump())
        return {"ok": True}

    @ui.get("/client/cloud/recovery-key")
    def cloud_key():
        return {"recovery_key": (db.get("cloud") or {}).get("key")}

    @ui.delete("/client/cloud")
    def leave_cloud():
        """Forgets the storage. What is in it stays."""
        if db.q("SELECT 1 FROM jobs WHERE kind='cloud'"):
            raise HTTPException(409, "Jobs are using this storage. Delete them, or change where they are stored, first")
        db.q("DELETE FROM settings WHERE k IN ('cloud','cloud-pins','cloud-size','cloud-thin')")
        return {"ok": True}

    @ui.get("/client/databases")
    def show_databases():
        on, found, error = bool(db.get("docker")), [], ""
        if on:
            try:
                found = [{"name": d["name"], "kind": d["kind"]} for d in docker.databases()]
            except databases.DatabaseError as e:
                error = str(e)
        return {"docker": on, "available": docker.available(), "found": found, "error": error}

    @ui.put("/client/databases")
    def allow_docker(body: DockerAccess):
        if body.docker and not docker.available():
            raise HTTPException(409, "Docker was not found on this machine")
        db.set("docker", body.docker)
        return {"ok": True}

    @ui.post("/client/jobs/{jid}/fine")
    def fine(jid: int):
        watch.fine("", job_row(jid)["uid"])
        return {"ok": True}

    @ui.post("/client/jobs/{jid}/prove")
    def prove_now(jid: int):
        """Tests a restore from the newest backup of this job."""
        j = job_row(jid)
        if j["kind"] == "copies":
            raise HTTPException(400, "Test the jobs on the machines that the copies come from")
        newest = next((s["id"] for s in guarded(snapshots_for, str(jid))), None)
        if not newest:
            raise HTTPException(409, "There is no backup to test yet")
        if not busy.acquire(blocking=False):
            raise HTTPException(409, "A backup is running. Try again when it is done")
        try:
            return prove(j, newest)
        finally:
            busy.release()

    thinning = []

    @ui.get("/client/old")
    def show_old():
        info, old, total = guarded(old_backups)
        return {"old": len(old), "total": total, "next": info["next"], "enabled": info["keep"]["enabled"], "days": info["days"]}

    @ui.put("/client/old")
    def set_auto(body: Auto):
        db.set("thin_auto", body.auto)
        return {"ok": True}

    @ui.post("/client/old/delete")
    def delete_now():
        if not busy.acquire(blocking=False):
            raise HTTPException(409, "A backup is running. Try again when it is done")
        thinning.append(True)

        def work():
            try:
                delete_old()
            finally:
                thinning.clear()
                busy.release()
        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    def in_use():
        if busy.locked():
            return "A backup is running. Try again when it is done"
        return "A restore is running. Try again when it is done" if any(r["status"] == "running" for r in browser.restores) else None
    restart.blockers.append(in_use)

    remembered = {"at": 0, "usage": []}

    def ask_usage():
        """Asked for once an hour, because the page asks for the overview often."""
        if time.time() - remembered["at"] > 3600:
            remembered.update(at=time.time(), usage=ask_server("/api/agent/usage"))
        return remembered["usage"]

    @ui.get("/client/speed")
    def show_speed():
        return speed.Limit(**(db.get("speed") or {}))

    @ui.put("/client/speed")
    def set_speed(body: speed.Limit):
        if not body.always and body.start == body.end:
            raise HTTPException(422, "The two times must be different")
        db.set("speed", body.model_dump())
        return {"ok": True}

    @ui.get("/client/machine")
    def whole_machine():
        """What to choose for a backup that the whole machine can be restored from"""
        if native.ON:
            raise HTTPException(400, "Only Linux machines can be restored whole")
        try:
            with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as f:
                others = rescue.other_disks(browser.root, f.read())
        except OSError:
            others = []
        return {"paths": ["/"], "excludes": [*rescue.LEAVE_OUT, *others], "disks": others}

    looking = {"status": "none"}

    @ui.get("/client/suggest")
    def suggestions():
        return looking

    @ui.post("/client/suggest")
    def suggest_excludes(body: Look):
        """Looks for caches and such in these folders, in the background."""
        if looking["status"] == "running":
            raise HTTPException(409, "Still looking through the folders of the last time. Try again in a minute")
        paths = [browser.real(p) for p in body.paths]
        looking.clear()
        looking.update(status="running", files=0)

        def work():
            try:
                found, whole = suggest.look(browser.root, paths, body.excludes, places.seen_under(browser.root, data), stopping.is_set, lambda n: looking.update(files=n))
                looking.update(status="ok", found=found, whole=whole)
            except Exception as e:
                looking.update(status="failed", message=str(e) or type(e).__name__)
        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    @ui.get("/client/usage")
    def usage_history():
        """This machine's own use of the server over time."""
        return ask_server("/api/agent/usage")

    @ui.get("/client/parts")
    def usage_parts():
        """What that space goes to, job by job."""
        return ask_server("/api/agent/parts")

    def ask_server(path):
        """A list from the server. Empty if the server is away or too old to have it."""
        if not db.get("server"):
            return []
        try:
            with on_server() as c:
                r = c.get(path, timeout=10)
            return r.json() if r.status_code == 200 else []
        except (OSError, ValueError, httpx.HTTPError):
            return []

    @ui.get("/client/progress")
    def live():
        """What is being backed up right now. Small, because the page asks every second."""
        rows = db.q("SELECT r.id, r.started, j.name FROM runs r JOIN jobs j ON j.id=r.job WHERE r.status='running' ORDER BY r.id DESC LIMIT 1")
        return {"running": {**rows[0], "elapsed": max(0, time.time() - rows[0]["started"]), "progress": progress.get(rows[0]["id"])} if rows else None}

    def find_new(t):
        if not route.needed():
            return route.certificate(t, "direct")
        try:
            return route.find(t)[1]
        except OSError:
            # Right after joining, Tailscale may not have heard of the server yet.
            time.sleep(3)
            return route.find(t)[1]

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
            tail = str(ipaddress.IPv4Address(c["t"])) if c.get("t") else None
            route.trial = {"host": host, "port": port, "store_port": None, "tail": tail, "fingerprint": fp}
            route.forget()
            web_cert = ssl.DER_cert_to_PEM_cert(find_new(route.trial))
            with httpx.Client(verify=pinned_context(web_cert), timeout=20, proxy=route.url()) as http:
                res = http.post(f"https://{host}:{port}/api/agent/pair", json={"secret": secret})
        except (OSError, httpx.HTTPError) as e:
            hint = ". If it is on another network, connect this machine to Tailscale first" if c.get("t") and not tailnet.joined else ""
            raise HTTPException(502, f"Could not reach the server: {e}{hint}") from None
        finally:
            route.trial = None
        if res.status_code != 200:
            raise HTTPException(400, res.json().get("detail", "The server refused"))
        r = res.json()
        with open(cert, "w") as f:
            f.write(r.pop("store_cert"))
        db.set("key", key or db.get("key") or secrets.token_urlsafe(32))
        db.set("server", {**r, "host": host, "port": port, "web_cert": web_cert, "tail": tail})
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
        if native.WINDOWS and not path.strip("/"):
            return [{"name": d + ":", "path": "/" + d, "dir": True} for d in native.drives()]
        try:
            with os.scandir(browser.real(path)) as it:
                return sorted(({"name": e.name, "path": outside(e.path), "dir": e.is_dir(follow_symlinks=False)}
                               for e in it), key=lambda n: (not n["dir"], n["name"].lower()))
        except OSError as e:
            raise HTTPException(400, e.strerror) from None

    def check(body, old=None):
        if old and (old["kind"] == "copies") != (body.kind == "copies"):
            raise HTTPException(400, "This job cannot be changed to that kind. Add a new one")
        if body.kind == "cloud" and not db.get("cloud"):
            raise HTTPException(409, "Set up cloud storage under Settings first")
        if body.kind not in SECRET and (contact["reply"] or {}).get("encrypted_only"):
            raise HTTPException(400, "The server only accepts encrypted backups from this machine")
        if body.kind == "copies":
            if not server_data:
                raise HTTPException(400, "This machine is not a backup server")
            body.paths, body.excludes = [], []
            return
        if native.ON and body.kind == "readable":
            raise HTTPException(400, "Windows and Mac can use Compact, Encrypted or cloud storage")
        if not body.paths:
            raise HTTPException(422, "Add at least one file or folder")
        paths = [outside(browser.real(p)) for p in body.paths]
        if body.kind == "readable":
            guarded(tunnel.rules, paths, body.excludes, [])

    @ui.post("/client/jobs")
    def add_job(body: Job):
        check(body)
        return db.q("INSERT INTO jobs(name,kind,paths,excludes,schedule,schedule_set,uid,databases) VALUES(?,?,?,?,?,?,?,?) RETURNING id",
                    body.name, body.kind, json.dumps(body.paths), json.dumps(body.excludes),
                    body.schedule.model_dump_json(), time.time(), secrets.token_hex(4), int(body.databases))[0]

    @ui.put("/client/jobs/{jid}")
    def edit_job(jid: int, body: Job):
        old = job_row(jid)
        check(body, old)
        waiting = old["convert"] if body.kind == "readable" else None
        if body.kind == "readable" and old["kind"] == "encrypted" and body.unencrypt:
            made = [r["snapshot"] for r in db.q("SELECT snapshot FROM runs WHERE job=? AND snapshot IS NOT NULL", jid)]
            waiting = json.dumps([m for m in made if re.fullmatch("[0-9a-f]{64}", m)]) if made else None
        since = old["schedule_set"] if body.schedule.model_dump() == old["schedule"] else time.time()
        db.q("UPDATE jobs SET name=?, kind=?, paths=?, excludes=?, schedule=?, schedule_set=?, convert=?, databases=? WHERE id=?", body.name, body.kind,
             json.dumps(body.paths), json.dumps(body.excludes), body.schedule.model_dump_json(), since, waiting, int(body.databases), jid)
        return {"ok": True}

    @ui.delete("/client/jobs/{jid}")
    def delete_job(jid: int):
        """Forgets the job. Its backups stay on the server."""
        uid = job_row(jid)["uid"]
        # Holding this means no backup can be running, or start while the job goes away.
        if not busy.acquire(blocking=False):
            raise HTTPException(409, "Wait for the running backup to finish first")
        try:
            db.q("DELETE FROM jobs WHERE id=?", jid)
            db.q("DELETE FROM runs WHERE job=?", jid)
            shutil.rmtree(os.path.join(exports, uid), ignore_errors=True)
            db.q("DELETE FROM changed WHERE src=?", uid)
            db.q("DELETE FROM settings WHERE k IN (?,?)", "proof-" + uid, "files-" + uid)
        finally:
            busy.release()
        return {"ok": True}

    @ui.post("/client/jobs/{jid}/run")
    def run_job(jid: int):
        run = launch(job_row(jid))
        if run is None:
            raise HTTPException(409, "A backup is already running")
        return {"run": run}

    @ui.get("/client/readable")
    def readable_backups():
        """Every readable backup the server holds for this machine, including those of deleted jobs."""
        return [{**b, "compact": False} for b in guarded(RemoteReadable(on_server)._json, "")] + [{**b, "id": PREFIX + b["id"], "compact": True} for b in ask_server("/api/agent/compact")]

    def engine_for(src):
        if src == "remote":
            return restic()
        if src == "cloud":
            return in_cloud()
        if re.fullmatch(rf"readable\.{PREFIX}[0-9a-f]{{8}}", src):
            return compact(src.partition(PREFIX)[2])
        if re.fullmatch(r"readable\.[0-9a-f]{8}", src):
            return RemoteReadable(on_server, src.partition(".")[2])
        if not src.isdecimal():
            raise HTTPException(404, "No such job")
        return engine(job_row(int(src)))

    def snapshots_for(src):
        if src in ("remote", "cloud"):
            return engine_for(src).listing(browser.outside)
        if not src.isdecimal():
            return engine_for(src).listing()
        j = job_row(int(src))
        if j["kind"] == "compact":
            how = {r["snapshot"]: r["status"] for r in db.q("SELECT snapshot, status FROM runs WHERE job=? AND snapshot IS NOT NULL", j["id"])}
            return [{**n, "name": j["name"], "paths": j["paths"], "status": how.get(n["id"], "ok")} for n in engine(j).listing()] if how or any(
                b["id"] == PREFIX + j["uid"] for b in readable_backups()) else []
        if j["kind"] == "readable":
            return [{**n, "name": j["name"]} for n in engine(j).listing()] if any(
                b["id"] == j["uid"] for b in readable_backups()) else []
        kept = {s["id"] for s in engine(j).snapshots()}  # some may have been deleted on the server
        return [{"id": r["snapshot"], "time": r["started"], "name": j["name"], "paths": j["paths"], "status": r["status"]}
                for r in db.q("SELECT * FROM runs WHERE job=? AND snapshot IS NOT NULL ORDER BY id DESC", j["id"]) if r["snapshot"] in kept]

    def pin_source(src):
        """How the server names these backups"""
        if src == "remote":
            return ""
        if src.startswith("readable."):
            return src.partition(".")[2]
        j = job_row(int(src)) if src.isdecimal() else {"kind": "", "uid": ""}
        return {"encrypted": "", "compact": PREFIX + j["uid"], "readable": j["uid"]}.get(j["kind"], "-")

    def of_cloud(src):
        return src == "cloud" or src.isdecimal() and job_row(int(src))["kind"] == "cloud"

    def with_pins(src):
        if of_cloud(src):
            marked = db.get("cloud-pins") or {}
            return [{**s, "pinned": marked.get(s["id"])} for s in snapshots_for(src)]
        marked = (ask_server("/api/agent/pins") or {}).get(pin_source(src), {})
        return [{**s, "pinned": marked.get(s["id"])} for s in snapshots_for(src)]

    @ui.put("/client/sources/{src}/pin")
    def pin(src: str, body: Pin):
        if of_cloud(src):
            marked = db.get("cloud-pins") or {}
            marked.pop(body.snapshot, None)
            if body.keep:
                if not any(s["id"] == body.snapshot for s in guarded(snapshots_for, src)):
                    raise HTTPException(404, "No such backup")
                marked[body.snapshot] = body.note
            db.set("cloud-pins", marked)
            return {"ok": True}
        with on_server() as c:
            r = c.put("/api/agent/pins", json={"src": pin_source(src), **body.model_dump()})
        if r.status_code != 200:
            detail = r.json().get("detail") if r.status_code != 405 else None
            raise HTTPException(r.status_code if r.status_code in (403, 404, 409) else 400, detail if isinstance(detail, str) else "Update BackUpHub on the server first")
        return {"ok": True}

    browser.attach(ui, "/client/sources/{src}", engine_for, with_pins)

    def restorable():
        """Every backup that can be opened from here, sorted by job"""
        out = []
        for src, kind in (("remote", "Encrypted"), ("cloud", "Cloud storage")):
            if db.get("server" if src == "remote" else "cloud"):
                jobs = {}
                for s in guarded(snapshots_for, src):
                    jobs.setdefault(s["name"], []).append({"id": s["id"], "time": s["time"]})
                out += [{"src": src, "name": name, "kind": kind, "snapshots": l} for name, l in jobs.items()]
        if db.get("server"):
            for b in readable_backups():
                src = "readable." + b["id"]
                out.append({"src": src, "name": b["name"], "kind": "Compact" if b["compact"] else "Normal folders", "snapshots": [{"id": s["id"], "time": s["time"]} for s in guarded(snapshots_for, src)]})
        return out
    extra = [rescue.Rescue(browser, engine_for, restorable).router(require)] if rescue.ON else []

    asked = set()  # jobs to run once as soon as there is time, from the tray icon

    def run_all():
        asked.update(r["id"] for r in db.q("SELECT id FROM jobs"))
        return bool(asked)

    def scheduler():
        while not stopping.wait(5):
            try:
                for r in db.q("SELECT id FROM jobs"):
                    j = job_row(r["id"])
                    due, _ = around(Schedule(**j["schedule"]), datetime.datetime.now())
                    last = db.q("SELECT max(started) AS t FROM runs WHERE job=?", j["id"])[0]["t"] or 0
                    # A run missed while this machine was off, or busy, starts as soon as it can.
                    if (j["id"] in asked or due and due.timestamp() > max(last, j["schedule_set"])) and launch(j) is not None:
                        asked.discard(j["id"])
            except Exception as e:
                print(f"Scheduler problem: {e!r}", flush=True)

    threading.Thread(target=scheduler, daemon=True).start()
    threading.Thread(target=heartbeat, daemon=True).start()

    def summary():
        """Lines for the weekly message"""
        s, week = status(), db.q("SELECT status, count(*) AS n FROM runs WHERE started>? GROUP BY status", time.time() - 7 * 86400)
        runs, out = {r["status"]: r["n"] for r in week}, []
        out.append("Everything is fine." if not s["problems"] else "Needs a look:\n" + "\n".join("- " + p for p in s["problems"]))
        out.append(f"\nBackups this week: {runs.get('ok', 0)} ok, {runs.get('warning', 0)} with skipped files, {runs.get('failed', 0)} failed.")
        out += [monitor.job_line(j) for j in s["jobs"]]
        if s["storage"]:
            out.append(f"\nBackup storage: {s['storage']['used_percent']}% used, {monitor.gib(s['storage']['free'])} free.")
        return out

    messages = alerts.Alerts(db, lambda: "this machine's backups", lambda: status()["problems"], summary)
    messages.start()

    def stop():
        stopping.set()
        messages.closing.set()
        wake.set()
        tailnet.close()

    def moved():
        route.forget()
        wake.set()

    if native.ON:
        extra.append(tray.router(status, run_all))
    return [ui, *extra, messages.router(require), tailnet.router(require, moved), *monitor.routers(db, require, "client", port, web_cert_path, status)], stop
