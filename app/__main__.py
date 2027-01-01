import os
import signal
import subprocess
import sys
import time
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import certs, client, server
from .core import DB, auth_router


def both():
    """A server and a client side by side, each with its own page, login and settings. The one that was here first keeps
    its settings folder and its port, and the other gets a folder inside that one and the second port."""
    data = os.environ.get("HUB_DATA", "/data")
    ports = os.environ.get("HUB_PORT", "8443"), os.environ.get("HUB_SECOND_PORT", "8444")
    client_first = os.path.exists(os.path.join(data, "client.db")) and not os.path.exists(os.path.join(data, "server.db"))
    first, second = ("client", "server") if client_first else ("server", "client")
    folders = {first: data, second: os.path.join(data, second)}
    port = {first: ports[0], second: ports[1]}
    os.makedirs(folders[second], mode=0o700, exist_ok=True)
    procs = [subprocess.Popen([sys.executable, "-m", "app"], env={
        **os.environ, "HUB_ROLE": role, "HUB_DATA": folders[role], "HUB_PORT": port[role], "HUB_OTHER_PORT": port[other],
        "HUB_SERVER_DATA": folders["server"], "HUB_SOCKS_PORT": "1055" if role == first else "1056"})
        for role, other in ((first, second), (second, first))]

    def stop(*_):
        for p in procs:
            p.terminate()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    # If one ends, so does the other, and Docker starts both again.
    while all(p.poll() is None for p in procs):
        time.sleep(0.5)
    stop()
    raise SystemExit(max(abs(p.wait()) for p in procs))


def main():
    role = os.environ.get("HUB_ROLE", "")
    if role == "both":
        return both()
    if role not in ("client", "server"):
        raise SystemExit("HUB_ROLE must be 'client', 'server' or 'both'")
    data, port = os.environ.get("HUB_DATA", "/data"), int(os.environ.get("HUB_PORT", "8443"))
    os.makedirs(data, mode=0o700, exist_ok=True)
    crt, key = os.path.join(data, "web.crt"), os.path.join(data, "web.key")
    if not (os.path.exists(crt) and os.path.exists(key)):
        certs.create(crt, key, "backuphub")
    auth, require = auth_router(DB(os.path.join(data, "auth.db")), data, role)
    routers, stop = server.build(data, require, port, crt) if role == "server" else client.build(data, require, port, crt)

    @asynccontextmanager
    async def lifespan(_):
        yield
        stop()

    app = FastAPI(title="BackUpHub", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    for r in (auth, *routers):
        app.include_router(r)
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

    uvicorn.run(app, host="0.0.0.0", port=port, ssl_certfile=crt, ssl_keyfile=key, log_level="warning", ws_ping_timeout=60,
                timeout_graceful_shutdown=5)  # otherwise an idle browser tab can hold up stopping


main()
