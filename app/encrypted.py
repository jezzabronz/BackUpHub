"""Encrypted storage: a thin wrapper around restic."""
import contextlib
import datetime
import json
import os
import re
import subprocess
import tempfile

from . import native, photos


class ResticError(Exception):
    def __init__(self, text="", code=None):
        super().__init__(text)
        self.code = code  # restic's own: 10 is no storage there, 12 is a wrong password


@contextlib.contextmanager
def _killed_on_error(p):
    """on_progress may raise an exception to stop the work."""
    try:
        yield
    except BaseException:
        p.terminate()  # lets restic remove its lock
        raise


class Restic:
    archives = ("zip", "tar")
    prefixed = True  # paths start with /host, as the client saw them

    def __init__(self, repo, password, cacert=None, cache_dir=None, connect_timeout=30, proxy=None):
        """Without a password, the backups can be opened by anyone who can read the repository."""
        self.connect_timeout = connect_timeout
        # Secrets go through the environment so they never show in `ps`.
        self.env = {**os.environ, "RESTIC_REPOSITORY": repo, "RESTIC_PROGRESS_FPS": "2", **({} if password is None else {"RESTIC_PASSWORD": password})}
        if proxy:
            self.env["HTTPS_PROXY"] = proxy
        self.base = ["restic", "--json", *(["--insecure-no-password"] if password is None else [])]
        if cacert:
            self.base += ["--cacert", cacert]
        self.base += ["--cache-dir", cache_dir] if cache_dir else ["--no-cache"]

    def _run(self, *args, timeout=None):
        try:
            p = subprocess.run([*self.base, *args], env=self.env, capture_output=True,
                               encoding="utf-8", timeout=timeout)
        except subprocess.TimeoutExpired as e:
            err = e.stderr or ""
            if isinstance(err, bytes):
                err = err.decode(errors="replace")
            raise ResticError(f"Storage did not respond in {timeout}s. {err.strip()}") from None
        if p.returncode:
            raise ResticError(p.stderr.strip() or f"restic exited with {p.returncode}", p.returncode)
        return p.stdout

    def init(self):
        self._run("init", timeout=self.connect_timeout)

    def check_connection(self):
        """restic retries for many minutes by itself, so find problems quickly first."""
        self._run("cat", "config", timeout=self.connect_timeout)

    def backup(self, paths, excludes=(), on_progress=None, tag=None, skip=(), root="", options=(), cwd=None):
        """Returns (summary, warnings). Unreadable files are warnings, never silent. skip is exact folders, not patterns.
        root is where the machine's files are seen from here, which whoever wrote the patterns does not know about."""
        self.check_connection()
        args = [*self.base, "backup", *options]
        if tag:
            args += ["--tag", tag.replace(",", " ")]
        exact = skip if native.WINDOWS else [re.sub(r"([\\*?\[])", r"\\\1", s) for s in skip]
        if native.WINDOWS:
            args.append("--use-fs-snapshot")  # or files that a program has open could not be read
        for e in [*exact, *(native.pattern(root + e) if e.startswith("/") else e for e in excludes)]:
            args += ["--exclude", e]
        p = subprocess.Popen([*args, "--", *paths], env=self.env, encoding="utf-8", cwd=cwd,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        summary, messages, counted = None, [], False
        with p, _killed_on_error(p):
            for line in p.stdout:
                try:
                    m = json.loads(line)
                except ValueError:
                    messages.append(line.strip())
                    continue
                kind = m.get("message_type")
                if kind == "summary":
                    summary = m
                elif kind == "status":
                    if on_progress:
                        # The totals grow until restic has looked through every folder. Only then does it estimate a time.
                        counted = counted or bool(m.get("seconds_remaining"))
                        on_progress({"counting": not counted, "bytes_done": m.get("bytes_done", 0), "bytes_total": m.get("total_bytes", 0),
                                     "files_done": m.get("files_done", 0), "files_total": m.get("total_files", 0),
                                     "seconds_left": m.get("seconds_remaining"), "current": m.get("current_files") or []})
                elif kind in ("error", "exit_error"):
                    messages.append(line.strip())
        code = p.returncode
        if code not in (0, 3) or summary is None:
            raise ResticError("\n".join(messages) or f"restic exited with {code}")
        if code == 3 and not messages:
            messages.append("Some files could not be read")
        return summary, messages

    def snapshots(self):
        return json.loads(self._run("snapshots", timeout=self.connect_timeout)) or []

    def listing(self, show_path):
        """Snapshots, newest first, in the form the web page uses."""
        return [{"id": s["id"], "time": datetime.datetime.fromisoformat(s["time"]).timestamp(),
                 "name": ", ".join(s.get("tags") or []), "paths": [show_path(native.shown(p)) for p in s["paths"]], "status": "ok"}
                for s in sorted(self.snapshots(), key=lambda s: s["time"], reverse=True)]

    def ls(self, snapshot, path="/"):
        path = "/" + path.strip("/")
        out = []
        for line in self._run("ls", _id(snapshot), path).splitlines():
            n = json.loads(line)
            if "path" in n and "name" in n and os.path.dirname(n["path"]) == path and n["path"] != path:
                out.append({k: n.get(k) for k in ("name", "path", "type", "size", "mtime")})
        return sorted(out, key=lambda n: (n["type"] != "dir", n["name"].lower()))

    def names(self, snapshot):
        """[(path, when it was changed)] of every file in a snapshot."""
        nodes = (json.loads(line) for line in self._run("ls", _id(snapshot)).splitlines())
        return [(n["path"], _when(n["path"], n.get("mtime"))) for n in nodes if "path" in n and n.get("type", "dir") != "dir"]

    def diff(self, old, new):
        """[[path, "replaced" | "new" | "deleted"]] for the files that differ between two snapshots."""
        out = []
        for line in self._run("diff", _id(old), _id(new)).splitlines():
            m = json.loads(line)
            if m.get("message_type") == "change" and not m["path"].endswith("/"):
                what = {"+": "new", "-": "deleted"}.get(m["modifier"][:1]) or ("replaced" if set("MT") & set(m["modifier"]) else None)
                if what:
                    out.append([m["path"], what])
        return out

    def versions(self, path):
        """{snapshot: {size, mtime}} for every snapshot that holds this file."""
        found = json.loads(self._run("find", re.sub(r"([\\*?\[\]])", r"\\\1", path)) or "[]") or []
        return {s["snapshot"]: {"size": m.get("size", 0), "mtime": datetime.datetime.fromisoformat(m["mtime"]).timestamp()}
                for s in found for m in s["matches"] if m["path"] == path and m["type"] == "file"}

    def open_file(self, snapshot, path):
        """Popen whose stdout is the decrypted file. The caller must check its exit code."""
        return self._dump(_id(snapshot), path)

    def _dump(self, *args):
        errors = tempfile.TemporaryFile()  # read by browser.why if it fails. A pipe could fill up and stop it
        p = subprocess.Popen([*self.base, "dump", *args], env=self.env, stdout=subprocess.PIPE, stderr=errors)
        p.errors_file = errors
        return p

    def open_archive(self, snapshot, path, kind, root=""):
        return self._dump("--archive", kind, f"{_id(snapshot)}:{root}" if root else _id(snapshot), path[len(root):] or "/")

    def restore(self, snapshot, path, target, root=""):
        """root is a leading folder to leave out of the restored layout."""
        self.check_connection()
        args = ["restore", f"{_id(snapshot)}:{root}" if root else _id(snapshot), "--target", target]
        relative = path[len(root):].rstrip("/")
        if relative:
            args += ["--include", re.sub(r"([\\*?\[\]])", r"\\\1", relative)]
        self._run(*args)

    def size(self, snapshot):
        """Bytes this snapshot takes up once restored."""
        return json.loads(self._run("stats", _id(snapshot)))["total_size"]

    def unpack(self, snapshot, target, root, on_progress):
        """Like restore, for everything below root. on_progress(bytes done, total) may raise an exception to stop it."""
        with subprocess.Popen([*self.base, "restore", f"{_id(snapshot)}:{root}", "--target", target], env=self.env, encoding="utf-8",
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as p:
            messages = []
            try:
                for line in p.stdout:
                    try:
                        m = json.loads(line)
                    except ValueError:
                        messages.append(line.strip())
                        continue
                    if m.get("message_type") in ("status", "summary"):
                        on_progress(m.get("bytes_restored", 0), m.get("total_bytes", 0))
                    elif m.get("message_type") in ("error", "exit_error"):
                        messages.append(line.strip())
            except BaseException:
                p.kill()
                raise
        if p.returncode:
            raise ResticError("\n".join(messages)[:2000] or f"restic exited with {p.returncode}")

    def delete(self, snapshots):
        """Deletes these for good and frees their space. Only works on the server, because clients may only add."""
        self._run("forget", "--prune", "--retry-lock", "10m", *[_id(s) for s in snapshots if s != "latest"])

    def forget(self, snapshot):
        if snapshot == "latest":
            raise ResticError("Deleting needs an explicit snapshot id")
        self.check_connection()
        self._run("forget", _id(snapshot))
        # restic exits 0 even when an append-only server refuses, so look for ourselves.
        if any(s["id"].startswith(snapshot) for s in self.snapshots()):
            raise ResticError("The server refused to delete this snapshot")


def _when(path, text):
    """Only worked out for photos, because it is not needed for the rest and there can be millions."""
    if not text or not photos.wanted(path):
        return 0
    try:
        return datetime.datetime.fromisoformat(text).timestamp()
    except (ValueError, OverflowError):
        return 0


def _id(snapshot):
    if not re.fullmatch(r"[0-9a-f]{8,64}|latest", snapshot):
        raise ResticError("Invalid snapshot id")
    return snapshot
