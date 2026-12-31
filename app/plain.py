"""Plain storage: dated folders of normal files. Unchanged files are hard links."""
import datetime
import os
import re
import shutil
import stat
import subprocess

STAMP = "%Y-%m-%d_%H%M%S"
NAME = re.compile(r"\d{4}-\d\d-\d\d_\d{6}")


class PlainError(Exception):
    pass


class Plain:
    archives = False

    def __init__(self, root):
        self.root = root

    def snapshots(self):
        if not os.path.isdir(self.root):
            return []
        return sorted(n for n in os.listdir(self.root) if NAME.fullmatch(n))

    def backup(self, paths, excludes=(), now=None):
        """Returns (snapshot name, warnings). A failed run never looks like a snapshot."""
        os.makedirs(self.root, mode=0o700, exist_ok=True)
        name = (now or datetime.datetime.now()).strftime(STAMP)
        final = os.path.join(self.root, name)
        if os.path.exists(final):
            raise PlainError(f"{name} already exists")
        partial = os.path.join(self.root, ".partial")
        old = self.snapshots()
        args = ["rsync", "-aHAX", "--numeric-ids", "--relative", "--delete", "--delete-excluded"]
        args += [f"--exclude={e}" for e in excludes]
        if old:
            args.append("--link-dest=" + os.path.abspath(os.path.join(self.root, old[-1])))
        p = subprocess.run([*args, "--", *paths, partial + "/"], capture_output=True, text=True)
        # 23: some files unreadable. 24: files vanished during the copy.
        if p.returncode not in (0, 23, 24):
            raise PlainError(p.stderr.strip() or f"rsync exited with {p.returncode}")
        os.rename(partial, final)
        return name, p.stderr.strip().splitlines() if p.returncode else []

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
