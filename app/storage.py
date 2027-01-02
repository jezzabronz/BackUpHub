"""Where a server keeps its backups. Chosen in the browser, and marked, so that a missing disk is noticed instead of the
backups going to whatever is underneath it."""
import json
import os
import re
import secrets

from . import native
from .places import _mounts, below

MARK = ".backuphub-storage"


class StorageError(Exception):
    pass


def _mark(path):
    try:
        with open(os.path.join(path, MARK)) as f:
            return json.load(f)["id"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def holds_backups(path):
    try:
        return any(n == "readable" or (re.fullmatch("c[0-9a-f]{12}(-compact)?", n) and os.path.isfile(os.path.join(path, n, "config"))) for n in os.listdir(path))
    except OSError:
        return False


class Place:
    def __init__(self, db, data, default, targets, given=""):
        """default is the folder from docker-compose.yml, and given is what its owner calls it."""
        self.db, self.data, self.default, self.targets, self.given = db, data, default, targets, given
        self.active = None  # the folder this process works with. A new choice takes effect after a restart

    @property
    def saved(self):
        return self.db.get("storage")

    @property
    def path(self):
        # A folder that does not exist, until one is chosen.
        return self.saved["path"] if self.saved else os.path.join(self.data, "not-chosen")

    def ok(self):
        return bool(self.saved) and self.active in (None, self.saved["path"]) and _mark(self.saved["path"]) == self.saved["id"]

    def problem(self):
        if not self.saved:
            return "No disk has been chosen for the backups yet"
        if self.active not in (None, self.saved["path"]):
            return "Starting again with the new disk"
        return None if self.ok() else f"The backup disk is missing, or is not the one that was chosen ({self.shown(self.saved['path'])}). Connect it, then restart BackUpHub"

    def shown(self, path):
        rest = below(path, self.default)
        if rest is not None:
            return (self.given or "Storage folder beside docker-compose.yml") + rest
        return below(path, self.targets) or path

    def adopt(self, sure):
        """For servers set up before the choice was made in the browser. Unless it is sure, the old backups must be there."""
        if self.saved or not os.path.isdir(self.default):
            return
        if sure or (self.db.q("SELECT 1 FROM clients LIMIT 1") and holds_backups(self.default)):
            self._use(self.default)

    def _disks(self):
        if not os.path.exists("/proc/self/mountinfo"):
            return [self.default]
        with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as f:
            points = {point for _, _, point in _mounts(f.read()) if (below(point, self.targets) or "").count("/") >= 2}
        return [self.default, *sorted(points)]

    def options(self):
        out, seen = [], set()
        for path in self._disks():
            try:
                (total, free), device = native.space(path), os.stat(path).st_dev
            except OSError:
                continue
            if path != self.default and (os.statvfs(path).f_flag & os.ST_RDONLY or not total or device in seen):
                continue
            seen.add(device)
            out.append({"id": path, "name": self.shown(path), "total": total, "free": free,
                        "system": device == os.stat(self.data).st_dev, "folder": path != self.default,
                        "found": holds_backups(path) or holds_backups(os.path.join(path, "backuphub"))})
        return out

    def choose(self, disk, folder):
        if disk not in [o["id"] for o in self.options()]:
            raise StorageError("Choose one of the disks")
        parts = [p for p in folder.split("/") if p] if disk != self.default else []
        if "\0" in folder or {".", ".."} & set(parts):
            raise StorageError("Invalid folder")
        path, top = os.path.realpath(os.path.join(disk, *parts)), os.path.realpath(disk)
        if below(path, top) is None:
            raise StorageError("That folder leads outside the disk")
        known = bool(self.db.q("SELECT 1 FROM clients LIMIT 1"))
        if known and self.ok():
            raise StorageError("This server already has backups there, so it cannot be changed")
        if known and not holds_backups(path):
            raise StorageError("This server's existing backups are not in that folder")
        try:
            os.makedirs(path, exist_ok=True)
            if set(os.listdir(path)) - {"lost+found"} and not (_mark(path) or holds_backups(path)):
                raise StorageError("That folder already has other files in it. Choose a new or empty one")
            self._use(path)
        except OSError as e:
            raise StorageError(f"That folder cannot be used: {e.strerror}") from None

    def _use(self, path):
        a, b = (os.path.join(path, f".backuphub-test-{secrets.token_hex(4)}{n}") for n in "ab")
        try:
            with open(a, "w"):
                pass
            try:
                os.link(a, b)
            except OSError:
                raise StorageError("This disk's filesystem cannot hold dated backups. Use one such as ext4, Btrfs, XFS or ZFS") from None
        finally:
            for f in (a, b):
                if os.path.exists(f):
                    os.remove(f)
        mark = _mark(path)
        if not mark:
            mark = secrets.token_hex(8)
            with open(os.path.join(path, MARK), "w") as f:
                json.dump({"id": mark, "about": "Marks the folder where BackUpHub keeps its backups. Do not delete this file."}, f)
        self.db.set("storage", {"path": path, "id": mark})
