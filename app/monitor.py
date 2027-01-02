"""Read-only status for Home Assistant and other monitoring."""
import base64
import hashlib
import json
import os
import re
import secrets
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import __version__
from .core import digest

# How long the other machine may be silent before it counts as disconnected.
CONTACT_GRACE = float(os.environ.get("HUB_CONTACT_GRACE", "600"))


class MonitorSettings(BaseModel):
    storage_warn: int = Field(ge=10, le=99)


def fingerprint(cert_path):
    with open(cert_path) as f:
        der = base64.b64decode(re.sub(r"-----[^-]+-----|\s", "", f.read()))
    return hashlib.sha256(der).hexdigest()


def disk(path, warn):
    try:
        fs = os.statvfs(path)
    except OSError:
        return {"total": 0, "free": 0, "used_percent": 0, "low": False}  # the missing disk is reported by itself
    total, free = fs.f_blocks * fs.f_frsize, fs.f_bavail * fs.f_frsize
    used = round(100 * (1 - free / total), 1) if total else 0
    return {"total": total, "free": free, "used_percent": used, "low": used >= warn}


def job_problems(jobs, machine=""):
    where = f" on {machine}" if machine else ""
    out = []
    for j in jobs:
        if j["failing"]:
            out.append(f"Backup {j['name']}{where} failed: {j['message'][:150] or 'no reason given'}")
        elif j["overdue"]:
            last = time.strftime("%d %b %Y %H:%M", time.localtime(j["last_success"])) if j["last_success"] else "never"
            out.append(f"Backup {j['name']}{where} is overdue. Last good backup: {last}")
        proof = j.get("proof")
        if proof and not proof["ok"]:
            out.append(f"The test restore of {j['name']}{where} failed: {proof['message'][:200]}")
    return out


def job_line(j):
    """One job in the weekly summary"""
    last = time.strftime("%a %d %b %H:%M", time.localtime(j["last_success"])) if j["last_success"] else "never"
    proof = j.get("proof")
    return f"- {j['name']}: {'FAILED' if j['failing'] else 'overdue' if j['overdue'] else 'ok'}, last good backup {last}" + (
        "" if not proof else ", restore tested" if proof["ok"] else ", test restore FAILED")


def damaged(n, where="the backup disk"):
    return [f"{n} damaged file{'' if n == 1 else 's'} found on {where}. The disk may be failing"] if n else []


def low_disk(name, d):
    return [f"{name} is {d['used_percent']}% full"] if d["low"] else []


def gib(n):
    return f"{n / (1 << 30):.1f} GiB"


def quota_problems(d, name="Your backup quota"):
    if not d or not d["low"]:
        return []
    amount = f"{gib(d['used'])} of {gib(d['total'])}"
    return [f"{name} is full ({amount}). New backups have stopped"] if d["full"] else [f"{name} is {d['used_percent']}% full ({amount})"]


def routers(db, require, role, port, web_cert, status):
    """status() returns the role's own details, including a list called problems."""
    ui, public = APIRouter(prefix="/api", dependencies=[Depends(require)]), APIRouter(prefix="/api")
    if not db.get("instance"):
        db.set("instance", uuid.uuid4().hex)
    if db.get("storage_warn") is None:
        db.set("storage_warn", 85)

    @ui.get("/monitor/settings")
    def settings():
        return {"storage_warn": db.get("storage_warn"), "connected": bool(db.get("monitor_token")),
                "last_read": db.get("monitor_read")}

    @ui.put("/monitor/settings")
    def save(body: MonitorSettings):
        db.set("storage_warn", body.storage_warn)
        return {"ok": True}

    @ui.post("/monitor/code")
    def code():
        """Makes a new read-only code. Any earlier code stops working."""
        token = secrets.token_urlsafe(32)
        db.set("monitor_token", digest(token))
        raw = json.dumps({"p": port, "f": fingerprint(web_cert), "t": token})
        return {"code": base64.urlsafe_b64encode(raw.encode()).decode()}

    @public.get("/monitor")
    def monitor(request: Request):
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        if not secrets.compare_digest(digest(token), db.get("monitor_token") or ""):
            raise HTTPException(401, "Unknown monitoring code")
        db.set("monitor_read", time.time())
        body = status()
        return {"id": db.get("instance"), "role": role, "version": __version__, "healthy": not body["problems"], **body}

    return [ui, public]
