import os
import signal
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from typing import Literal

import uvicorn
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import certs, client, server
from .core import DB, GUIDED, OTHER_PORT, auth_router, restart

ROLES = ("client", "server", "both")


class Role(BaseModel):
    role: Literal["client", "server", "both"]


def saved_role(data):
    """What this machine does: as chosen in the browser, or else by what is already here. "new" if nothing is."""
    try:
        with open(os.path.join(data, "role")) as f:
            role = f.read().strip()
        if role in ROLES:
            return role
    except OSError:
        pass
    c, s = (any(os.path.exists(os.path.join(data, where, f"{r}.db")) for where in ("", r)) for r in ("client", "server"))
    return "both" if c and s else "client" if c else "server" if s else "new"


def order(data):
    """(first, second). The one that was here first keeps its settings folder and its port, and the other gets a folder
    inside that one and the second port."""
    client_first = os.path.exists(os.path.join(data, "client.db")) and not os.path.exists(os.path.join(data, "server.db"))
    return ("client", "server") if client_first else ("server", "client")


def children(role, data, guided):
    """The settings of each process to run: one for most machines, and a server and a client side by side for both."""
    ports = os.environ.get("HUB_PORT", "8443"), os.environ.get("HUB_SECOND_PORT", "8444")
    common = {**os.environ, "HUB_CHILD": "1", "HUB_GUIDED": "1" if guided else ""}
    if role != "both":
        return [{**common, "HUB_ROLE": role, "HUB_DATA": data, "HUB_PORT": ports[0]}]
    first, second = order(data)
    folders, port = {first: data, second: os.path.join(data, second)}, {first: ports[0], second: ports[1]}
    return [{**common, "HUB_ROLE": r, "HUB_DATA": folders[r], "HUB_PORT": port[r], "HUB_OTHER_PORT": port[other],
             "HUB_SERVER_DATA": folders["server"], "HUB_SOCKS_PORT": "1055" if r == first else "1056"}
            for r, other in ((first, second), (second, first))]


def launch(fixed, data):
    stopping, procs = [], []

    def stop(*_):
        stopping.append(True)
        for p in procs:
            p.terminate()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while True:
        procs[:] = [subprocess.Popen([sys.executable, "-m", "app"], env=env) for env in children(fixed or saved_role(data), data, not fixed)]
        # If one ends, so does the other. They start again together, here if that was asked for, or else by Docker.
        while all(p.poll() is None for p in procs) and not stopping:
            time.sleep(0.2)
        again = not stopping and any(p.poll() == restart.code for p in procs)
        for p in procs:
            p.terminate()
        codes = [abs(p.wait()) for p in procs]
        if stopping or not again:
            raise SystemExit(0 if stopping else max(codes))


def main():
    role, data = os.environ.get("HUB_ROLE", ""), os.environ.get("HUB_DATA", "/data")
    if role and role not in (*ROLES, "new"):
        raise SystemExit("HUB_ROLE must be 'client', 'server' or 'both', or left out to choose in the browser")
    os.makedirs(data, mode=0o700, exist_ok=True)
    if not os.environ.get("HUB_CHILD") and role in ("", "both"):
        return launch(role, data)
    serve(role, data, int(os.environ.get("HUB_PORT", "8443")))


def serve(role, data, port):
    crt, key = os.path.join(data, "web.crt"), os.path.join(data, "web.key")
    if not (os.path.exists(crt) and os.path.exists(key)):
        certs.create(crt, key, "backuphub")
    accounts = DB(os.path.join(data, "auth.db"))
    auth, require = auth_router(accounts, data, role)
    routers, stop = ([], lambda: None) if role == "new" else (server if role == "server" else client).build(data, require, port, crt)

    @asynccontextmanager
    async def lifespan(_):
        yield
        stop()

    app = FastAPI(title="BackUpHub", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    for r in (auth, *routers):
        app.include_router(r)

    @app.post("/api/role", dependencies=[Depends(require)])
    def set_role(body: Role):
        """The first choice, or adding the other role later. Taking one away would strand its backups or jobs."""
        if not GUIDED:
            raise HTTPException(409, "HUB_ROLE in docker-compose.yml decides this. Remove that line first")
        if OTHER_PORT or (role != "new" and body.role != "both"):
            raise HTTPException(409, "This machine already does that")
        restart.check()
        if body.role == "both":
            second = order(data)[1] if role == "new" else "server" if role == "client" else "client"
            where = os.path.join(data, second)
            os.makedirs(where, mode=0o700, exist_ok=True)
            # The same password, and no need to sign in again.
            other = DB(os.path.join(where, "auth.db"))
            if not other.get("password"):
                other.set("password", accounts.get("password"))
                if accounts.get("twostep"):
                    other.set("twostep", accounts.get("twostep"))
                for s in accounts.q("SELECT id, expires FROM sessions"):
                    other.q("INSERT OR IGNORE INTO sessions VALUES(?,?)", s["id"], s["expires"])
        with open(os.path.join(data, "role.new"), "w") as f:
            f.write(body.role)
        os.replace(os.path.join(data, "role.new"), os.path.join(data, "role"))
        restart()
        return {"ok": True}

    static = os.path.join(os.path.dirname(__file__), "static")
    app.mount("/static", StaticFiles(directory=static))

    @app.get("/favicon.ico")
    def favicon():
        return FileResponse(os.path.join(static, "favicon.ico"))

    @app.get("/")
    def index():
        return FileResponse(os.path.join(static, "index.html"))

    @app.middleware("http")
    async def headers(request, call_next):
        r = await call_next(request)
        r.headers.setdefault("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "no-referrer"
        r.headers["Cache-Control"] = "no-store"
        return r

    restart.server = uvicorn.Server(uvicorn.Config(app, host=os.environ.get("HUB_BIND", "0.0.0.0"), port=port, ssl_certfile=crt, ssl_keyfile=key, log_level="warning", ws_ping_timeout=60,
                                                   timeout_graceful_shutdown=5))  # otherwise an idle browser tab can hold up stopping
    restart.server.run()
    if restart.wanted:
        raise SystemExit(restart.code)


main()
