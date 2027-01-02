"""Safe copies of databases. Copying the files of a database while it is in use can give a copy that does not open, so
before a backup, each one is asked for a proper copy, which is then backed up beside the files."""
import json
import os
import re
import shutil
import sqlite3
import struct
import tempfile
import time

import httpx

from . import leaveout, native

ENDINGS = (".db", ".sqlite", ".sqlite3", ".db3")
MOST = 500
RESERVE = int(os.environ.get("HUB_RESERVE", str(2 << 30)))  # bytes that stay free on this machine's own disk
# Folders that are not files on a disk, and Docker's own copies of what is inside containers.
SKIP = ("/proc", "/sys", "/dev", "/run", "/var/lib/docker/overlay2", "/var/lib/containerd")
# Run inside the container, where the passwords already are. They are never shown or kept.
POSTGRES = 'export PGPASSWORD="$POSTGRES_PASSWORD"; exec pg_dumpall --clean --if-exists -U "${POSTGRES_USER:-postgres}"'
MYSQL = '''p="${MARIADB_ROOT_PASSWORD:-$MYSQL_ROOT_PASSWORD}"; f="${MARIADB_ROOT_PASSWORD_FILE:-$MYSQL_ROOT_PASSWORD_FILE}"
[ -z "$p" ] && [ -n "$f" ] && p=$(cat "$f"); u=root; d=--all-databases
if [ -z "$p" ] && [ -n "${MARIADB_USER:-$MYSQL_USER}" ]; then u="${MARIADB_USER:-$MYSQL_USER}"; p="${MARIADB_PASSWORD:-$MYSQL_PASSWORD}"; d="--databases ${MARIADB_DATABASE:-$MYSQL_DATABASE}"; fi
export MYSQL_PWD="$p"; c=$(command -v mariadb-dump || command -v mysqldump) || { echo "no dump program in this container" >&2; exit 1; }
g=; "$c" --help 2>/dev/null | grep -q set-gtid-purged && g=--set-gtid-purged=OFF  # or the copy cannot go back into the same MySQL server
exec "$c" -u "$u" $g --single-transaction --quick --skip-dump-date --no-tablespaces --routines --events $d'''
PROGRAMS = {"postgres": ("PostgreSQL", POSTGRES), "mysqld": ("MySQL", MYSQL), "mariadbd": ("MariaDB", MYSQL)}


class DatabaseError(Exception):
    pass


def room(folder, need):
    total, free = native.space(folder)
    if free - need < max(RESERVE, total // 20):
        raise DatabaseError("There is too little space left on this machine's disk for the copy")


# SQLite, which keeps each database in a file of its own

def find(root, paths, excludes, skip=()):
    """The SQLite databases in these folders. Paths start with root, and excludes do not know about it."""
    match, out = leaveout.matcher(excludes), []
    skip = {*skip, *(root + s for s in SKIP)}
    for top in paths:
        for folder, folders, files in os.walk(top) if os.path.isdir(top) else [(os.path.dirname(top), [], [os.path.basename(top)])]:
            folders[:] = [f for f in folders if os.path.join(folder, f) not in skip and not match(native.shown(os.path.join(folder, f))[len(root):], True)]
            for f in files:
                path = os.path.join(folder, f)
                if f.lower().endswith(ENDINGS) and not match(native.shown(path)[len(root):], False) and not os.path.islink(path):
                    try:
                        with open(path, "rb") as x:
                            if x.read(16) == b"SQLite format 3\0":
                                out.append(path)
                    except OSError:
                        continue
                    if len(out) >= MOST:
                        return out
    return out


def _stamp(path):
    """Changes whenever the database does."""
    out = []
    for end in ("", "-wal", "-journal"):
        try:
            s = os.stat(path + end)
            out.append([s.st_ino, s.st_size, s.st_mtime_ns])
        except FileNotFoundError:
            out.append(None)
    return out


def copy_sqlite(path, target, seconds=600):
    """Makes a whole copy of a database that may be in use. We can only read it, never write to it."""
    deadline = time.monotonic() + seconds

    def late(*_):
        if time.monotonic() > deadline:
            raise DatabaseError("It is too busy to copy")
    with open(path, "rb") as f:
        logged = f.read(20)[18:] == b"\2\2"  # it has a write-ahead log
    if not logged or os.path.exists(path + "-shm"):  # or SQLite would make that file beside the database
        try:
            _copy(_uri(path) + "?mode=ro", target, late)
            return
        except sqlite3.OperationalError:
            pass
        except sqlite3.Error as e:
            raise DatabaseError(f"It looks damaged: {e}") from None
    # Nothing has it open, or it cannot be shared with us. Copy its files, then let SQLite put them together and check them.
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target)) as t:
        for _ in range(3):
            before = _stamp(path)
            for end in ("", "-wal", "-journal"):
                if os.path.exists(path + end):
                    shutil.copyfile(path + end, os.path.join(t, "x" + end))
                elif os.path.exists(os.path.join(t, "x" + end)):
                    os.unlink(os.path.join(t, "x" + end))
            if _stamp(path) == before:
                break
        else:
            raise DatabaseError("It changed while it was being copied")
        try:
            _copy(_uri(os.path.join(t, "x")), target, late)
        except sqlite3.Error as e:
            raise DatabaseError(str(e)) from None


