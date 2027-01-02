"""Browse, download and restore. Used by both roles, over either kind of storage."""
import collections
import itertools
import json
import os
import secrets
import subprocess
import threading
import time
from urllib.parse import quote

from fastapi import HTTPException, Query
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from . import history, native, photos, view
from .compact import merge_trash
from .encrypted import ResticError
from .readable import ReadableError


class RestoreRequest(BaseModel):
    path: str
    target: str
    folder: str = Field(default="", max_length=300)


def guarded(fn, *args):
    try:
        return fn(*args)
    except (ResticError, ReadableError) as e:
        raise HTTPException(400, str(e)) from None


def why(program):
    """What a program that failed had to say about it"""
    if not hasattr(program, "errors_file"):
        return ""
    program.errors_file.seek(0)
    lines = program.errors_file.read(20000).decode(errors="replace").strip().splitlines()
    try:
        text = json.loads(lines[-1])["message"]
    except (ValueError, KeyError, TypeError, IndexError):
        text = lines[-1] if lines else ""
    return ". " + text[:500] if text else ""


def chunks(source):
    """The contents of a file, a program's output, or something that already comes in chunks."""
    if isinstance(source, subprocess.Popen):
        try:
            while chunk := source.stdout.read(1 << 20):
                yield chunk
            if source.wait():
                raise ResticError("Download failed part-way" + why(source))
        finally:
            source.kill()
            source.stdout.close()
            source.wait()
            if hasattr(source, "errors_file"):
                source.errors_file.close()
    elif hasattr(source, "read"):
        with source:
            while chunk := source.read(1 << 20):
                yield chunk
    else:
        yield from source


