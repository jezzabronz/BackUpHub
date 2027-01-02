"""What the tray icon on Windows and Mac shows. Anyone who uses the computer can ask, without signing in, so this names no
jobs, files or machines. All it can do is start the backups that are set up already."""
from fastapi import APIRouter, Header, HTTPException


def router(status, run_all):
    r = APIRouter(prefix="/api/tray")

    def ours(x_backuphub: str = Header("")):
        """A web page cannot send this to another address, so no site can look or start backups through the browser."""
        if x_backuphub != "tray":
            raise HTTPException(403, "Only for the BackUpHub app")

    @r.get("")
    def show(x_backuphub: str = Header("")):
        ours(x_backuphub)
        s = status()
        good = [j["last_success"] for j in s["jobs"] if j["last_success"]]
        return {"running": any(j["status"] == "running" for j in s["jobs"]), "jobs": len(s["jobs"]), "problems": len(s["problems"]), "last": max(good, default=None)}

    @r.post("/run")
    def run(x_backuphub: str = Header("")):
        ours(x_backuphub)
        if not run_all():
            raise HTTPException(409, "There are no backup jobs yet")
        return {"ok": True}

    return r
