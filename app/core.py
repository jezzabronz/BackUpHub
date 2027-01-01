"""Shared by both roles: settings database, login and sessions."""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import __version__

SESSION_SECONDS = 12 * 3600
# When a server and a client share a machine. Browsers share cookies between ports, so each needs its own name.
OTHER_PORT = int(os.environ.get("HUB_OTHER_PORT") or 0)
GUIDED = os.environ.get("HUB_GUIDED") == "1"  # what this machine does was chosen in the browser
COOKIE = f"sid_{os.environ.get('HUB_ROLE')}" if OTHER_PORT else "sid"


class Restart:
    """Ends this process so that it starts again in its new form. The process that started it sees the exit code."""
    code = 75

    def __init__(self):
        self.server, self.wanted, self.blockers = None, False, []

    def check(self):
        for blocker in self.blockers:
            if reason := blocker():
                raise HTTPException(409, reason)

    def __call__(self):
        def stop():
            self.server.should_exit = True
        self.wanted = True
        threading.Timer(0.3, stop).start()  # lets the answer get back to the browser


restart = Restart()


def guarded_name(text):
    """A machine name that is safe to use in a network name."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:30] or "machine"


def digest(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


class DB:
    def __init__(self, path, schema=""):
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
        self.lock = threading.RLock()
        self.c = sqlite3.connect(path, check_same_thread=False)
        self.c.row_factory = sqlite3.Row
        with self.lock, self.c:
            self.c.executescript(
                "CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);"
                "CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, expires REAL);" + schema)

    def q(self, sql, *args):
        with self.lock, self.c:
            return [dict(r) for r in self.c.execute(sql, args).fetchall()]

    def get(self, key, default=None):
        rows = self.q("SELECT v FROM settings WHERE k=?", key)
        return json.loads(rows[0]["v"]) if rows else default

    def set(self, key, value):
        self.q("INSERT OR REPLACE INTO settings VALUES(?,?)", key, json.dumps(value))


class Setup(BaseModel):
    code: str
    password: str = Field(min_length=12, max_length=256)


class Login(BaseModel):
    password: str = Field(max_length=256)


def auth_router(db, data, role):
    """Returns (router, dependency). The first password needs a code from the container log."""
    r, ph, lock = APIRouter(prefix="/api"), PasswordHasher(), threading.Lock()
    state = {"failures": 0, "until": 0.0}
    code_file = os.path.join(data, "setup-code")
    if not db.get("password"):
        code = secrets.token_hex(8)
        with os.fdopen(os.open(code_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            f.write(code)
        print(f"First-time setup code{f' for the {role} page' if OTHER_PORT else ''}: {code}", flush=True)

    def guard(check):
        with lock:
            if time.time() < state["until"]:
                raise HTTPException(429, "Too many attempts. Try again shortly.")
            if check():
                state["failures"] = 0
                return
            state["failures"] += 1
            if state["failures"] >= 5:
                state["until"] = time.time() + min(2 ** (state["failures"] - 4), 300)
            raise HTTPException(401, "Incorrect")

    def start_session(response):
        sid = secrets.token_urlsafe(32)
        db.q("DELETE FROM sessions WHERE expires<?", time.time())
        db.q("INSERT INTO sessions VALUES(?,?)", digest(sid), time.time() + SESSION_SECONDS)
        response.set_cookie(COOKIE, sid, max_age=SESSION_SECONDS, httponly=True, secure=True, samesite="strict")

    def session(request):
        # The plain name is from before this machine had a second page.
        return next((sid for sid in (request.cookies.get(COOKIE), request.cookies.get("sid")) if sid and
                     db.q("SELECT 1 FROM sessions WHERE id=? AND expires>?", digest(sid), time.time())), "")

    def signed_in(request: Request):
        sid = session(request)
        return bool(db.q("SELECT 1 FROM sessions WHERE id=? AND expires>?", digest(sid), time.time()))

    def require(request: Request):
        if not signed_in(request):
            raise HTTPException(401, "Please sign in")
        request.state.session = digest(session(request))

    require.signed_out = []  # called with the session that has just ended

    @r.get("/state")
    def get_state(request: Request):
        known = signed_in(request)
        # Strangers are not told the version, because it would show them which flaws to try.
        return {"role": role, "setup_needed": not db.get("password"), "signed_in": known, "version": __version__ if known else None, "other_port": OTHER_PORT or None, "guided": GUIDED}

    @r.post("/setup")
    def setup(body: Setup, response: Response):
        def check():
            if db.get("password"):
                raise HTTPException(409, "Already set up")
            with open(code_file) as f:
                if not secrets.compare_digest(f.read().encode(), body.code.strip().encode()):
                    return False
            db.set("password", ph.hash(body.password))
            os.remove(code_file)
            return True
        guard(check)
        start_session(response)
        return {"ok": True}

    @r.post("/login")
    def login(body: Login, response: Response):
        def check():
            try:
                return ph.verify(db.get("password") or "", body.password)
            except VerifyMismatchError:
                return False
            except Exception:
                return False
        guard(check)
        start_session(response)
        return {"ok": True}

    @r.post("/logout", dependencies=[Depends(require)])
    def logout(request: Request, response: Response):
        ended = digest(session(request))
        db.q("DELETE FROM sessions WHERE id=?", ended)
        for tell in require.signed_out:
            tell(ended)
        response.delete_cookie(COOKIE)
        response.delete_cookie("sid")
        return {"ok": True}

    return r, require
