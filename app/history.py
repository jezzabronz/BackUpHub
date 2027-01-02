"""Which files changed between backups, and which versions of a file are kept. Works for either kind of storage."""
import collections
import concurrent.futures
import threading

SHOWN = 500


def pairs(snapshots, since):
    """[(older, newer)] neighbours to compare, newest first. Only backups of the same job and folders are compared."""
    groups = collections.defaultdict(list)
    for s in sorted(snapshots, key=lambda s: s["time"], reverse=True):
        groups[s["name"], tuple(s["paths"])].append(s)
    found = [(old, new) for g in groups.values() for new, old in zip(g, g[1:]) if new["time"] >= since]
    return sorted(found, key=lambda p: p[1]["time"], reverse=True)


def folder(changes, path, new_files, search=""):
    """One folder of the changed files. changes is {path: details}. With search, matches from every folder below it."""
    top, folders, files, search = path.rstrip("/") + "/", {}, [], search.lower()
    for p, c in changes.items():
        if not p.startswith(top) or (c["what"] == "new" and not new_files):
            continue
        name, inside, _ = p[len(top):].partition("/")
        if search:
            if search in p[len(top):].lower():
                files.append({"name": p[len(top):], "path": p, **c})
        elif inside:
            f = folders.setdefault(name, {"name": name, "path": top + name, "count": 0, "time": 0})
            f["count"] += 1
            f["time"] = max(f["time"], c["time"])
        else:
            files.append({"name": name, "path": p, **c})
    newest = lambda n: (-n["time"], n["name"].lower())
    return {"folders": sorted(folders.values(), key=newest), "files": sorted(files, key=newest)[:SHOWN], "more": max(0, len(files) - SHOWN)}


def distinct(snapshots, found):
    """Versions of one file, newest first. Backups that hold the same version are counted together."""
    out = []
    for s in sorted((s for s in snapshots if s["id"] in found), key=lambda s: s["time"], reverse=True):
        v = found[s["id"]]
        if out and (out[-1]["size"], out[-1]["mtime"]) == (v["size"], v["mtime"]):
            out[-1]["first"] = s["time"]
            out[-1]["backups"] += 1
        else:
            out.append({"snapshot": s["id"], "last": s["time"], "first": s["time"], "backups": 1, **v})
    return out


def trash_folder(gone, path):
    """One folder of {path: (time, snapshot)}, in the same form as Readable.trash."""
    top, folders, files = path.rstrip("/") + "/", {}, []
    for p, (when, snapshot) in gone.items():
        if p.startswith(top):
            name, inside, _ = p[len(top):].partition("/")
            n = {"name": name, "path": top + name, "deleted": when, "size": None, "mtime": None}
            if not inside:
                files.append({**n, "type": "file", "snapshot": snapshot})
            elif name not in folders or folders[name]["deleted"] < when:
                folders[name] = {**n, "type": "dir", "snapshot": None}
    return sorted(folders.values(), key=lambda n: n["name"].lower()) + sorted(files, key=lambda n: (-n["deleted"], n["name"].lower()))


def found(names, gone, words):
    """Files whose path has all of these words in it. names is {path: snapshot} of files that are still there, and gone is
    {path: (when it was deleted, last snapshot that has it)}."""
    words = [w.lower() for w in words]
    hits = []
    for source in (names, gone):
        for path, at in source.items():
            low = path.lower()
            if all(w in low for w in words) and not (source is gone and path in names):
                when, snapshot = at if source is gone else (None, at)
                name = path.rsplit("/", 1)[-1]
                hits.append({"path": path, "name": name, "snapshot": snapshot, "deleted": when, "close": not all(w in name.lower() for w in words)})
    hits.sort(key=lambda h: (h.pop("close"), h["deleted"] is not None, h["path"].lower()))
    return {"files": hits[:SHOWN], "more": max(0, len(hits) - SHOWN)}


class Names:
    """Remembers what is in the newest backups, so that the second search is quick."""

    def __init__(self, keep=4):
        self.keep, self.known, self.lock = keep, collections.OrderedDict(), threading.Lock()

    def of(self, engine, src, snapshot):
        with self.lock:  # two searches at once must not read the same listing twice
            if (src, snapshot) not in self.known:
                self.known[src, snapshot] = engine.names(snapshot)
                while len(self.known) > self.keep:
                    self.known.popitem(last=False)
            self.known.move_to_end((src, snapshot))
            return self.known[src, snapshot]


class Differ:
    """Remembers comparisons, because two finished backups never change."""

    def __init__(self, keep=300):
        self.keep, self.known, self.lock = keep, collections.OrderedDict(), threading.Lock()

    def _diff(self, engine, src, old, new):
        key = (src, old, new)
        with self.lock:
            if key in self.known:
                self.known.move_to_end(key)
                return self.known[key]
        result = engine.diff(old, new)
        with self.lock:
            self.known[key] = result
            while len(self.known) > self.keep:
                self.known.popitem(last=False)
        return result

    def deleted(self, engine, src, snapshots, show_path):
        """{path: (when it was found missing, last backup that has it)} for files that are still gone."""
        todo, latest = pairs(snapshots, 0), {}
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            results = list(pool.map(lambda p: self._diff(engine, src, p[0]["id"], p[1]["id"]), todo))
        for (old, new), result in zip(todo, results):  # newest first, so the first mention of a path is how things are now
            for path, what in result:
                latest.setdefault(show_path(path), (what, new["time"], old["id"]))
        return {p: (when, snapshot) for p, (what, when, snapshot) in latest.items() if what == "deleted"}

    def changes(self, engine, src, snapshots, since, show_path):
        """({path: {what, time, times}}, backups compared). what and time are from the latest change."""
        todo, out = pairs(snapshots, since), {}
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            results = list(pool.map(lambda p: self._diff(engine, src, p[0]["id"], p[1]["id"]), todo))
        for (_, new), result in zip(todo, results):
            for path, what in result:
                c = out.setdefault(show_path(path), {"what": what, "time": new["time"], "times": 0})
                c["times"] += 1
        return out, len(todo)
