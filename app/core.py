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

from . import __version__, twostep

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
    code: str = Field(default="", max_length=40)


class Password(BaseModel):
    password: str = Field(max_length=256)


class Code(BaseModel):
    code: str = Field(max_length=40)


NEED_CODE = "Enter the code from your authenticator app"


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

    def guard(check, done=lambda: True):
        with lock:
            if time.time() < state["until"]:
                raise HTTPException(429, "Too many attempts. Try again shortly.")
            if check():
                # A right password without the code says nothing about who it is, so earlier wrong tries still count.
                if done():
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

    def right_password(text):
        try:
            return ph.verify(db.get("password") or "", text)
        except VerifyMismatchError:
            return False
        except Exception:
            return False

    def right_code(text):
        """A code from the app, or one of the spare ones. Each works once."""
        t = db.get("twostep")
        if step := twostep.matching(t["secret"], text, t["used"]):
            db.set("twostep", {**t, "used": step})
            return True
        mine = digest(text.strip().lower())
        if mine in t["spare"]:
            db.set("twostep", {**t, "spare": [s for s in t["spare"] if s != mine]})
            return True
        return False

    @r.post("/login")
    def login(body: Login, response: Response):
        asking = []

        def check():
            if not right_password(body.password):
                return False
            if db.get("twostep") and not body.code.strip():
                asking.append(True)
                return True
            return not db.get("twostep") or right_code(body.code)
        guard(check, lambda: not asking)
        if asking:
            raise HTTPException(428, NEED_CODE)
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

    @r.get("/two-step", dependencies=[Depends(require)])
    def show_two_step():
        t = db.get("twostep")
        return {"on": bool(t), "spare": len(t["spare"]) if t else 0}

    @r.post("/two-step/start", dependencies=[Depends(require)])
    def start_two_step(body: Password):
        """Makes a new secret, which only counts once a code made from it has been entered."""
        guard(lambda: right_password(body.password))
        if db.get("twostep"):
            raise HTTPException(409, "Two-step sign-in is on already")
        state["secret"] = twostep.new_secret()
        return {"secret": state["secret"], "picture": twostep.picture(twostep.address(state["secret"], f"{os.environ.get('HUB_NAME') or 'this machine'} ({role})"))}

    @r.post("/two-step/finish", dependencies=[Depends(require)])
    def finish_two_step(body: Code, request: Request):
        if not state.get("secret"):
            raise HTTPException(409, "Start again")
        step = twostep.matching(state["secret"], body.code)
        if not step:
            raise HTTPException(400, "That code is not right. Check that the clocks of this machine and your phone are right")
        spare = twostep.spare_codes()
        db.set("twostep", {"secret": state.pop("secret"), "used": step, "spare": [digest(s) for s in spare]})
        # Whoever signed in with only the password has to do it again.
        db.q("DELETE FROM sessions WHERE id!=?", digest(session(request)))
        return {"spare": spare}

    @r.post("/two-step/off", dependencies=[Depends(require)])
    def stop_two_step(body: Login):
        if not db.get("twostep"):
            return {"ok": True}
        guard(lambda: right_password(body.password) and right_code(body.code))
        db.q("DELETE FROM settings WHERE k='twostep'")
        return {"ok": True}

    return r, require
