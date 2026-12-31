"""Plain storage: dated folders of normal files. Unchanged files are hard links."""
import datetime
import os
import re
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


class PlainError(Exception):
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
        while chunk := os.read(stream.fileno(), 65536):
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


class Plain:
    archives = False

    def __init__(self, root):
        self.root = root

    def snapshots(self):
        if not os.path.isdir(self.root):
            return []
        return sorted(n for n in os.listdir(self.root) if NAME.fullmatch(n))

    def backup(self, paths, excludes=(), now=None, on_progress=lambda p: None, skip=()):
        """Returns (snapshot name, warnings). A failed run never looks like a snapshot, and leaves nothing behind.

        excludes are patterns. skip is exact folders.
        """
        os.makedirs(self.root, mode=0o700, exist_ok=True)
        name = (now or datetime.datetime.now()).strftime(STAMP)
        final = os.path.join(self.root, name)
        if os.path.exists(final):
            raise PlainError(f"{name} already exists")
        partial = os.path.join(self.root, ".partial")
        old = self.snapshots()
        if os.path.lexists(partial):  # left by a crash or power cut
            shutil.rmtree(partial)
        # rsync only treats a backslash as an escape when the pattern also has a wildcard in it.
        exact = [re.sub(r"([\\*?\[])", r"\\\1", s) if re.search(r"[*?\[]", s) else s for s in skip]
        leave_out = [f"--exclude={e}" for e in [*exact, *excludes]]
        args = ["rsync", "-aHAX", "--numeric-ids", "--relative", "--delete", "--delete-excluded", *leave_out]
        if old:
            args.append("--link-dest=" + os.path.abspath(os.path.join(self.root, old[-1])))
        files, size, new = self._count(args, paths)
        free, keep = _room(self.root)
        if new > free - keep:
            raise PlainError(f"Not enough space on the plain backup disk. This backup needs {_gib(new)} and {_gib(free)} is free. "
                             f"{_gib(keep)} is always left free.")

        def watch(p):
            if _room(self.root)[0] < keep // 2:
                raise PlainError("Stopped because the plain backup disk was nearly full. The unfinished copy was removed.")
            on_progress(p)

        args += ["-ii", "-8", "--info=progress1", "--outbuf=L", "--out-format=%i %l %n"]
        try:
            with tempfile.TemporaryFile() as err:
                with subprocess.Popen([*args, "--", *paths, partial + "/"], stderr=err, stdout=subprocess.PIPE) as p:
                    try:
                        Progress(watch, files, size).read(p.stdout)
                    except BaseException:
                        p.terminate()
                        raise
                err.seek(0)
                errors = err.read().decode(errors="replace").strip()
            # 23: some files unreadable. 24: files vanished during the copy.
            if p.returncode not in (0, 23, 24):
                raise PlainError(errors or f"rsync exited with {p.returncode}")
            os.rename(partial, final)
        except BaseException:
            shutil.rmtree(partial, ignore_errors=True)
            raise
        return name, errors.splitlines() if p.returncode else []

    def _count(self, args, paths):
        """(files, bytes to go through, bytes to copy). A dry run of the same command, so it follows the same rules."""
        p = subprocess.run([*args, "--dry-run", "--stats", "--", *paths, self.root + "/.count/"],
                           capture_output=True, text=True, errors="replace")
        found = [re.search(pattern, p.stdout) for pattern in
                 (r"Number of files:.*?reg: ([\d,]+)", r"Total file size: ([\d,]+)", r"Total transferred file size: ([\d,]+)")]
        return [int(m[1].replace(",", "")) if m else 0 for m in found]

    def path(self, snapshot, path="/"):
        """Resolve a path inside a snapshot, refusing to pass through symlinks."""
        if not NAME.fullmatch(snapshot):
            raise PlainError("Invalid snapshot name")
        full = os.path.join(self.root, snapshot)
        parts = [p for p in path.split("/") if p]
        for i, part in enumerate(parts):
            if part in (".", ".."):
                raise PlainError("Invalid path")
            full = os.path.join(full, part)
            if i < len(parts) - 1 and os.path.islink(full):
                raise PlainError("Path passes through a symbolic link")
        if not os.path.lexists(full):
            raise PlainError("Not found")
        return full

    def ls(self, snapshot, path="/"):
        full = self.path(snapshot, path)
        if os.path.islink(full) or not os.path.isdir(full):
            raise PlainError("Not a folder")
        out = []
        for e in os.scandir(full):
            s = e.stat(follow_symlinks=False)
            kind = ("dir" if stat.S_ISDIR(s.st_mode) else "file" if stat.S_ISREG(s.st_mode)
                    else "symlink" if stat.S_ISLNK(s.st_mode) else "other")
            out.append({"name": e.name, "path": "/" + "/".join([*filter(None, path.split("/")), e.name]),
                        "type": kind, "size": s.st_size, "mtime": s.st_mtime})
        return sorted(out, key=lambda n: (n["type"] != "dir", n["name"].lower()))

    def open_file(self, snapshot, path):
        full = self.path(snapshot, path)
        if not stat.S_ISREG(os.lstat(full).st_mode):
            raise PlainError("Not a regular file")
        return open(full, "rb")

    def restore(self, snapshot, path, target, root=""):
        full = self.path(snapshot, path)
        os.makedirs(target, exist_ok=True)
        # Copy, never link: editing a restored file must not change the backup.
        p = subprocess.run(["rsync", "-aHAX", "--numeric-ids", "--", full + ("/" if path == root else ""), target + "/"],
                           capture_output=True, text=True)
        if p.returncode:
            raise PlainError(p.stderr.strip())

    def delete(self, snapshot):
        shutil.rmtree(self.path(snapshot))
