"""Every photo in the backups by month, whichever backup it is in and even if it has been deleted since."""
import collections
import datetime
import os
import re
import subprocess
import threading
import time

from . import native

SHOWN = 300
BIGGEST = 120 << 20
PLAIN = {"jpg", "jpeg", "jfif", "png", "webp", "gif", "bmp", "avif"}        # a browser can show these itself
OTHER = {"heic", "heif", "tif", "tiff"}
RAW = {"arw", "cr2", "cr3", "nef", "nrw", "dng", "orf", "rw2", "raf", "pef", "srw"}
MOVIES = {"mp4", "m4v", "mov", "webm"}
ALL = PLAIN | OTHER | RAW | MOVIES
SMALL = re.compile(r"(^|/)(\.[^/]*|[^/]*\.lrdata|thumbs?|thumbnails?|cache|node_modules|site-packages)(/|$)", re.I)  # not someone's photos
DATE = re.compile(r"(?<!\d)((?:19|20)\d\d)([-_.]?)(0[1-9]|1[0-2])\2(0[1-9]|[12]\d|3[01])(?!\d{1,5}(?:\D|$))")


def ending(path):
    return os.path.splitext(path)[1][1:].lower()


def wanted(path):
    return ending(path) in ALL and not SMALL.search(path)


def taken(path, mtime):
    """When it was taken, as well as can be told without opening it: phones and cameras put the date in the name, and
    otherwise the file's own date is nearly always right."""
    if m := DATE.search(path.rsplit("/", 1)[-1]):
        try:
            at = datetime.datetime(int(m[1]), int(m[3]), int(m[4]), 12).timestamp()
            if at < time.time() + 86400:
                # The file's date also has the time of day, if it is about that same day.
                return mtime if mtime and abs(mtime - at) < 86400 else at
        except (ValueError, OverflowError):
            pass
    return mtime


def merge(here, gone, when_deleted):
    """One list of {path, name, snapshot, taken, deleted}, newest first. here and gone are {path: (snapshot, mtime)}."""
    out = [{"path": p, "name": p.rsplit("/", 1)[-1], "snapshot": s, "taken": taken(p, m), "deleted": when_deleted.get(p) if old else None}
           for source, old in ((here, False), (gone, True)) for p, (s, m) in source.items() if wanted(p) and not (old and p in here)]
    for x in out:
        x["taken"] = x["taken"] or x["deleted"] or 0
    return sorted(out, key=lambda x: (-x["taken"], x["path"]))


def month(at):
    return time.strftime("%Y-%m", time.localtime(at)) if at else "unknown"


def months(photos):
    count = collections.Counter(month(p["taken"]) for p in photos)
    return sorted(count.items(), reverse=True)


class Thumbs:
    """Only kept in memory, so nothing out of an encrypted backup is ever written to a disk."""

    def __init__(self, most=96 << 20):
        self.most, self.size, self.kept, self.lock = most, 0, collections.OrderedDict(), threading.Lock()
        self.turn = threading.Semaphore(min(4, os.cpu_count() or 1))

    def get(self, key, name, side, read):
        """read() gives the file in parts. Returns a JPEG, or None if there is no way to show it."""
        with self.lock:
            if key in self.kept:
                self.kept.move_to_end(key)
                return self.kept[key]
        with self.turn:
            picture = self._make(name, side, read)
        with self.lock:
            if picture and len(picture) < self.most / 8 and key not in self.kept:
                self.kept[key] = picture
                self.size += len(picture)
                while self.size > self.most:
                    self.size -= len(self.kept.popitem(last=False)[1])
        return picture

    def _make(self, name, side, read):
        data = bytearray()
        for part in read():
            data += part
            if len(data) > BIGGEST:
                return None
        try:
            p = subprocess.run(native.python("thumb", str(side), "raw" if ending(name) in RAW else "plain"),
                               input=data, capture_output=True, timeout=40, env={k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP") if k in os.environ}, cwd=None if native.ON else "/")
        except subprocess.TimeoutExpired:
            return None
        return p.stdout if p.returncode == 0 and p.stdout[:2] == b"\xff\xd8" else None
