"""Turns encrypted backups into readable ones, on the server. The encrypted originals are left alone."""
import datetime
import json
import os
import queue
import shutil
import threading

from .readable import STAMP, ReadableError, _gib, _room


class Stopped(Exception):
    pass


def convert(repo, wanted, store, root, progress, stopping):
    """repo is a Restic, store a Readable. Backups that were already converted are skipped. Returns how many were done."""
    repo.check_connection()
    found = sorted((datetime.datetime.fromisoformat(s["time"]).astimezone(), s["id"]) for s in repo.snapshots() if s["id"] in wanted)
    # Oldest first, so that each one shares its unchanged files with the one before.
    todo = [(t.replace(tzinfo=None), i) for t, i in found if t.strftime(STAMP) not in store.snapshots()]
    unpacked = os.path.join(store.root, ".converting")
    os.makedirs(store.root, exist_ok=True)

    def check():
        if stopping.is_set():
            raise Stopped("The client went away")
    try:
        for n, (when, snapshot) in enumerate(todo, 1):
            shutil.rmtree(unpacked, ignore_errors=True)
            need, (free, keep) = repo.size(snapshot), _room(store.root)
            # The unchanged files of later backups are shared, so only the first is sure to need its full size.
            store.check_quota(0 if store.snapshots() else need)
            if need > free - keep:
                raise ReadableError(f"Not enough space on the server's backup disk to unencrypt the backup from {when:%Y-%m-%d %H:%M}. "
                                    f"It needs {_gib(need)} and {_gib(free)} is free. {_gib(keep)} is always left free.")

            def unpacking(done, total):
                check()
                if _room(store.root)[0] < keep // 2:
                    raise ReadableError("Stopped because the server's backup disk was nearly full.")
                progress({"number": n, "of": len(todo), "bytes_done": done, "bytes_total": total})
            os.mkdir(unpacked, 0o700)
            repo.unpack(snapshot, unpacked, root, unpacking)
            if store.snapshots():
                store.backup(["--", unpacked + "/"], when, lambda p: check())
            else:
                os.rename(unpacked, os.path.join(store.root, when.strftime(STAMP)))
    finally:
        shutil.rmtree(unpacked, ignore_errors=True)
    return len(todo)


def stream(repo, wanted, store, root, finished):
    """Runs convert() and yields its progress as lines of JSON. Stops the work if the reader goes away."""
    lines, stopping = queue.Queue(), threading.Event()

    def work():
        try:
            lines.put({"finished": convert(repo, wanted, store, root, lines.put, stopping)})
        except Exception as e:
            lines.put({"error": (str(e) or type(e).__name__)[:2000]})
        finally:
            finished()
            lines.put(None)
    threading.Thread(target=work, daemon=True).start()
    try:
        while True:
            try:
                line = lines.get(timeout=5)
            except queue.Empty:
                line = {}  # shows both sides that the other is still there
            if line is None:
                return
            yield json.dumps(line) + "\n"
    finally:
        stopping.set()
