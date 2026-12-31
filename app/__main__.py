import os
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import certs, client, server
from .core import DB, auth_router


def main():
    role = os.environ.get("HUB_ROLE", "")
    if role not in ("client", "server"):
        raise SystemExit("HUB_ROLE must be 'client' or 'server'")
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
