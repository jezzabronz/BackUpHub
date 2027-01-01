"""A test restore: reads some files back from the newest backup and compares them with the originals. A backup that ran
without errors is only worth something if its files come back whole."""
import concurrent.futures
import datetime
import hashlib
import os
import random
import stat
import time

from .browser import chunks

EVERY = 7 * 86400
FILES, BYTES, SECONDS = 20, 200 << 20, 120  # where one test stops
BIGGEST = 50 << 20


def _seconds(t):
    return datetime.datetime.fromisoformat(t).timestamp() if isinstance(t, str) else t or 0


def pick(ls, tops, rnd, want=FILES, deadline=None):
    """Some files, each found by walking into folders at random. ls(path) lists one folder of the backup."""
    seen, found = {}, {}

    def entries(path):
        if path not in seen:
            seen[path] = ls(path)
        return seen[path]

    for _ in range(want * 5):
        if len(found) >= want or (deadline and time.monotonic() > deadline):
            break
        top = rnd.choice(tops)
        here, name = os.path.split(top.rstrip("/"))
        node = next((n for n in entries(here or "/") if n["name"] == name), None) if name else {"type": "dir", "path": "/"}
        if node is None:
            raise ValueError(f"{top} is not in the backup")
        while node and node["type"] == "dir":
            inside = [n for n in entries(node["path"]) if n["type"] in ("dir", "file")]
            path, node = node["path"], rnd.choice(inside) if inside else None
            if node is None:  # an empty folder, which need not be walked into again
                seen[path] = []
        if node and node["type"] == "file" and (node.get("size") or 0) <= BIGGEST:
            found[node["path"]] = node
    return list(found.values())


def run(engine, snapshot, made, tops, original, rnd=random, on_progress=lambda n, of: None):
    """made is when the backup started. tops are its folders and original(path) is where a file came from, both as the
    engine names them. Returns {ok, files, compared, bytes, message}."""
    deadline, out = time.monotonic() + SECONDS, {"ok": True, "files": 0, "compared": 0, "bytes": 0, "message": ""}
    wrong = []
    todo = pick(lambda p: engine.ls(snapshot, p), tops, rnd, deadline=time.monotonic() + SECONDS / 2)

    def read(node):
        if time.monotonic() > deadline or out["bytes"] > BYTES:
            return None
        h, size = hashlib.sha256(), 0
        for chunk in chunks(engine.open_file(snapshot, node["path"])):
            h.update(chunk)
            size += len(chunk)
        return h, size
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        results = pool.map(read, todo)  # in order, and the numbers below are only changed here
        for n, (node, got) in enumerate(zip(todo, results), 1):
            on_progress(n, len(todo))
            if got:
                _judge(node, *got, original, made, out, wrong)
    if wrong:
        out.update(ok=False, message="; ".join(wrong[:5])[:500])
    return out


def _judge(node, h, size, original, made, out, wrong):
    out["files"] += 1
    out["bytes"] += size
    path, shown = original(node["path"])
    if size != (node.get("size") or 0):
        wrong.append(f"{shown} came back incomplete")
        return
    same = _unchanged(path, node, made)
    if same is not None:
        out["compared"] += 1
        if same != h.digest():
            wrong.append(f"{shown} came back different")


def _unchanged(path, node, made):
    """The SHA-256 of the original, or None if it has changed since the backup or cannot be read."""
    try:
        before = os.lstat(path)
        # ctime also shows a change that left the date alone, which some programs do on purpose.
        if not stat.S_ISREG(before.st_mode) or before.st_size != (node.get("size") or 0) or abs(before.st_mtime - _seconds(node.get("mtime"))) > 0.01 or before.st_ctime >= made:
            return None
        with open(path, "rb") as f:
            digest = hashlib.file_digest(f, "sha256").digest()
        after = os.lstat(path)
    except OSError:
        return None
    return digest if (before.st_ctime_ns, before.st_size) == (after.st_ctime_ns, after.st_size) else None
