"""Measures how much space each client uses on the server, and holds clients to their quotas."""
import os
import queue
import threading
import time

from .readable import TRASH, Readable

# How full a quota may be before its client is warned.
QUOTA_WARN = 90
SCHEMA = """
CREATE TABLE IF NOT EXISTS sizes(client TEXT, job TEXT, snapshot TEXT, bytes INTEGER, PRIMARY KEY(client, job, snapshot));
CREATE TABLE IF NOT EXISTS history(client TEXT, hour INTEGER, used INTEGER, PRIMARY KEY(client, hour));
"""


def tree_size(top):
    """Bytes on the disk. Files with several names count once."""
    total, seen, folders = 0, set(), [top]
    while folders:
        try:
            with os.scandir(folders.pop()) as it:
                for e in it:
                    try:
                        s = e.stat(follow_symlinks=False)
                    except OSError:
                        continue  # deleted while we looked
                    if e.is_dir(follow_symlinks=False):
                        folders.append(e.path)
                    elif s.st_nlink > 1:
                        if s.st_ino in seen:
                            continue
                        seen.add(s.st_ino)
                    total += s.st_blocks * 512
        except OSError:
            continue
    return total


def added_size(new, old):
    """Bytes on the disk that the backup in new needs on top of the one before it, in old."""
    total, fresh, shared, folders = 0, {}, set(), [""]
    while folders:
        here = folders.pop()
        try:
            with os.scandir(os.path.join(new, here)) as it:
                for e in it:
                    path = os.path.join(here, e.name)
                    try:
                        s = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if e.is_dir(follow_symlinks=False):
                        folders.append(path)
                    elif s.st_nlink > 1:
                        try:
                            same = os.lstat(os.path.join(old, path)).st_ino == s.st_ino
                        except OSError:
                            same = False
                        if same:
                            shared.add(s.st_ino)
                        else:
                            fresh[s.st_ino] = s.st_blocks * 512
                        continue
                    total += s.st_blocks * 512
        except OSError:
            continue
    return total + sum(n for ino, n in fresh.items() if ino not in shared)


def trash_size(top):
    """Bytes of deleted files that no backup holds any more. The others are already counted with their backup."""
    names, total = {}, 0
    for folder, _, files in os.walk(top):
        for name in files:
            try:
                s = os.lstat(os.path.join(folder, name))
            except OSError:
                continue
            n, size = names.get(s.st_ino, (s.st_nlink, 0))
            names[s.st_ino] = (n - 1, s.st_blocks * 512)
    for other_names, size in names.values():
        total += size if other_names <= 0 else 0
    return total


