"""For running straight on Windows or a Mac, without Docker. Everywhere else in BackUpHub, and in the backups, a path on
Windows looks like /C/Users/me. Only what touches the disk uses C:\\Users\\me."""
import os
import re
import shutil
import sys

ON = os.environ.get("HUB_NATIVE") == "1"
WINDOWS = os.name == "nt"


def real(path):
    """Raises ValueError if it cannot be a path on this machine."""
    if not WINDOWS or re.match(r"[A-Za-z]:[\\/]", path):
        return path
    m = re.fullmatch(r"/([A-Za-z])(/.*)?", path, re.S)
    if not m or re.search(r'[<>:"|?*\\]', m[2] or ""):
        raise ValueError("Invalid path")
    return f"{m[1].upper()}:\\" + (m[2] or "").strip("/").replace("/", "\\")


def shown(path):
    """Also used for the backups of a Windows machine, wherever they are being looked at."""
    m = re.match(r"([A-Za-z]):(?:[\\/]|$)", path)
    return f"/{m[1].upper()}/{path[3:]}".replace("\\", "/").rstrip("/") if m else path


def pattern(text):
    """A "Leave out" pattern, for restic"""
    m = WINDOWS and re.match(r"/([A-Za-z])/(.*)", text, re.S)
    return f"{m[1].upper()}:\\" + m[2].replace("/", "\\") if m else text


def drives():
    return [d[0].upper() for d in os.listdrives() if os.path.isdir(d)]


def space(path):
    """(total, free for us). Raises OSError."""
    u = shutil.disk_usage(path)
    return u.total, u.free


def used(s):
    """The space that a file takes on the disk. Windows only tells its length."""
    return s.st_blocks * 512 if hasattr(s, "st_blocks") else s.st_size


def python(script, *args):
    """How to run one of our own scripts in a process of its own. When packed for Windows or a Mac there is no Python."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--script", script, *args]
    return [sys.executable, "-I", os.path.join(os.path.dirname(__file__), script + ".py"), *args]
