"""Readable storage, kept on the server: dated folders of normal files. Unchanged files are hard links."""
import datetime
import os
import re
import select
import shutil
import stat
import subprocess
import tempfile
import time

STAMP = "%Y-%m-%d_%H%M%S"
NAME = re.compile(r"\d{4}-\d\d-\d\d_\d{6}")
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
        name = (now or datetime.datetime.now()).strftime(STAMP)
        final = os.path.join(self.root, name)
        if os.path.exists(final):
            raise ReadableError(f"{name} already exists")
        partial = os.path.join(self.root, ".partial")
        old = self.snapshots()
        if os.path.lexists(partial):  # left by a crash or power cut
            shutil.rmtree(partial)
        args = ["rsync", "-aHAX", "--numeric-ids", "--timeout=600"]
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
        if not NAME.fullmatch(snapshot):
            raise ReadableError("Invalid snapshot name")
        full = os.path.join(self.root, snapshot)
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

    def diff(self, old, new):
        """[[path, "replaced" | "new" | "deleted"]] for the files that differ between two snapshots."""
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
        # A name that is not valid text would otherwise stop the whole answer from being sent.
        return [[p.encode("utf-8", "replace").decode(), what] for p, what in out]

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
