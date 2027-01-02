"""Finds things in the chosen folders that are not worth backing up, because programs make them again by themselves."""
import os
import time

from . import leaveout, native

SECONDS = 100
SMALLEST = 20 << 20
# (pattern, what it is). A name matches anywhere, and a path ending only matches below the folder before it.
KNOWN = [
    ("node_modules", "JavaScript packages, downloaded again by npm"),
    ("__pycache__", "Python's compiled files"),
    (".cache", "Programs' caches"),
    (".npm", "Downloads kept by npm"),
    (".gradle", "Downloads kept by Gradle"),
    (".m2", "Downloads kept by Maven"),
    (".vscode-server", "Visual Studio Code's own program files"),
    ("*.lrdata", "Lightroom's previews, made again from the photos"),
    ("Thumbs.db", "Thumbnails made by Windows"),
    (".thumbnails", "Thumbnails"),
    (".Trash-*", "Files you threw away"),
    (".Trashes", "Files you threw away"),
    ("$RECYCLE.BIN", "Files you threw away"),
    (".stversions", "Older versions kept by Syncthing"),
    ("home-assistant_v2.db*", "Home Assistant's sensor history. Its settings are in other files"),
    ("MediaCover", "Posters, downloaded again by Sonarr and Radarr"),
    ("Plex Media Server/Cache", "Plex's cache"),
    ("Plex Media Server/Logs", "Plex's logs"),
    ("Plex Media Server/Crash Reports", "Plex's crash reports"),
    ("photoprism/storage/cache", "PhotoPrism's thumbnails, made again from the photos"),
    ("esphome/.esphome", "ESPHome's build files"),
    ("config/index-v2", "Syncthing's index, made again from the files"),
    (".local/share/Trash", "Files you threw away"),
    (".local/share/Steam/steamapps/common", "Games, downloaded again by Steam"),
]
TAG = b"Signature: 8a477f597d28d172789f06886806bc55"  # programs put this in a file called CACHEDIR.TAG


def look(root, paths, excludes, skip=(), stop=lambda: False, say=lambda n: None):
    """Returns ([{pattern, about, bytes, files, example}], whether everything was looked at). Patterns are ones that can be
    added to the job as they are."""
    already, deadline = leaveout.matcher(excludes), time.monotonic() + SECONDS
    known = [(p, about, leaveout.matcher(["**/" + p if "/" in p else p])) for p, about in KNOWN]
    found, whole, count = {}, True, 0
    skip = {*skip, *(root + s for s in ("/proc", "/sys", "/dev", "/run"))}

    def what(path, folder):
        for p, about, match in known:
            if match(path, folder):
                return (path if "/" in p else p), about
        if folder:
            try:
                with open(native.real(root + path) + "/CACHEDIR.TAG", "rb") as f:
                    if f.read(len(TAG)) == TAG:
                        return path, "A cache, by the program's own label"
            except OSError:
                pass
        return None

    stack = [(p, None) for p in paths]
    while stack:
        if time.monotonic() > deadline or stop():
            whole = False
            break
        here, inside = stack.pop()
        try:
            with os.scandir(here) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            folder = e.is_dir(follow_symlinks=False)
            shown = native.shown(e.path)[len(root):]
            if e.path in skip or already(shown, folder) or folder and e.is_junction():  # Windows' links to other folders
                continue
            hit = inside or what(shown, folder)
            if hit and "/" in hit[0] and any(c in hit[0] for c in "*?[\\\n"):
                hit = None  # the name itself would be read as a pattern
            if folder:
                stack.append((e.path, hit))
                continue
            count += 1
            if count % 5000 == 0:
                say(count)
            if hit:
                try:
                    s = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                f = found.setdefault(hit[0], {"pattern": hit[0], "about": hit[1], "bytes": 0, "files": 0, "example": shown})
                f["bytes"] += native.used(s)
                f["files"] += 1
    out = sorted((f for f in found.values() if f["bytes"] >= SMALLEST or f["files"] >= 2000), key=lambda f: -f["bytes"])
    return out, whole
