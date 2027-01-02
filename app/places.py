"""Finds where one of our own folders shows up inside the machine being backed up.

Our data folder is mounted at /data, but it is also part of the machine's disk, which we see at /host. Its
cache changes during every backup and is not worth keeping, so backups need to know its path under /host.
"""
import os
import re

from . import native


def below(path, folder):
    """What follows folder in path, or None if path is not in it."""
    folder = folder.rstrip("/")
    return path[len(folder):] if path == folder or path.startswith(folder + "/") else None


def _mounts(text):
    """[(device, folder within that filesystem, mount point)]"""
    def decode(s):
        return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), s)
    return [(f[2], decode(f[3]), decode(f[4])) for f in map(str.split, text.splitlines()) if len(f) > 4]


def _locate(path, mounts):
    """(device, path within that filesystem)"""
    device, root, point = max((m for m in mounts if below(path, m[2]) is not None), key=lambda m: len(m[2]))
    return device, root.rstrip("/") + below(path, point)


def candidates(host, folder, mountinfo):
    """Paths below host that should be this folder, worked out from the mount table alone."""
    mounts = _mounts(mountinfo)
    device, inner = _locate(folder, mounts)
    views = [(*_locate(host, mounts), host)] + [m for m in mounts if below(m[2], host) is not None]
    return sorted({point.rstrip("/") + below(inner, root) for dev, root, point in views
                   if dev == device and below(inner, root) is not None})


def seen_under(host, folder):
    if not os.path.isdir(folder):
        return []
    if native.ON or not os.path.exists("/proc/self/mountinfo"):
        return [os.path.realpath(folder)]
    with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as f:
        found = candidates(os.path.realpath(host), os.path.realpath(folder), f.read())
    # Another disk may be mounted over the top, so check it really is the same folder.
    return [p for p in found if os.path.exists(p) and os.path.samefile(p, folder)]
