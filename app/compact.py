"""Compact storage: files are cut into pieces, compressed, and each piece is kept once for all of a machine's compact jobs.

It is a restic repository without a password, so it is as private as normal folders are: whoever can use the server or its
disk can open it, and there is no key to lose. The client adds backups straight to it and cannot delete any. The server
can open it, so unlike encrypted backups, it looks after the old ones itself.
"""
import collections
import datetime
import json
import os
import re
import shutil
import tempfile
import threading
import time

from . import native
from .encrypted import Restic, ResticError
from .readable import STAMP, _gib, _room
from .retention import expired
from .usage import tree_size

END = "-compact"  # of the folder, beside the one for encrypted backups
PREFIX = "compact-"  # of job ids on the web pages, where a job may have backups of both kinds
HOST = "backuphub"  # a container's own name changes, which would hide the backup before this one
SCHEMA = """
CREATE TABLE IF NOT EXISTS compact(client TEXT, uid TEXT, name TEXT, bytes INTEGER, backups INTEGER, PRIMARY KEY(client, uid));
CREATE TABLE IF NOT EXISTS compact_seen(client TEXT, snapshot TEXT, at REAL, PRIMARY KEY(client, snapshot));
"""


def _when(s):
    return datetime.datetime.fromisoformat(s["time"]).timestamp()


def _tagged(s, kind):
    return next((t[len(kind):] for t in s.get("tags") or [] if t.startswith(kind)), None)


def _name(s):
    return next((t for t in s.get("tags") or [] if not re.fullmatch("(job|trash):[0-9a-f]{8}", t)), "Unnamed")


def _tags(name, kind, uid):
    return ["--tag", name.replace(",", " "), "--tag", kind + uid, "--host", HOST]


class Compact(Restic):
    """One job's backups. Paths are the machine's own, without /host in front."""
    prefixed = False

    def __init__(self, repo, uid, **options):
        super().__init__(repo, None, **options)
        self.uid, self.known = uid, {}
        # Deleting needs the repository to itself, and something else may be reading it just then. So wait for a turn.
        self.base += ["--retry-lock", "10m"]

    def everything(self):
        return super().snapshots()

    def snapshots(self):
        return [s for s in self.everything() if _tagged(s, "job:") == self.uid]

    def listing(self, show_path=None):
        return [{"id": s["id"], "time": _when(s), "name": "", "paths": [], "status": "ok"} for s in sorted(self.snapshots(), key=_when, reverse=True)]

    def save(self, name, root, paths, excludes, on_progress, skip):
        """Backs up paths, which are below root."""
        root = root or "/"
        found = self.snapshots()
        parent = ["--parent", max(found, key=_when)["id"]] if found else []
        full = lambda p: on_progress({**p, "current": [root.rstrip("/") + "/" + f.lstrip("/") for f in p["current"]]})
        if native.WINDOWS:  # a path cannot lead from one drive to another
            return self.backup(paths, excludes, on_progress, skip=skip, options=[*_tags(name, "job:", self.uid), *parent, "--retry-lock", "30m"])
        return self.backup([os.path.relpath(p, root) for p in paths], excludes, full, skip=skip, root=root.rstrip("/"), cwd=root,
                           options=[*_tags(name, "job:", self.uid), *parent, "--retry-lock", "30m"])

    def binned(self):
        """[(when it was deleted, snapshot id)] of files that were deleted and are only kept for the trash can."""
        return sorted(((_when(s), s["id"]) for s in self.everything() if _tagged(s, "trash:") == self.uid), reverse=True)

    def contents(self, snapshot):
        """The path of every file in a snapshot."""
        return [n["path"] for n in self._nodes(snapshot) if n["type"] != "dir"]

    def _nodes(self, snapshot):
        for line in self._run("ls", snapshot).splitlines():
            n = json.loads(line)
            if "path" in n and "type" in n:
                yield n


def merge_trash(gone, engine, cache):
    """Adds the files in the trash can to {path: (time, snapshot)} of those that an existing backup still has."""
    gone = dict(gone)
    for when, snapshot in engine.binned():
        if snapshot not in cache:
            cache[snapshot] = engine.contents(snapshot)
        for p in cache[snapshot]:
            gone.setdefault(p, (when, snapshot))
    return gone


