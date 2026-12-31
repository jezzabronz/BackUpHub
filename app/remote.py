"""Client side of readable backups: the same operations as Readable, carried out by the server."""
import contextlib
import os
import subprocess

import httpx

from .readable import ReadableError


class RemoteReadable:
    archives = ("tar",)
    prefixed = False

    def __init__(self, http, uid=""):
        """http() makes an httpx client that is signed in to the server."""
        self.http, self.base = http, f"/api/agent/readable/{uid}"

    def _open(self, what, **params):
        """Returns (client, response) with the body still to be read."""
        c = self.http()
        try:
            r = c.send(c.build_request("GET", self.base + what, params=params, timeout=600), stream=True)
            if r.status_code != 200:
                r.read()
                try:
                    detail = r.json()["detail"]
                except (ValueError, KeyError, TypeError):
                    detail = f"The server answered {r.status_code}"
                raise ReadableError(str(detail))
            return c, r
        except httpx.HTTPError as e:
            c.close()
            raise ReadableError(f"Could not reach the server: {e}") from None
        except ReadableError:
            c.close()
            raise

    def _json(self, what, **params):
        c, r = self._open(what, **params)
        with contextlib.closing(c):
            r.read()
            return r.json()

    def _chunks(self, what, **params):
        c, r = self._open(what, **params)

        def read():
            with contextlib.closing(c):
                yield from r.iter_raw()
        return read()

    def listing(self):
        return self._json("/snapshots")

    def ls(self, snapshot, path="/"):
        return self._json(f"/{snapshot}/files", path=path)

    def diff(self, old, new):
        return self._json(f"/{new}/diff", old=old)

    def versions(self, path):
        return self._json("/versions", path=path)

    def open_file(self, snapshot, path):
        return self._chunks(f"/{snapshot}/file", path=path)

    def open_archive(self, snapshot, path, kind="tar", root=""):
        return self._chunks(f"/{snapshot}/tar", path=path)

    def restore(self, snapshot, path, target, root=""):
        data = self.open_archive(snapshot, path)
        os.makedirs(target, exist_ok=True)
        p = subprocess.Popen(["tar", "-x", "-p", "--same-owner", "--numeric-owner", "--xattrs", "--xattrs-include=*", "--acls", "-C", target],
                             stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        error = ""
        try:
            for chunk in data:
                p.stdin.write(chunk)
        except BrokenPipeError:
            pass  # tar explains why below
        except httpx.HTTPError as e:
            error = f"Lost the connection part-way: {e}"
        problems = p.communicate()[1].decode(errors="replace").strip()
        if error or p.returncode:
            raise ReadableError(error or problems[:2000])