def _uri(path):
    path = ("/" + path.replace("\\", "/") if native.WINDOWS else path)
    return "file:" + path.replace("%", "%25").replace("?", "%3f").replace("#", "%23")


def _copy(uri, target, late):
    a = sqlite3.connect(uri, uri=True, timeout=10)
    try:
        b = sqlite3.connect(target)
        try:
            # With a write-ahead log, reading holds nobody up. Without one, go in small steps so that the program can write.
            wal = a.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            a.backup(b, pages=-1 if wal else 5000, progress=late, sleep=0.05)
            b.execute("PRAGMA journal_mode=DELETE")  # one file, with nothing beside it
            # So that a damaged database never takes the place of the last good copy.
            if b.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                raise DatabaseError("The copy is damaged, so the database may be too")
        finally:
            b.close()
    finally:
        a.close()


# Docker

class Docker:
    def __init__(self, root):
        # /var/run is a link that would lead to our own /run
        self.socket = root + "/run/docker.sock"

    def available(self):
        return os.path.exists(self.socket)

    def _http(self):
        return httpx.Client(transport=httpx.HTTPTransport(uds=self.socket), base_url="http://docker", timeout=httpx.Timeout(30, read=600))

    def _get(self, http, path, **params):
        r = http.get(path, params=params)
        if r.status_code != 200:
            raise DatabaseError(f"Docker refused: {r.text[:200]}")
        return r.json()

    def databases(self):
        """[{id, name, kind, program}] for the running containers that are database servers"""
        out = []
        try:
            with self._http() as http:
                for c in self._get(http, "/containers/json"):
                    try:
                        top = self._get(http, f"/containers/{c['Id']}/top")
                    except DatabaseError:
                        continue  # it has just stopped
                    column = next((i for i, t in enumerate(top["Titles"]) if t in ("CMD", "COMMAND")), -1)
                    running = {os.path.basename(p[column].split()[0].rstrip(":")) for p in top["Processes"] or [] if p[column].split()}
                    for program in PROGRAMS:
                        if program in running:
                            out.append({"id": c["Id"], "name": re.sub(r"[^\w.-]", "_", c["Names"][0].lstrip("/")), "kind": PROGRAMS[program][0], "program": program})
                            break
        except (httpx.HTTPError, OSError) as e:
            raise DatabaseError(f"Docker did not answer: {e}") from None
        return sorted(out, key=lambda d: d["name"])

    def dump(self, d, target):
        try:
            with self._http() as http, open(target, "wb") as out:
                r = http.post(f"/containers/{d['id']}/exec", json={"AttachStdout": True, "AttachStderr": True, "Cmd": ["sh", "-c", PROGRAMS[d["program"]][1]]})
                if r.status_code != 201:
                    raise DatabaseError(f"Docker refused: {r.text[:200]}")
                run, errors, rest, checked = r.json()["Id"], b"", b"", 0
                with http.stream("POST", f"/exec/{run}/start", json={"Detach": False, "Tty": False}) as r:
                    if r.status_code != 200:
                        raise DatabaseError("Docker refused to start the copy")
                    left = kind = 0
                    for chunk in r.iter_raw():
                        rest += chunk
                        while rest:
                            if not left:
                                if len(rest) < 8:
                                    break
                                kind, left = struct.unpack(">BxxxI", rest[:8])
                                rest = rest[8:]
                                continue
                            part, rest = rest[:left], rest[left:]
                            left -= len(part)
                            if kind == 1:
                                out.write(part)
                                checked += len(part)
                                if checked > 64 << 20:
                                    room(os.path.dirname(target), 0)
                                    checked = 0
                            else:
                                errors = (errors + part)[-2000:]
                code = self._get(http, f"/exec/{run}/json")["ExitCode"]
                if code:
                    raise DatabaseError(errors.decode(errors="replace").strip() or f"The copy stopped with code {code}")
                if not out.tell():
                    raise DatabaseError("The copy is empty")
        except (httpx.HTTPError, OSError) as e:
            raise DatabaseError(f"Docker did not answer: {e}") from None


