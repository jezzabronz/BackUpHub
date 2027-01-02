"""Readable storage, kept on the server: dated folders of normal files. Unchanged files are hard links."""
import collections
import contextlib
import datetime
import errno
import os
import re
import select
import shutil
import stat
import subprocess
import tempfile
import time

from . import leaveout, photos, squeeze

STAMP = "%Y-%m-%d_%H%M%S"
NAME = re.compile(r"\d{4}-\d\d-\d\d_\d{6}")
# Deleted files are kept in Trash/DATE, where DATE is the first backup without them. In ids this is trash_DATE.
TRASH, IN_TRASH = "Trash", "trash_"
# rsync output: "ITEMIZED LENGTH PATH" for each item, and "  BYTES  PERCENT ..." while a file is being copied.
ITEM = re.compile(r"(\S{2}).{9} (\d+) (.*)")
COPIED = re.compile(r"\s+([\d,]+)\s+\d+%")


class ReadableError(Exception):
    pass


def _room(path):
    """(bytes free, bytes that must stay free so the machine keeps working)"""
    fs = os.statvfs(path)
    return fs.f_bavail * fs.f_frsize, min(20 << 30, fs.f_blocks * fs.f_frsize // 20)


def _gib(n):
    return f"{n / (1 << 30):.1f} GiB"


class Progress:
    """Follows rsync's output. Unchanged files are counted too, so the bar shows how much has been gone through."""

    def __init__(self, send, files, size):
        self.send, self.files, self.size = send, files, size
        self.files_done = self.bytes_done = self.copying = self.copied = 0
        self.current, self.started, self.sent = "", time.monotonic(), 0
        self.publish()

    def read(self, stream):
        rest = b""
        while True:
            # The timeout means the latest file is shown even while rsync has nothing new to say.
            if select.select([stream], [], [], 0.5)[0]:
                chunk = os.read(stream.fileno(), 65536)
                if not chunk:
                    return
                *lines, rest = re.split(rb"[\r\n]", rest + chunk)
                for line in lines:
                    self.line(line.decode(errors="replace"))
            if time.monotonic() - self.sent > 0.4:
                self.publish()

    def line(self, line):
        if m := COPIED.match(line):
            self.copied = int(m[1].replace(",", ""))
        elif (m := ITEM.fullmatch(line)) and m[1][1] == "f":
            length = int(m[2])
            self.files_done += 1
            if m[1][0] == ">":
                # A copy is announced when it starts, so it only counts in full once the next one starts.
                self.bytes_done += self.copying
                self.copying, self.copied, self.current = length, 0, "/" + m[3].lstrip("/")
            else:
                self.bytes_done += length

    def publish(self):
        self.sent = time.monotonic()
        done, taken = min(self.bytes_done + self.copied, self.size), self.sent - self.started
        left = round(taken * (self.size - done) / done) if done and taken > 5 else None
        self.send({"counting": False, "bytes_done": done, "bytes_total": self.size, "files_done": min(self.files_done, self.files),
                   "files_total": self.files, "seconds_left": left, "current": [self.current] if self.current else []})


class Readable:
    archives = ("tar",)
    prefixed = False  # paths are the machine's own, without /host in front

    def __init__(self, root, left=lambda: None):
        """left() is how many more bytes the quota allows, or None without one."""
        self.root, self.left = root, left

    def check_quota(self, need):
        left = self.left()
        if left is not None and (need > left or not left):
            raise ReadableError(f"The backup quota is full. This backup needs {_gib(need)} and {_gib(left)} of the quota is left. "
                                "Ask whoever runs the backup server for a bigger quota.")

    def snapshots(self):
        if not os.path.isdir(self.root):
            return []
        return sorted(n for n in os.listdir(self.root) if NAME.fullmatch(n))

    def backup(self, source, now=None, on_progress=lambda p: None):
        """source is rsync's arguments for where to copy from. Returns (snapshot name, warnings).

        A failed run never looks like a snapshot, and leaves nothing behind.
        """
        os.makedirs(self.root, exist_ok=True)
        squeeze.compress(self.root)
        name = (now or datetime.datetime.now()).strftime(STAMP)
        final = os.path.join(self.root, name)
        if os.path.exists(final):
            raise ReadableError(f"{name} already exists")
        partial = os.path.join(self.root, ".partial")
        old = self.snapshots()
        if os.path.lexists(partial):  # left by a crash or power cut
            shutil.rmtree(partial)
        # Without the filters, rsync takes away the setting that has Btrfs compress a folder, because the original lacks it.
        args = ["rsync", "-aHAX", "--numeric-ids", "--timeout=600", "--filter=-x system.*", "--filter=-x btrfs.*"]
        if old:
            args.append("--link-dest=" + os.path.abspath(os.path.join(self.root, old[-1])))
        files, size, new = self._count(args, source)
        self.check_quota(new)
        free, keep = _room(self.root)
        if new > free - keep:
            raise ReadableError(f"Not enough space on the server's backup disk. This backup needs {_gib(new)} and {_gib(free)} is free. "
                             f"{_gib(keep)} is always left free.")

        def watch(p):
            if _room(self.root)[0] < keep // 2:
                raise ReadableError("Stopped because the server's backup disk was nearly full. The unfinished copy was removed.")
            on_progress(p)

        args += ["-ii", "-8", "--info=progress1", "--outbuf=L", "--out-format=%i %l %n"]
        try:
            with tempfile.TemporaryFile() as err:
                with subprocess.Popen([*args, *source, partial + "/"], stderr=err, stdout=subprocess.PIPE) as p:
                    try:
                        Progress(watch, files, size).read(p.stdout)
                    except BaseException:
                        p.terminate()
                        raise
                err.seek(0)
                errors = err.read().decode(errors="replace").strip()
            # 23: some files unreadable. 24: files vanished during the copy.
            if p.returncode not in (0, 23, 24):
                raise ReadableError(errors or f"rsync exited with {p.returncode}")
            os.rename(partial, final)
        except BaseException:
            shutil.rmtree(partial, ignore_errors=True)
            raise
        return name, errors.splitlines() if p.returncode else []

    def _count(self, args, source):
        """(files, bytes to go through, bytes to copy). A dry run of the same command, so it follows the same rules."""
        p = subprocess.run([*args, "--dry-run", "--stats", *source, self.root + "/.count/"],
                           capture_output=True, text=True, errors="replace")
        if p.returncode not in (0, 23, 24):
            raise ReadableError(p.stderr.strip() or f"rsync exited with {p.returncode}")
        found = [re.search(pattern, p.stdout) for pattern in
                 (r"Number of files:.*?reg: ([\d,]+)", r"Total file size: ([\d,]+)", r"Total transferred file size: ([\d,]+)")]
        return [int(m[1].replace(",", "")) if m else 0 for m in found]

    def path(self, snapshot, path="/"):
        """Resolve a path inside a snapshot, refusing to pass through symlinks."""
        date = snapshot.removeprefix(IN_TRASH)
        if not NAME.fullmatch(date):
            raise ReadableError("Invalid snapshot name")
        full = os.path.join(self.root, *([date] if date == snapshot else [TRASH, date]))
        parts = [p for p in path.split("/") if p]
        for i, part in enumerate(parts):
            if part in (".", ".."):
                raise ReadableError("Invalid path")
            full = os.path.join(full, part)
            if i < len(parts) - 1 and os.path.islink(full):
                raise ReadableError("Path passes through a symbolic link")
        if not os.path.lexists(full):
            raise ReadableError("Not found")
        return full

    def ls(self, snapshot, path="/"):
        full = self.path(snapshot, path)
        if os.path.islink(full) or not os.path.isdir(full):
            raise ReadableError("Not a folder")
        out = []
        for e in os.scandir(full):
            s = e.stat(follow_symlinks=False)
            kind = ("dir" if stat.S_ISDIR(s.st_mode) else "file" if stat.S_ISREG(s.st_mode)
                    else "symlink" if stat.S_ISLNK(s.st_mode) else "other")
            out.append({"name": e.name, "path": "/" + "/".join([*filter(None, path.split("/")), e.name]),
                        "type": kind, "size": s.st_size, "mtime": s.st_mtime})
        return sorted(out, key=lambda n: (n["type"] != "dir", n["name"].lower()))

    def names(self, snapshot):
        """[(path, when it was changed)] of every file in a snapshot. Only photos have the time, because it is slow to get."""
        top, out = self.path(snapshot), []
        for folder, folders, files in os.walk(top):
            here = folder[len(top):]
            for f in files + [d for d in folders if os.path.islink(os.path.join(folder, d))]:
                shown, at = f"{here}/{f}".encode("utf-8", "replace").decode(), 0
                if photos.wanted(shown):
                    with contextlib.suppress(OSError):
                        at = os.lstat(os.path.join(folder, f)).st_mtime
                out.append((shown, at))
        return out

    def diff(self, old, new):
        """[[path, "replaced" | "new" | "deleted"]] for the files that differ between two snapshots."""
        # A name that is not valid text would otherwise stop the whole answer from being sent.
        return [[p.encode("utf-8", "replace").decode(), what] for p, what in self._diff(old, new)]

    def _diff(self, old, new):
        out = []

        def entries(folder):
            return {e.name: e for e in os.scandir(folder)} if folder else {}

        def walk(a, b, path):
            before, after = entries(a), entries(b)
            for name in sorted(before.keys() | after.keys()):
                x, y = before.get(name), after.get(name)
                xdir, ydir = (bool(e and e.is_dir(follow_symlinks=False)) for e in (x, y))
                here = f"{path}/{name}"
                if xdir or ydir:
                    walk(x.path if xdir else None, y.path if ydir else None, here)
                    x, y = None if xdir else x, None if ydir else y
                if x and y:
                    s, t = x.stat(follow_symlinks=False), y.stat(follow_symlinks=False)
                    # Unchanged files are the same file on the disk. Otherwise ignore changes to only the owner or permissions.
                    if s.st_ino != t.st_ino and (s.st_size, s.st_mtime_ns, stat.S_IFMT(s.st_mode)) != (t.st_size, t.st_mtime_ns, stat.S_IFMT(t.st_mode)):
                        out.append([here, "replaced"])
                elif x or y:
                    out.append([here, "deleted" if x else "new"])
        walk(self.path(old), self.path(new), "")
        return out

    def _trash_dates(self):
        top = os.path.join(self.root, TRASH)
        return sorted((n for n in os.listdir(top) if NAME.fullmatch(n)), reverse=True) if os.path.isdir(top) else []

    def collect_trash(self):
        """Puts files that disappeared between one backup and the next in the trash can. These are more names for the
        same files, so they only take space once the last backup that holds them is removed."""
        top, done = os.path.join(self.root, TRASH), ""
        mark = os.path.join(top, ".collected")
        if os.path.exists(mark):
            with open(mark) as f:
                done = f.read().strip()
        names = self.snapshots()
        for old, new in zip(names, names[1:]):
            if new <= done:
                continue
            os.makedirs(top, mode=0o755, exist_ok=True)
            partial = os.path.join(top, ".partial")
            shutil.rmtree(partial, ignore_errors=True)
            gone = [p.lstrip("/") for p, what in self._diff(old, new) if what == "deleted"]
            for path in gone:
                self._keep(os.path.join(self.root, old), partial, path)
            if gone:
                shutil.rmtree(os.path.join(top, new), ignore_errors=True)
                os.rename(partial, os.path.join(top, new))
            with open(mark + ".new", "w") as f:
                f.write(new)
            os.replace(mark + ".new", mark)

    @staticmethod
    def _keep(source, target, path):
        here = ""
        for part in ["", *os.path.dirname(path).split("/")]:
            here = os.path.join(here, part)
            made = os.path.join(target, here)
            if not os.path.isdir(made):
                os.mkdir(made)
                s = os.stat(os.path.join(source, here))
                os.chown(made, s.st_uid, s.st_gid)
                shutil.copystat(os.path.join(source, here), made)
        a, b = os.path.join(source, path), os.path.join(target, path)
        try:
            os.link(a, b, follow_symlinks=False)
        except OSError as e:
            if e.errno != errno.EMLINK:  # one file can only have so many names
                raise
            shutil.copy2(a, b, follow_symlinks=False)

    def trash(self, path="/"):
        """One folder of the trash can, with everything that was ever deleted from it."""
        folders, files = {}, []
        for date in self._trash_dates():
            try:
                found = self.ls(IN_TRASH + date, path)
            except ReadableError:
                continue  # nothing was deleted from this folder then
            when = datetime.datetime.strptime(date, STAMP).timestamp()
            for n in found:
                n = {**n, "deleted": when, "snapshot": IN_TRASH + date}
                if n["type"] != "dir":
                    files.append(n)
                elif n["name"] in folders:
                    folders[n["name"]]["snapshot"] = None  # deleted in parts, so there is no single copy to restore
                else:
                    folders[n["name"]] = n
        return sorted(folders.values(), key=lambda n: n["name"].lower()) + sorted(files, key=lambda n: (-n["deleted"], n["name"].lower()))

    def binned_names(self):
        """{path: (when it was deleted, snapshot)} for everything in the trash can"""
        out = {}
        for date in self._trash_dates():
            when = datetime.datetime.strptime(date, STAMP).timestamp()
            for p, _ in self.names(IN_TRASH + date):
                out.setdefault(p, (when, IN_TRASH + date))
        return out

    def times(self):
        return {n: datetime.datetime.strptime(n, STAMP) for n in self.snapshots()}

    def old_trash(self, longest):
        times = self.times()
        return [d for d in self._trash_dates() if times and max(times.values()) - datetime.datetime.strptime(d, STAMP) > longest]

    def remove(self, names):
        """Deletes backups for good, or dates in the trash can with trash_ in front."""
        for name in names:
            full = self.path(name)
            if name == (self.snapshots() or [None])[-1]:
                raise ReadableError("The newest backup is never deleted")
            # Renamed first, so that a half-deleted backup can never be mistaken for a whole one.
            doomed = os.path.join(self.root, ".removing")
            shutil.rmtree(doomed, ignore_errors=True)
            os.rename(full, doomed)
            shutil.rmtree(doomed)

    def leave_out(self, patterns, go=False, on_progress=lambda text: None):
        """Finds what these patterns match in every backup and in the trash can, and with go deletes it for good."""
        match, links, items, bytes_by_item, backups = leaveout.matcher(patterns), {}, {}, collections.Counter(), 0
        tops = [(n, os.path.join(self.root, n)) for n in self.snapshots()] + [(IN_TRASH + d, os.path.join(self.root, TRASH, d)) for d in self._trash_dates()]

        def take(path, item):
            s = os.lstat(path)
            left, _, _ = links.get(s.st_ino, (s.st_nlink, 0, ""))
            links[s.st_ino] = (left - 1, s.st_blocks * 512, item)
            if go:
                os.unlink(path)

        for n, (shown, top) in enumerate(tops, 1):
            on_progress(f"{'Cleaning' if go else 'Looking in'} {n} of {len(tops)}")
            found, folders = False, [""]
            while folders:
                here = folders.pop()
                with os.scandir(top + here) as it:
                    entries = list(it)
                before = os.stat(top + here) if go else None
                changed = False
                for e in entries:
                    path, folder = f"{here}/{e.name}", e.is_dir(follow_symlinks=False)
                    if not match(path, folder):
                        if folder:
                            folders.append(path)
                        continue
                    found = changed = True
                    items[path] = items.get(path, 0) + 1
                    if folder:
                        for d, _, files in os.walk(e.path):
                            for f in files:
                                take(os.path.join(d, f), path)
                        if go:
                            # Links to folders are not followed, so nothing outside the backup can be reached.
                            shutil.rmtree(e.path)
                    else:
                        take(e.path, path)
                if changed and go:
                    os.utime(top + here, ns=(before.st_atime_ns, before.st_mtime_ns))
            backups += found
        for left, size, item in links.values():
            if left <= 0:  # no other name for it is kept anywhere
                bytes_by_item[item] += size
        return {"backups": backups, "bytes": sum(bytes_by_item.values()), "total": len(items),
                "items": [{"path": p.encode("utf-8", "replace").decode(), "bytes": bytes_by_item[p]} for p in sorted(items, key=lambda p: (-bytes_by_item[p], p))[:200]]}

    def squeeze(self, stop=lambda: False):
        """Shares identical data on a disk that can. Each backup is only looked at once."""
        names, mark = self.snapshots(), os.path.join(self.root, ".shared")
        done = ""
        if os.path.exists(mark):
            with open(mark) as f:
                done = f.read().strip()
        if not names or names[-1] <= done or not squeeze.able(os.path.dirname(self.root)):
            return False
        for i, name in enumerate(names):
            if name <= done:
                continue
            if squeeze.twins(self.path(name), self.path(names[i - 1]) if i else None, stop) is None:
                return False
            if stop():
                return True
            with open(mark + ".new", "w") as f:
                f.write(name)
            os.replace(mark + ".new", mark)
        return True

    def versions(self, path):
        """{snapshot: {size, mtime}} for every snapshot that holds this file."""
        out = {}
        for snapshot in self.snapshots():
            try:
                s = os.lstat(self.path(snapshot, path))
            except (ReadableError, OSError):
                continue
            if stat.S_ISREG(s.st_mode):
                out[snapshot] = {"size": s.st_size, "mtime": s.st_mtime}
        return out

    def open_file(self, snapshot, path):
        full = self.path(snapshot, path)
        if not stat.S_ISREG(os.lstat(full).st_mode):
            raise ReadableError("Not a regular file")
        return open(full, "rb")

    def open_archive(self, snapshot, path, kind="tar", root=""):
        full = self.path(snapshot, path)
        top = path.strip("/") == ""
        where, what = (full, ".") if top else (os.path.dirname(full), "./" + os.path.basename(full))
        return subprocess.Popen(["tar", "-c", "--numeric-owner", "--xattrs", "--acls", "-C", where, "--", what],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def restore(self, snapshot, path, target, root=""):
        full = self.path(snapshot, path)
        os.makedirs(target, exist_ok=True)
        # Copy, never link: editing a restored file must not change the backup.
        p = subprocess.run(["rsync", "-aHAX", "--numeric-ids", "--", full + ("/" if path.strip("/") == "" else ""), target + "/"],
                           capture_output=True, text=True)
        if p.returncode:
            raise ReadableError(p.stderr.strip())

    def listing(self):
        """Snapshots, newest first, in the form the web page uses."""
        return [{"id": n, "time": datetime.datetime.strptime(n, STAMP).timestamp(), "name": "", "paths": [], "status": "ok"}
                for n in reversed(self.snapshots())]
