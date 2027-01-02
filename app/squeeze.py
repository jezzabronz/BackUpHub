"""Saves space in normal folders with what the disk itself can do. Files stay normal files with their own dates and owners.

Identical data is shared on Btrfs and XFS, and new files are compressed on Btrfs. Ordinary disks such as ext4 can do neither.
"""
import collections
import errno
import os
import stat
import struct

try:
    import fcntl
except ImportError:  # Windows, which is never a server
    fcntl = None

FIDEDUPERANGE = 0xC0189436
SMALLEST, STEP = 64 << 10, 16 << 20
_able = {}  # {disk: whether it can}
CANNOT = (errno.EOPNOTSUPP, errno.ENOTTY, errno.EINVAL, errno.EXDEV, errno.ENOSYS, errno.EPERM)


def compress(folder):
    """Has Btrfs compress what is written to this folder from now on. Returns whether it could."""
    try:
        os.setxattr(folder, "btrfs.compression", b"zstd")
        return True
    except OSError:
        return False


def share(a, b, size):
    """Makes two files with the same contents use the same space. The disk compares them itself, so a difference is never
    lost. Returns the bytes shared, or None if this disk cannot do it."""
    done = 0
    with open(a, "rb") as x, open(b, "rb") as y:
        while done < size:
            request = bytearray(struct.pack("=QQHHI", done, min(STEP, size - done), 1, 0, 0) + struct.pack("=qQQiI", y.fileno(), done, 0, 0, 0))
            try:
                fcntl.ioctl(x, FIDEDUPERANGE, request)
            except OSError as e:
                if e.errno in CANNOT:
                    return done or None
                raise
            _, _, shared, status, _ = struct.unpack("=qQQiI", request[24:])
            if status < 0:
                return done or (None if -status in CANNOT else 0)
            if status or not shared:  # they differ
                return done
            done += shared
    return done


def able(folder):
    """Whether the disk that holds this folder can share data."""
    disk = os.stat(folder).st_dev
    if disk not in _able:
        _able[disk] = _try(folder)
    return _able[disk]


def _try(folder):
    """Shares two small files."""
    paths = [os.path.join(folder, f".share-{n}") for n in "ab"]
    try:
        for p in paths:
            with open(p, "wb") as f:
                f.write(b"backuphub" * 16384)
                f.flush()
                os.fsync(f.fileno())
        return bool(share(*paths, 9 * 16384))
    except OSError:
        return False
    finally:
        for p in paths:
            if os.path.exists(p):
                os.unlink(p)


def _sample(path, size):
    with open(path, "rb") as f:
        f.seek(size // 2)
        return f.read(4096)


def twins(new, old, stop=lambda: False):
    """Shares the files that are new in a backup with any of the same contents in it or in the one before. Returns the bytes
    shared, or None if this disk cannot do it."""
    groups, seen = collections.defaultdict(lambda: ([], [])), set()
    for top, fresh in ((old, False), (new, True)):
        for folder, _, files in os.walk(top) if top else ():
            for name in files:
                path = os.path.join(folder, name)
                s = os.lstat(path)
                if stat.S_ISREG(s.st_mode) and s.st_size >= SMALLEST and s.st_ino not in seen:
                    seen.add(s.st_ino)
                    groups[s.st_size][fresh].append(path)
    total = 0
    for size, (known, fresh) in groups.items():
        if not fresh or len(known) + len(fresh) < 2:
            continue
        by = collections.defaultdict(list)
        for path in known:
            by[_sample(path, size)].append(path)
        for path in fresh:
            if stop():
                return total
            same = by[_sample(path, size)]
            for other in same:
                shared = share(other, path, size)
                if shared is None:
                    return None
                total += shared
                if shared == size:
                    break
            else:
                same.append(path)
    return total
