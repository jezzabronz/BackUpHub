"""What a server sends when it backs up its own backups to another server.

Only the newest backup of each job is sent. The other server keeps its own dated history of them, so sending every
dated folder would list every file again for each date.
"""
import hashlib
import json
import os
import re
import sqlite3

from .readable import Readable

# Marks a copy. Copies are not copied again, or two servers that back each other up would never finish.
MARK = " (server copy)"


def _folders(top, end):
    for name in sorted(os.listdir(top)) if os.path.isdir(top) else []:
        m = re.fullmatch(rf"(.*)-({end})", name)
        if m and os.path.isdir(os.path.join(top, name)):
            yield m[1], m[2], os.path.join(top, name)


def _any(folder):
    return os.path.isdir(folder) and bool(os.listdir(folder))


def _names(server_data):
    """{client id: name}, as shown on the server's page."""
    try:
        c = sqlite3.connect(f"file:{os.path.join(server_data, 'server.db')}?mode=ro", uri=True, timeout=10)
        try:
            return dict(c.execute("SELECT id, name FROM clients"))
        finally:
            c.close()
    except sqlite3.Error:
        return {}


def storage_of(server_data):
    """Where the server on this machine keeps its backups, or None."""
    try:
        c = sqlite3.connect(f"file:{os.path.join(server_data, 'server.db')}?mode=ro", uri=True, timeout=10)
        try:
            row = c.execute("SELECT v FROM settings WHERE k='storage'").fetchone()
            return json.loads(row[0])["path"] if row else None
        finally:
            c.close()
    except sqlite3.Error:
        return None


def parts(storage, server_data):
    """[(id on the other server, name, folder to send)]"""
    names, out = _names(server_data), []

    def add(key, name, folder):
        out.append((hashlib.sha256(key.encode()).hexdigest()[:8], name[:60 - len(MARK)].strip() + MARK, folder))
    for client, cid, where in _folders(os.path.join(storage, "readable"), "c[0-9a-f]{12}"):
        for job, uid, folder in _folders(where, "[0-9a-f]{8}"):
            dated = Readable(folder).snapshots()
            if dated and not job.endswith(MARK.strip()):
                add(f"{cid}/{uid}", f"{names.get(cid, client)} - {job}", os.path.join(folder, dated[-1]))
    for cid in sorted(os.listdir(storage)):
        # Copied as they are. Encrypted ones are still opened with the same recovery key, and compact ones need none.
        if re.fullmatch("c[0-9a-f]{12}(-compact)?", cid) and os.path.isfile(os.path.join(storage, cid, "config")) and _any(os.path.join(storage, cid, "snapshots")):
            plain = cid.removesuffix("-compact")
            add(cid, f"{names.get(plain, plain)} - {'encrypted' if plain == cid else 'compact'}", os.path.join(storage, cid))
    return out