class Browser:
    def __init__(self):
        self.root = "" if native.ON else os.environ.get("HUB_HOST_ROOT", "/host").rstrip("/")
        self.targets_root = os.environ.get("HUB_TARGETS", "/targets")
        self.restores, self.lock = [], threading.Lock()
        self.differ, self.names, self.binned = history.Differ(), history.Names(), {}
        self.thumbs = photos.Thumbs()

    def inside(self, path):
        """Turn a path as seen on the backed-up machine into the stored path."""
        parts = [p for p in path.split("/") if p]
        if not path.startswith("/") or "\0" in path or ".." in parts or "." in parts:
            raise HTTPException(400, "Invalid path")
        return "/".join([self.root, *parts]) or "/"  # without a container, root is empty

    def real(self, path):
        """Turn a path as seen on the backed-up machine into one that this process can open."""
        try:
            return native.real(self.inside(path))
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    def outside(self, path):
        return native.shown(path)[len(self.root):] or "/"

    def stored(self, e, path):
        """The path as this storage engine knows it."""
        full = self.inside(path)
        return full if e.prefixed else self.outside(full)

    def targets(self):
        out = []
        for name in sorted(os.listdir(self.targets_root)) if os.path.isdir(self.targets_root) else []:
            full = os.path.join(self.targets_root, name)
            if os.path.isdir(full):
                out.append({"name": name, "free": native.space(full)[1]})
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
        if not dest.startswith(base + os.sep):
            raise HTTPException(400, "That folder leads outside the restore location")
        if os.path.lexists(dest) and (not os.path.isdir(dest) or os.listdir(dest)):
            raise HTTPException(409, "That folder already has files in it. Choose a new or empty one.")
        return dest, "/".join([body.target, *parts])

    def find(self, e, src, snapshots, q):
        """Every file that was ever in these backups and has all the words of q in its path"""
        words = q.split()
        if not words:
            raise HTTPException(422, "Type a part of the name")
        if hasattr(e, "search"):
            return guarded(e.search, words)
        names, gone = self.ever(e, src, snapshots)
        found = history.found({p: s for p, (s, _) in names.items()}, gone, words)
        for f in found["files"]:
            f["view"] = view.kind(f["name"])
        return found

    def ever(self, e, src, snapshots):
        """({path: (newest backup with it, when it was changed)}, {path: (when it was deleted, last backup with it)})"""
        show, newest, names = self.outside if e.prefixed else str, {}, {}
        for s in sorted(snapshots, key=lambda s: s["time"]):
            newest[s["name"], tuple(s["paths"])] = s["id"]
        for i in newest.values():
            names.update((show(p), (i, at)) for p, at in guarded(self.names.of, e, src, i))
        gone = guarded(self.differ.deleted, e, src, snapshots, show)
        if hasattr(e, "binned"):
            gone = guarded(merge_trash, gone, e, self.binned)
        if hasattr(e, "binned_names"):
            gone = {**e.binned_names(), **gone}
        return names, gone

    def album(self, e, src, snapshots, month):
        """The months that have photos, or the photos of one month"""
        if hasattr(e, "album"):
            return guarded(e.album, month)
        names, gone = self.ever(e, src, snapshots)
        show, times = self.outside if e.prefixed else str, {}
        gone = {p: x for p, x in gone.items() if p not in names and photos.wanted(p)}
        # The dates of deleted ones are in the last backup that has them. Reading many lists would take too long.
        many = collections.Counter(s for _, s in gone.values())
        for s, _ in many.most_common(4):
            times.update(((s, show(p)), at) for p, at in guarded(self.names.of, e, src, s) if at)
        every = photos.merge(names, {p: (s, times.get((s, p), 0)) for p, (_, s) in gone.items()}, {p: when for p, (when, _) in gone.items()})
        if not month:
            return {"months": photos.months(every)}
        found = [p for p in every if photos.month(p["taken"]) == month]
        return {"photos": [{**p, "view": view.kind(p["name"]), "movie": photos.ending(p["name"]) in photos.MOVIES} for p in found[:photos.SHOWN]], "more": max(0, len(found) - photos.SHOWN)}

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

        @r.get(prefix + "/changes")
        def changes(src: str, path: str = "/", days: float = Query(1, gt=0, le=366), new: bool = False, search: str = Query("", max_length=200)):
            """Files that were replaced or deleted recently, one folder at a time."""
            self.inside(path)
            e = engine_for(src)
            found, compared = guarded(self.differ.changes, e, src, guarded(snapshots_for, src), time.time() - days * 86400,
                                      self.outside if e.prefixed else str)
            return {**history.folder(found, path, new, search.strip()), "compared": compared}

        @r.get(prefix + "/search")
        def search(src: str, q: str = Query(max_length=200)):
            return self.find(engine_for(src), src, guarded(snapshots_for, src), q)

        @r.get(prefix + "/photos")
        def album(src: str, month: str = Query("", pattern=r"^(\d{4}-\d\d|unknown)?$")):
            return self.album(engine_for(src), src, guarded(snapshots_for, src), month)

        @r.get(prefix + "/{snap}/thumb")
        def thumb(src: str, snap: str, path: str, side: int = Query(320, ge=64, le=2048)):
            """A small picture of a photo. There is none of films."""
            e = engine_for(src)
            if photos.ending(path) not in photos.ALL - photos.MOVIES:
                raise HTTPException(415, "This is not a photo")
            full = self.stored(e, path)
            picture = self.thumbs.get((src, snap, path, side), path, side, lambda: chunks(guarded(e.open_file, snap, full)))
            if not picture:
                raise HTTPException(415, "This photo cannot be shown here. Download it instead")
            return Response(picture, media_type="image/jpeg")

        @r.get(prefix + "/trash")
        def trash(src: str, path: str = "/"):
            """Deleted files, one folder at a time."""
            self.inside(path)
            e = engine_for(src)
            if hasattr(e, "trash"):
                found = guarded(e.trash, path)
            else:
                gone = guarded(self.differ.deleted, e, src, guarded(snapshots_for, src), self.outside if e.prefixed else str)
                if hasattr(e, "binned"):
                    gone = guarded(merge_trash, gone, e, self.binned)
                found = history.trash_folder(gone, path)
            return [{**n, "view": n["type"] == "file" and view.kind(n["name"])} for n in found]

        @r.get(prefix + "/versions")
        def versions(src: str, path: str):
            e = engine_for(src)
            return [{**v, "view": view.kind(os.path.basename(path))}
                    for v in history.distinct(guarded(snapshots_for, src), guarded(e.versions, self.stored(e, path)))]

        @r.get(prefix + "/{snap}/files")
        def files(src: str, snap: str, path: str = "/"):
            e = engine_for(src)
            return [{**n, "path": self.outside(n["path"]) if e.prefixed else n["path"],
                     "view": n["type"] == "file" and view.kind(n["name"])} for n in guarded(e.ls, snap, self.stored(e, path))]

        @r.get(prefix + "/{snap}/download")
        def download(src: str, snap: str, path: str, archive: str = "", show: bool = False):
            e, headers = engine_for(src), {"X-Content-Type-Options": "nosniff"}
            full = self.stored(e, path)
            name = os.path.basename(full) if path.strip("/") else "backup"
            if archive:
                if archive not in e.archives:
                    raise HTTPException(400, "That download type is not available")
                guarded(e.ls, snap, full)
                source, name = guarded(e.open_archive, snap, full, archive, self.root if e.prefixed else ""), f"{name}.{archive}"
            else:
                found = [n for n in guarded(e.ls, snap, os.path.dirname(full))
                         if n["path"] == full and n["type"] == "file"]
                if not found:
                    raise HTTPException(404, "No such file in this backup")
                source = guarded(e.open_file, snap, full)
                # Makes a cut-off download show as failed, not as a short file.
                headers["Content-Length"] = str(found[0]["size"] or 0)
            if show and not archive:
                if not view.kind(name):
                    raise HTTPException(415, "A browser cannot show this kind of file. Download it instead")
                parts, (media_type, extra) = chunks(source), view.headers(name)
                first = next(parts, b"")
                if view.kind(name) == "text" and not view.looks_like_text(first[:65536]):
                    parts.close()
                    raise HTTPException(415, "This file is not text, so a browser cannot show it. Download it instead")
                headers["Content-Disposition"] = "inline; filename*=UTF-8''" + quote(name, safe="")
                return StreamingResponse(itertools.chain([first], parts), media_type=media_type, headers={**headers, **extra})
            headers["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(name, safe="")

            return StreamingResponse(chunks(source), media_type="application/octet-stream", headers=headers)

        @r.post(prefix + "/{snap}/restore")
        def restore(src: str, snap: str, body: RestoreRequest):
            e = engine_for(src)
            full = self.stored(e, body.path)
            with self.lock:
                if any(x["status"] == "running" for x in self.restores):
                    raise HTTPException(409, "A restore is already running")
                dest, shown = self.destination(body)
                entry = {"id": secrets.token_hex(4), "path": body.path, "to": shown, "started": time.time(),
                         "finished": None, "status": "running", "message": ""}
                self.restores.append(entry)

            def work():
                try:
                    e.restore(snap, full, dest, self.root if e.prefixed else "")
                    entry["status"] = "ok"
                except Exception as x:
                    entry["message"], entry["status"] = str(x) or type(x).__name__, "failed"
                entry["finished"] = time.time()
            threading.Thread(target=work, daemon=True).start()
            return entry
