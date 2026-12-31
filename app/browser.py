"""Browse, download and restore. Used by both roles, over either kind of storage."""
import os
import secrets
import threading
import time
from urllib.parse import quote

from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .encrypted import ResticError
from .plain import PlainError


class RestoreRequest(BaseModel):
    path: str
    target: str
    folder: str = Field(default="", max_length=300)


def guarded(fn, *args):
    try:
        return fn(*args)
    except (ResticError, PlainError) as e:
        raise HTTPException(400, str(e)) from None


class Browser:
    def __init__(self):
        self.root = os.environ.get("HUB_HOST_ROOT", "/host").rstrip("/")
        self.targets_root = os.environ.get("HUB_TARGETS", "/targets")
        self.restores, self.lock = [], threading.Lock()

    def inside(self, path):
        """Turn a path as seen on the backed-up machine into the stored path."""
        parts = [p for p in path.split("/") if p]
        if not path.startswith("/") or "\0" in path or ".." in parts or "." in parts:
            raise HTTPException(400, "Invalid path")
        return "/".join([self.root, *parts])

    def outside(self, path):
        return path[len(self.root):] or "/"

    def targets(self):
        out = []
        for name in sorted(os.listdir(self.targets_root)) if os.path.isdir(self.targets_root) else []:
            full = os.path.join(self.targets_root, name)
            if os.path.isdir(full):
                fs = os.statvfs(full)
                out.append({"name": name, "free": fs.f_bavail * fs.f_frsize})
        return out

    def destination(self, body):
        if body.target not in [t["name"] for t in self.targets()]:
            raise HTTPException(400, "Choose where to restore to")
        base = os.path.realpath(os.path.join(self.targets_root, body.target))
        parts = [p for p in body.folder.split("/") if p] or [
            time.strftime("restored-%Y-%m-%d_%H%M%S-") + secrets.token_hex(2)]
        if ".." in parts or "." in parts or "\0" in body.folder:
            raise HTTPException(400, "Invalid folder")
        dest = os.path.realpath(os.path.join(base, *parts))
        if not dest.startswith(base + "/"):
            raise HTTPException(400, "That folder leads outside the restore location")
        if os.path.lexists(dest) and (not os.path.isdir(dest) or os.listdir(dest)):
            raise HTTPException(409, "That folder already has files in it. Choose a new or empty one.")
        return dest, "/".join([body.target, *parts])

    def attach(self, r, prefix, engine_for, snapshots_for):
        """prefix must contain {src}, which engine_for turns into a storage engine."""
        @r.get("/targets")
        def targets():
            return self.targets()

        @r.get("/restores")
        def restores():
            return self.restores[-20:][::-1]

        @r.get(prefix + "/snapshots")
        def snapshots(src: str):
            return guarded(snapshots_for, src)

        @r.get(prefix + "/{snap}/files")
        def files(src: str, snap: str, path: str = "/"):
            return [{**n, "path": self.outside(n["path"])} for n in guarded(engine_for(src).ls, snap, self.inside(path))]

        @r.get(prefix + "/{snap}/download")
        def download(src: str, snap: str, path: str, archive: str = ""):
            e, full, headers = engine_for(src), self.inside(path), {"X-Content-Type-Options": "nosniff"}
            name = os.path.basename(full) if path.strip("/") else "backup"
            if archive:
                if archive not in ("zip", "tar") or not e.archives:
                    raise HTTPException(400, "That download type is not available")
                guarded(e.ls, snap, full)
                source, name = guarded(e.open_archive, snap, full, archive, self.root), f"{name}.{archive}"
            else:
                found = [n for n in guarded(e.ls, snap, os.path.dirname(full))
                         if n["path"] == full and n["type"] == "file"]
                if not found:
                    raise HTTPException(404, "No such file in this backup")
                source = guarded(e.open_file, snap, full)
                # Makes a cut-off download show as failed, not as a short file.
                headers["Content-Length"] = str(found[0]["size"] or 0)
            headers["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(name, safe="")

            def stream():
                if not e.archives:
                    with source:
                        while chunk := source.read(1 << 20):
                            yield chunk
                    return
                try:
                    while chunk := source.stdout.read(1 << 20):
                        yield chunk
                    if source.wait():
                        raise ResticError("Download failed part-way")
                finally:
                    source.kill()
                    source.stdout.close()
                    source.wait()
            return StreamingResponse(stream(), media_type="application/octet-stream", headers=headers)

        @r.post(prefix + "/{snap}/restore")
        def restore(src: str, snap: str, body: RestoreRequest):
            e, full = engine_for(src), self.inside(body.path)
            with self.lock:
                if any(x["status"] == "running" for x in self.restores):
                    raise HTTPException(409, "A restore is already running")
                dest, shown = self.destination(body)
                entry = {"id": secrets.token_hex(4), "path": body.path, "to": shown, "started": time.time(),
                         "finished": None, "status": "running", "message": ""}
                self.restores.append(entry)

            def work():
                try:
                    e.restore(snap, full, dest, self.root)
                    entry["status"] = "ok"
                except Exception as x:
                    entry["message"], entry["status"] = str(x) or type(x).__name__, "failed"
                entry["finished"] = time.time()
            threading.Thread(target=work, daemon=True).start()
            return entry