class Usage:
    """Measuring reads every file's details, so it happens in the background, and only after something changed."""

    def __init__(self, db, storage, readable_jobs, on_change, tidy=lambda cid: None, shelf=None):
        self.shelf = shelf
        self.db, self.storage, self.readable_jobs, self.on_change, self.tidy = db, storage, readable_jobs, on_change, tidy
        self.todo, self.waiting, self.lock = queue.Queue(), set(), threading.Lock()
        self.closing = threading.Event()
        self.ready, self.hourly = lambda: True, lambda: None

    def start(self):
        for c in self.db.q("SELECT id FROM clients"):
            self.request(c["id"])
        threading.Thread(target=self._work, daemon=True).start()
        threading.Thread(target=self._tick, daemon=True).start()

    def request(self, cid):
        with self.lock:
            if cid not in self.waiting:
                self.waiting.add(cid)
                self.todo.put(cid)

    def _work(self):
        while not self.closing.is_set():
            cid = self.todo.get()
            if cid is None:
                return
            with self.lock:
                self.waiting.discard(cid)
            if not self.ready():
                continue  # the disk is missing, which must not look like the backups are gone
            try:
                self.tidy(cid)
            except Exception as e:
                print(f"Could not tidy the old backups of {cid}: {e!r}", flush=True)
            try:
                self.measure(cid)
            except Exception as e:
                print(f"Could not measure the space used by {cid}: {e!r}", flush=True)

    def _tick(self):
        while True:
            try:
                if not self.ready():
                    continue
                self.hourly()
                fs = os.statvfs(self.storage)
                self._remember("", (fs.f_blocks - fs.f_bavail) * fs.f_frsize)
                for c in self.db.q("SELECT id FROM clients"):
                    if (used := self.used(c["id"])) is not None:
                        self._remember(c["id"], used)
                # After two months, one point a day is enough.
                self.db.q("DELETE FROM history WHERE hour<? AND hour%24!=0", int(time.time() // 3600) - 60 * 24)
            except Exception as e:
                print(f"Could not record the space used: {e!r}", flush=True)
            finally:
                if self.closing.wait(3600):
                    return

    def close(self):
        self.closing.set()
        self.todo.put(None)

    def _remember(self, cid, used):
        self.db.q("INSERT OR REPLACE INTO history VALUES(?,?,?)", cid, int(time.time() // 3600), used)

    def measure(self, cid):
        repo = os.path.join(self.storage, cid)
        encrypted = tree_size(repo) if os.path.isdir(repo) else 0
        jobs = self.readable_jobs(cid)
        for uid, _, folder in jobs:
            snapshots, before = Readable(folder).snapshots(), None
            known = {r["snapshot"] for r in self.db.q("SELECT snapshot FROM sizes WHERE client=? AND job=?", cid, uid)}
            gone = known - set(snapshots) - {TRASH}
            for s in gone:
                self.db.q("DELETE FROM sizes WHERE client=? AND job=? AND snapshot=?", cid, uid, s)
            last = ""
            for s in snapshots:
                path = os.path.join(folder, s)
                # Files first stored in a backup that is now gone belong to the one after it.
                if s not in known or any(last < g < s for g in gone):
                    size = added_size(path, before) if before else tree_size(path)
                    self.db.q("INSERT OR REPLACE INTO sizes VALUES(?,?,?,?)", cid, uid, s, size)
                before, last = path, s
            self.db.q("INSERT OR REPLACE INTO sizes VALUES(?,?,?,?)", cid, uid, TRASH, trash_size(os.path.join(folder, TRASH)))
        for r in self.db.q("SELECT DISTINCT job FROM sizes WHERE client=?", cid):
            if r["job"] not in {uid for uid, _, _ in jobs}:
                self.db.q("DELETE FROM sizes WHERE client=? AND job=?", cid, r["job"])
        if self.shelf:
            self.shelf.measure(cid)
        self.db.q("UPDATE clients SET encrypted_bytes=? WHERE id=?", encrypted, cid)
        self._remember(cid, self.used(cid))
        self.on_change()

    def used(self, cid):
        """Bytes, or None before the first measurement."""
        r = self.db.q("SELECT encrypted_bytes + (SELECT coalesce(sum(bytes), 0) FROM sizes WHERE client=c.id) + (SELECT coalesce(sum(bytes), 0) FROM compact WHERE client=c.id) AS n FROM clients c WHERE id=?", cid)
        return r[0]["n"] if r else None

    def parts(self, cid):
        """What the space goes to, in an order that stays the same. Empty before the first measurement."""
        r = self.db.q("SELECT encrypted_bytes FROM clients WHERE id=?", cid)
        if not r or r[0]["encrypted_bytes"] is None:
            return []
        out = [{"id": "encrypted", "name": "Encrypted backups", "bytes": r[0]["encrypted_bytes"], "backups": None}] if r[0]["encrypted_bytes"] else []
        sizes = {(s["job"], s["trash"]): s for s in self.db.q("SELECT job, snapshot=? AS trash, sum(bytes) AS n, count(*) AS backups FROM sizes WHERE client=? GROUP BY job, trash", TRASH, cid)}
        jobs = [j for j in self.readable_jobs(cid) if (j[0], 0) in sizes]
        out += [{"id": uid, "name": name, "bytes": sizes[uid, 0]["n"], "backups": sizes[uid, 0]["backups"]} for uid, name, _ in jobs]
        out += [{"id": "compact-" + r["uid"], "name": r["name"] + (", compact" if r["name"] in {p["name"] for p in out} else ""), "bytes": r["bytes"], "backups": r["backups"]}
                for r in self.db.q("SELECT uid, name, bytes, backups FROM compact WHERE client=? ORDER BY name, uid", cid)]
        trash = sum(s["n"] for (_, is_trash), s in sizes.items() if is_trash)
        return out + ([{"id": "trash", "name": "Trash can", "bytes": trash, "backups": None}] if trash else [])

    def left(self, cid):
        """Bytes this client may still add, or None without a quota."""
        r = self.db.q("SELECT quota FROM clients WHERE id=?", cid)
        return max(0, r[0]["quota"] - (self.used(cid) or 0)) if r and r[0]["quota"] else None

    def storage_for(self, cid):
        """The quota in the same form as a disk, or None without one. The disk itself may have less room than the quota."""
        r = self.db.q("SELECT quota FROM clients WHERE id=?", cid)
        if not r or not r[0]["quota"]:
            return None
        quota, used = r[0]["quota"], self.used(cid) or 0
        try:
            fs = os.statvfs(self.storage)
            room = fs.f_bavail * fs.f_frsize
        except OSError:
            room = 0
        percent = round(100 * used / quota, 1)
        return {"total": quota, "used": used, "free": min(max(0, quota - used), room), "used_percent": percent,
                "low": percent >= QUOTA_WARN, "full": used >= quota, "quota": True}

    def cut_off(self):
        """Clients that kept sending encrypted data well past their quota. BackUpHub itself stops at the quota, so this
        is for one that has been tampered with. Lowering a quota below what is already used must not trigger it."""
        return {c["id"] for c in self.db.q("SELECT id, quota, quota_base FROM clients WHERE quota IS NOT NULL")
                if (self.used(c["id"]) or 0) > max(c["quota"], c["quota_base"] or 0) * 1.05 + (1 << 30)}

    def history(self, cid):
        out = [[r["hour"] * 3600, r["used"]] for r in self.db.q("SELECT hour, used FROM history WHERE client=? ORDER BY hour", cid)]
        return out[-2000:]