def export(folder, root, paths, excludes, skip=(), docker=None, say=lambda text: None):
    """Brings the copies in folder up to date. Returns (how many there are, warnings)."""
    os.makedirs(folder, mode=0o700, exist_ok=True)
    os.chmod(folder, 0o700)
    notes, warnings, wanted = os.path.join(folder, ".state.json"), [], {}
    try:
        with open(notes) as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    found = []
    for path in find(root, paths, excludes, [*skip, folder]):
        shown = native.shown(path)[len(root):]
        found.append((shown, "sqlite" + shown, path, None))
    if docker:
        try:
            found += [(d["name"], f"docker/{d['name']}.sql", None, d) for d in docker.databases()]
        except DatabaseError as e:
            warnings.append(f"Databases in Docker were not copied. {e}")
            wanted.update({n: v for n, v in state.items() if n.startswith("docker/")})
    for n, (shown, name, path, d) in enumerate(found, 1):
        say(f"Copying database {n} of {len(found)}: {shown}")
        target = os.path.join(folder, name)
        part = target + ".part"
        wanted[name] = state.get(name)
        try:
            stamp = _stamp(path) if path else None
            if path and stamp == state.get(name) and os.path.exists(target):
                continue  # not changed, so save the disk the work
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if path:
                room(folder, 2 * os.path.getsize(path))
                copy_sqlite(path, part)
            else:
                room(folder, 0)
                docker.dump(d, part)
            os.replace(part, target)
            wanted[name] = stamp
        except (DatabaseError, OSError, sqlite3.Error) as e:
            warnings.append(f"No new safe copy of the database {shown}. {e}")
        finally:
            for end in ("", "-journal"):
                if os.path.exists(part + end):
                    os.unlink(part + end)
    for here, folders, files in os.walk(folder, topdown=False):
        for f in files:
            full = os.path.join(here, f)
            if os.path.relpath(full, folder).replace(os.sep, "/") not in wanted and full != notes:
                os.unlink(full)
        if here != folder and not os.listdir(here):
            os.rmdir(here)
    with open(notes + ".new", "w") as f:
        json.dump(wanted, f)
    os.replace(notes + ".new", notes)
    return sum(os.path.exists(os.path.join(folder, n)) for n in wanted), warnings
