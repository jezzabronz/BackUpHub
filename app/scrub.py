"""Reads everything on the backup disk again, a little each day, to find data that the disk has damaged.

Restic names each file after the SHA-256 of its contents, so these can be checked without any key, encrypted ones too.
Files in normal folders have no such name. They are remembered when they are first read, and compared after that.
"""
import hashlib
import os
import random
import re
import sqlite3
import stat
import threading
import time

from .readable import NAME, TRASH

DAYS = 30  # to get through everything once
LEAST = 5 << 30  # bytes a day, so that a small disk is done sooner
SPEED = 60 << 20  # bytes a second, so that backups are not held up
SCHEMA = """
CREATE TABLE IF NOT EXISTS files(client TEXT, id TEXT, path TEXT, inode INTEGER, size INTEGER, mtime INTEGER, sha BLOB, at REAL, bad INTEGER DEFAULT 0, PRIMARY KEY(client, id));
"""


class Scrub:
    def __init__(self, db, data, storage, readable_jobs, speed=SPEED, least=LEAST):
        """db has the settings. What was read is kept in a file of its own, because it can be big."""
        self.db, self.storage, self.readable_jobs, self.speed, self.least = db, storage, readable_jobs, speed, least
        self.file, self.busy, self.closing, self.now = os.path.join(data, "checked.db"), threading.Lock(), threading.Event(), None

    def _open(self):
        c = sqlite3.connect(self.file, timeout=30)
        c.executescript(SCHEMA)
        return c

    def _repositories(self, cid):
        """Files of the encrypted and the compact storage"""
        for name in (cid, cid + "-compact"):
            top = os.path.join(self.storage, name)
            for kind in ("data", "index", "snapshots", "keys"):
                for folder, _, files in os.walk(os.path.join(top, kind)):
                    for f in files:
                        if re.fullmatch("[0-9a-f]{64}", f):
                            yield os.path.join(folder, f)

    def _folders(self, cid):
        """Files of the newest backup in normal folders, of one older one, and of one date of the trash can. Most files are the
        same one in all of them, and going through every date each day would take hours on a big disk."""
        for _, _, top in self.readable_jobs(cid):
            dates = [os.path.join(top, n) for n in sorted(os.listdir(top)) if NAME.fullmatch(n)]
            bins = [os.path.join(top, TRASH, n) for n in (os.listdir(os.path.join(top, TRASH)) if os.path.isdir(os.path.join(top, TRASH)) else []) if NAME.fullmatch(n)]
            for date in [*dates[-1:], *random.sample(dates[:-1], min(1, len(dates[:-1]))), *random.sample(bins, min(1, len(bins)))]:
                for folder, _, files in os.walk(date):
                    for f in files:
                        yield os.path.join(folder, f)

    def _read(self, path):
        """(SHA-256, details of the file), or None if it went away or changed meanwhile"""
        h, started, done = hashlib.sha256(), time.monotonic(), 0
        with open(path, "rb") as f:
            before = os.fstat(f.fileno())
            while chunk := f.read(1 << 20):
                h.update(chunk)
                done += len(chunk)
                if self.closing.wait(max(0, done / self.speed - (time.monotonic() - started))):
                    return None
            # Otherwise reading everything would push out what the machine keeps in memory for other programs.
            os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
            after = os.fstat(f.fileno())
        return (h.digest(), after) if (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns) else None

    def _id(self, path, inode, named):
        """In normal folders, the same file has a name in every backup that holds it, and those come and go."""
        return self._hex(path) if named else f"inode {inode}"

    def _hex(self, path):
        return os.path.relpath(path, self.storage).encode("utf-8", "surrogateescape").hex()

    def _full(self, text):
        return os.path.join(self.storage, bytes.fromhex(text).decode("utf-8", "surrogateescape"))

    def _check(self, c, cid, path, old, named):
        """Returns bytes read."""
        def keep(s, sha, bad):
            c.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?,?,?,?)", (cid, self._id(path, s.st_ino, named), self._hex(path), s.st_ino, s.st_size, s.st_mtime_ns, sha, time.time(), int(bad)))
        try:
            found = self._read(path)
        except FileNotFoundError:
            return 0
        except OSError as e:
            keep(os.lstat(path), old and old["sha"], True)
            print(f"The disk could not read {path}: {e}", flush=True)
            return 0
        if not found:
            return 0
        sha, s = found
        bad = sha.hex() != os.path.basename(path) if named else bool(old and old["sha"] and old["sha"] != sha)
        # A damaged file keeps what it should be, so that it is still known to be damaged next time.
        keep(s, old["sha"] if bad and not named else sha, bad)
        if bad:
            print(f"Damaged on the backup disk: {path}", flush=True)
        return s.st_size

    def run(self, cid, everything=False):
        """One day's share for one client, longest ago first. Returns (files read, bytes read)."""
        files = size = 0
        c = self._open()
        try:
            c.row_factory = sqlite3.Row
            known = {r["id"]: r for r in c.execute("SELECT * FROM files WHERE client=?", (cid,))}
            todo, total, seen = [], 0, {}
            for named, source in ((True, self._repositories(cid)), (False, self._folders(cid))):
                for path in source:
                    try:
                        s = os.lstat(path)
                    except OSError:
                        continue
                    if not stat.S_ISREG(s.st_mode) or s.st_ino in seen:
                        continue
                    seen[s.st_ino] = path
                    total += s.st_size
                    old = known.get(self._id(path, s.st_ino, named))
                    if old and (old["inode"], old["size"], old["mtime"]) != (s.st_ino, s.st_size, s.st_mtime_ns):
                        old = None
                    todo.append((old["at"] if old else 0, random.random(), path, old, named))
            share = total if everything else max(self.least, total // DAYS)
            for _, _, path, old, named in sorted(todo, key=lambda t: t[:2]):
                if size >= share or self.closing.is_set():
                    break
                size += self._check(c, cid, path, old, named)
                files += 1
                self.now = {"client": cid, "files": files, "bytes": size, "of": min(share, total)}
                if files % 200 == 0:
                    c.commit()
            c.commit()
            self._forget(c, cid, seen)
        finally:
            self.now = None
            c.close()
        return files, size

    def _forget(self, c, cid, seen):
        """Files that are gone. Damaged ones too, because nothing that is kept is damaged by them any more."""
        for i, path, inode in c.execute("SELECT id, path, inode FROM files WHERE client=?", (cid,)).fetchall():
            if os.path.lexists(self._full(path)):
                continue
            if i.startswith("inode") and inode in seen:  # only that backup of it is gone
                c.execute("UPDATE files SET path=? WHERE client=? AND id=?", (self._hex(seen[inode]), cid, i))
            else:
                c.execute("DELETE FROM files WHERE client=? AND id=?", (cid, i))
        c.commit()

    def daily(self, clients, everything=False):
        """Called often. Does each client once a day, one at a time."""
        if not self.busy.acquire(blocking=False):
            return False
        try:
            for cid in clients:
                last = self.db.get("scrub-" + cid) or {}
                if self.closing.is_set() or not (everything or time.time() - last.get("at", 0) > 86400):
                    continue
                files, size = self.run(cid, everything)
                if not self.closing.is_set():
                    self.db.set("scrub-" + cid, {"at": time.time(), "files": files, "bytes": size, **self.summary(cid)})
            return True
        finally:
            self.busy.release()

    def summary(self, cid):
        """{damaged, oldest: when the file that was read longest ago was read}"""
        c = self._open()
        try:
            bad, oldest = c.execute("SELECT coalesce(sum(bad), 0), min(at) FROM files WHERE client=?", (cid,)).fetchone()
            return {"damaged": bad, "oldest": oldest, "paths": [bytes.fromhex(r[0]).decode("utf-8", "replace") for r in c.execute("SELECT path FROM files WHERE client=? AND bad LIMIT 50", (cid,))]}
        finally:
            c.close()

    def last(self, cid):
        return self.db.get("scrub-" + cid)

    def close(self):
        self.closing.set()