class Shelf:
    """The server's side. Every method that changes something must only be called by one thread at a time for a client."""

    def __init__(self, db, storage, pinned=lambda cid, src: ()):
        """pinned(client, job) is the ids of backups that are never deleted."""
        self.db, self.storage, self.making, self.raw, self.pinned = db, storage, threading.Lock(), {}, pinned

    def path(self, cid):
        return os.path.join(self.storage, cid + END)

    def exists(self, cid):
        return os.path.isfile(os.path.join(self.path(cid), "config"))

    def clients(self):
        """Every client with compact backups on this disk."""
        return [n.removesuffix(END) for n in os.listdir(self.storage) if re.fullmatch(f"c[0-9a-f]{{12}}{END}", n) and self.exists(n.removesuffix(END))]

    def ready(self, cid):
        with self.making:
            if not self.exists(cid):
                Restic(self.path(cid), None).init()

    def job(self, cid, uid):
        return Compact(self.path(cid), uid)

    def jobs(self, cid):
        return self.db.q("SELECT uid, name, bytes, backups FROM compact WHERE client=? ORDER BY name, uid", cid) if self.exists(cid) else []

    def _seen(self, cid, snaps):
        """{id: when it was made}. A client could lie about that, to have the real backups look old and be deleted. So a time
        is only believed if the server saw the backup arrive around then, or if it has no record of this client at all."""
        known = {r["snapshot"]: r["at"] for r in self.db.q("SELECT snapshot, at FROM compact_seen WHERE client=?", cid)}
        new, now, fresh = {}, time.time(), not known
        for s in snaps:
            if s["id"] not in known:
                claimed = _when(s)
                new[s["id"]] = claimed if claimed <= now + 300 and (fresh or now - claimed < 2 * 86400) else now
        self._remember(cid, new)
        return {**known, **new}

    def _remember(self, cid, times):
        for i, at in times.items():
            self.db.q("INSERT OR REPLACE INTO compact_seen VALUES(?,?,?)", cid, i, at)

    def _order(self, cid, snaps):
        """{uid: ([(time, snapshot)] of its backups, the same of its trash can)}, oldest first"""
        seen, out = self._seen(cid, snaps), collections.defaultdict(lambda: ([], []))
        for s in snaps:
            for n, kind in enumerate(("job:", "trash:")):
                if uid := _tagged(s, kind):
                    out[uid][n].append((datetime.datetime.fromtimestamp(seen[s["id"]]), s))
        for lists in out.values():
            for x in lists:
                x.sort(key=lambda p: (p[0], p[1]["id"]))
        return out

    def old(self, cid, keep):
        """[{name, total, backups to delete, dates to empty from the trash can}]"""
        out = []
        for uid, (made, binned) in self._order(cid, self.job(cid, "").everything()).items():
            times = {s["id"]: t for t, s in made}
            out.append({"uid": uid, "name": _name((made or binned)[-1][1]), "total": len(made), "backups": sorted(expired(times, keep) - set(self.pinned(cid, PREFIX + uid)), key=times.get),
                        "trash": [s["id"] for t, s in binned if made and made[-1][0] - t > keep.longest], "times": times, "made": made, "binned": binned})
        return out

    def changes(self, cid):
        """{uid: (ids of its backups, oldest first, and a function that compares two of them)}"""
        repo = self.job(cid, "")
        made = {uid: [s for _, s in made] for uid, (made, _) in self._order(cid, repo.everything()).items()} if self.exists(cid) else {}
        files = {s["id"]: (s.get("summary") or {}).get("total_files_processed", 0) for l in made.values() for s in l}
        return {uid: ([s["id"] for s in l], lambda old, new: ([p for p, what in repo.diff(old, new) if what != "new"], files[old])) for uid, l in made.items()}

    def tidy(self, cid, keep, hold=()):
        """Deletes backups that are no longer needed, but none of the jobs in hold. Files that were deleted on the client go
        in the trash can first."""
        if not self.exists(cid) or not keep.enabled:
            return 0
        repo, gone = self.job(cid, ""), []
        repo._run("unlock")  # only locks left behind by something that was cut off
        for j in self.old(cid, keep):
            if j["uid"] in hold:
                continue
            made = j["made"]
            for (_, s), (when, after) in zip(made, made[1:]):
                if s["id"] in j["backups"]:
                    if made[-1][0] - when <= keep.longest and not any(abs((t - when).total_seconds()) < 1 for t, _ in j["binned"]):
                        self._bin(cid, j, s["id"], after["id"], when)
                    gone.append(s["id"])
            gone += j["trash"]
        if gone:
            for i in range(0, len(gone), 200):
                repo._run("forget", *gone[i:i + 200])
            for i in gone:
                self.db.q("DELETE FROM compact_seen WHERE client=? AND snapshot=?", cid, i)
            self.db.set("prune-" + cid, True)
        # Freeing the space is slow on a big disk, so once a day is enough.
        if self.db.get("prune-" + cid) and time.time() - (self.db.get("pruned-" + cid) or 0) > 86400:
            self.prune(cid)
        return len(gone)

    def prune(self, cid):
        self.job(cid, "")._run("prune")
        self.db.set("prune-" + cid, False)
        self.db.set("pruned-" + cid, time.time())

    def _bin(self, cid, j, old, new, when):
        """Keeps the files that are in old but not in new, as a small backup of their own."""
        repo = self.job(cid, j["uid"])
        gone = [m["path"] for m in map(json.loads, repo._run("diff", old, new).splitlines()) if m.get("message_type") == "change" and m["modifier"][:1] == "-"]
        folders, wanted = {p.rstrip("/") for p in gone if p.endswith("/")}, []
        for p in gone:
            p = p.rstrip("/")
            above = p
            while (above := os.path.dirname(above)) not in ("/", "") and above not in folders:
                pass
            if above in ("/", "") and "\n" not in p:
                wanted.append(p)  # a folder brings along everything in it
        if not wanted:
            return
        tmp = os.path.join(self.storage, f".{cid}{END}.trash")
        shutil.rmtree(tmp, ignore_errors=True)
        free, keep = _room(self.storage)
        if free < keep // 2:
            raise ResticError("There is too little space left to keep the deleted files of old backups")
        os.mkdir(tmp, 0o700)
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", errors="surrogateescape") as f:
                # Trailing spaces would be cut off, and $ would be read as the start of a variable.
                f.writelines(re.sub(r"\s$", lambda m: f"[{m[0]}]", re.sub(r"([\\*?\[\]])", r"\\\1", p).replace("$", "$$")) + "\n" for p in wanted)
                f.flush()
                repo._run("restore", old, "--target", tmp, "--include-file", f.name)
            if os.listdir(tmp):
                made, _ = repo.backup(["."], cwd=tmp, options=[*_tags(j["name"], "trash:", j["uid"]), "--time", when.strftime("%Y-%m-%d %H:%M:%S")])
                self._remember(cid, {made["snapshot_id"]: when.timestamp()})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def measure(self, cid):
        """Space that several jobs share is divided between them, in proportion to what each would need by itself."""
        rows = []
        if self.exists(cid):
            snaps = self.job(cid, "").everything()
            self._seen(cid, snaps)
            jobs = collections.defaultdict(list)
            for s in sorted(snaps, key=_when):
                if uid := _tagged(s, "job:"):
                    jobs[uid].append(s)
            key = frozenset(s["id"] for s in snaps)
            if self.raw.get(cid, (None,))[0] != key:
                each = {uid: 1 if len(jobs) < 2 else json.loads(self.job(cid, uid)._run("stats", "--mode", "raw-data", "--tag", "job:" + uid))["total_size"] for uid in jobs}
                self.raw[cid] = (key, each)
            each, total = self.raw[cid][1], tree_size(self.path(cid))
            rows = [(cid, uid, _name(l[-1]), round(total * each[uid] / (sum(each.values()) or 1)), len(l)) for uid, l in jobs.items()]
        self.db.q("DELETE FROM compact WHERE client=?", cid)
        for r in rows:
            self.db.q("INSERT INTO compact VALUES(?,?,?,?,?)", *r)

    def leave_out(self, cid, uid, patterns, go=False, on_progress=lambda text: None):
        """The same as Readable.leave_out, and with go also the new ids of backups, as renamed."""
        repo, before = self.job(cid, uid), tree_size(self.path(cid))
        args = ["rewrite", "--tag", "job:" + uid, "--tag", "trash:" + uid, *(x for p in patterns for x in ("--exclude", p.rstrip("/").removesuffix("/***")))]
        repo._run("unlock")
        on_progress("Looking through the backups")
        found, now = collections.OrderedDict(), None
        for line in repo._run(*args, "--dry-run").splitlines():
            if m := re.match(r"snapshot ([0-9a-f]{8,}) of ", line):
                now = m[1]
            elif line.startswith("excluding "):
                found.setdefault(now, []).append(line[len("excluding "):])
        items = {p for l in found.values() for p in l}
        if not go:
            sizes, counted, deadline = collections.Counter(), set(), time.monotonic() + 90
            for n, (snapshot, paths) in enumerate(found.items(), 1):
                if time.monotonic() > deadline:
                    break
                on_progress(f"Measuring {n} of {len(found)}")
                paths = set(paths)
                for node in repo._nodes(snapshot):
                    if node["type"] == "file" and (i := (node["path"], node.get("size"), node.get("mtime"))) not in counted:
                        p = node["path"]
                        while p != "/" and p not in paths:
                            p = os.path.dirname(p)
                        if p != "/":
                            counted.add(i)
                            sizes[p] += node.get("size") or 0
            return {"backups": len(found), "bytes": sum(sizes.values()), "total": len(items), "before_compression": True,
                    "items": [{"path": p, "bytes": sizes[p]} for p in sorted(items, key=lambda p: (-sizes[p], p))[:200]]}
        renamed = {}
        if found:
            # Rewritten backups get new ids, and must keep the time that the server trusts.
            seen, key = self._seen(cid, repo.everything()), lambda s: (s["time"], tuple(s.get("tags") or []))
            old = {key(s): s["id"] for s in repo.everything()}
            times = {k: seen[i] for k, i in old.items()}
            on_progress(f"Cleaning {len(found)} backups")
            repo._run(*args, "--forget")
            new = {key(s): s["id"] for s in repo.everything()}
            self._remember(cid, {i: times[k] for k, i in new.items() if k in times})
            renamed = {old[k]: i for k, i in new.items() if old.get(k, i) != i}
            on_progress("Freeing the space")
            self.prune(cid)
        return {"backups": len(found), "bytes": max(0, before - tree_size(self.path(cid))), "total": len(items), "items": [], "renamed": renamed}

    def convert(self, cid, uid, name, store, on_progress=lambda text: None):
        """Copies a job's normal folders, and its trash can, into compact storage. The folders are left alone. Returns how many
        were copied. Those that are there already are skipped, so this can be repeated."""
        self.ready(cid)
        repo = self.job(cid, uid)
        have = {(k, datetime.datetime.fromtimestamp(_when(s)).strftime(STAMP)): s["id"] for s in repo.everything() for k in ("job:", "trash:") if _tagged(s, k) == uid}
        todo = [("job:", d, os.path.join(store.root, d)) for d in store.snapshots()] + [("trash:", d, store.path("trash_" + d)) for d in store._trash_dates()]
        parent, done = None, 0
        for n, (kind, date, folder) in enumerate(todo, 1):
            if (kind, date) in have:
                parent = have[kind, date] if kind == "job:" else parent
                continue

            def progress(p, n=n):
                free, keep = _room(self.storage)
                if free < keep:
                    raise ResticError(f"Stopped because the backup disk is nearly full. {_gib(free)} is free, and {_gib(keep)} is always left free.")
                on_progress(f"Copying {n} of {len(todo)}" + (f", {min(99, int(100 * p['bytes_done'] / p['bytes_total']))}% done" if p["bytes_total"] and not p["counting"] else ""))
            progress({"bytes_total": 0, "counting": True})
            when = datetime.datetime.strptime(date, STAMP)
            # Adding a name to a file changes its ctime but not its contents.
            summary, warnings = repo.backup(["."], on_progress=progress, cwd=folder, options=[
                *_tags(name, kind, uid), "--time", when.strftime("%Y-%m-%d %H:%M:%S"), "--ignore-ctime", *(["--parent", parent] if parent else [])])
            if warnings:
                repo._run("forget", summary["snapshot_id"])
                raise ResticError(f"The backup from {date} could not be copied completely. " + "\n".join(warnings[:5]))
            self._remember(cid, {summary["snapshot_id"]: when.timestamp()})
            parent = summary["snapshot_id"] if kind == "job:" else parent
            done += 1
        return done

    def missing(self, cid, uid, store):
        """Dates of normal folders, and of their trash can, that have no compact copy."""
        have = {(k, datetime.datetime.fromtimestamp(_when(s)).strftime(STAMP)) for s in self.job(cid, uid).everything() for k in ("job:", "trash:")
                if _tagged(s, k) == uid} if self.exists(cid) else set()
        return [d for k, dates in (("job:", store.snapshots()), ("trash:", store._trash_dates())) for d in dates if (k, d) not in have]
