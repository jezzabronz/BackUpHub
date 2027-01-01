"""Carries rsync between the machines for readable backups, inside one connection to the normal web port.

The server runs the receiving rsync and chooses where files go, so a client can never reach older backups.
The client runs the sending rsync, read-only and limited to the job's own folders, so a server can never read
anything else. Binary messages are rsync's own data. Text messages are JSON:
  server: open (start a sender), close (its receiver has gone), progress, done, failed
  client: closed (the sender has gone)
"""
import asyncio
import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus, WebSocketException

from .readable import ReadableError

RELAY = os.path.join(os.path.dirname(__file__), "relay.py")


async def receive(ws, store):
    """Server side. Fills a new backup in store from the client at the other end of ws."""
    writer, gone = None, False
    closed, sending, turn = asyncio.Event(), asyncio.Lock(), asyncio.Lock()

    async def send(message):
        # The client may vanish at any moment. incoming() notices, and rsync then fails by itself.
        with contextlib.suppress(Exception):
            async with sending:
                await (ws.send_bytes(message) if isinstance(message, bytes) else ws.send_text(json.dumps(message)))

    async def relay(reader, w):
        """One rsync. There are two per backup: a dry run to measure it, then the real one."""
        nonlocal writer
        async with turn:
            with contextlib.suppress(ConnectionError):
                if not gone:
                    closed.clear()
                    writer = w
                    await send({"type": "open"})
                    while not gone and (data := await reader.read(65536)):
                        await send(data)
                    await send({"type": "close"})
                    await closed.wait()
            writer = None
            w.close()

    async def incoming():
        nonlocal gone
        try:
            while (m := await ws.receive())["type"] != "websocket.disconnect":
                with contextlib.suppress(OSError):
                    if m.get("bytes") is not None:
                        if writer:
                            writer.write(m["bytes"])
                            await writer.drain()
                    elif json.loads(m["text"])["type"] == "closed":
                        if writer:
                            writer.write_eof()
                        closed.set()
        finally:
            gone = True
            closed.set()
            if writer:
                writer.transport.abort()

    loop = asyncio.get_running_loop()

    def progress(p):
        asyncio.run_coroutine_threadsafe(send({"type": "progress", **p}), loop)

    with tempfile.TemporaryDirectory() as d:
        listener = await asyncio.start_unix_server(relay, f"{d}/s")
        reading = asyncio.create_task(incoming())
        try:
            name, warnings = await asyncio.to_thread(
                store.backup, ["-e", f"{sys.executable} -S -E {RELAY} {d}/s", "client::backup/"], None, progress)
            await send({"type": "done", "snapshot": name, "warnings": warnings[:50]})
        except Exception as e:
            await send({"type": "failed", "message": (str(e) or type(e).__name__)[:2000]})
        finally:
            listener.close()
            reading.cancel()


def rules(paths, excludes, skip):
    """An rsync filter that shows only these paths. The first matching line wins."""
    def exact(p, wildcard):
        # rsync only treats a backslash as an escape when the pattern has a wildcard in it.
        return re.sub(r"([\\*?\[])", r"\\\1", p) if wildcard or re.search(r"[*?\[]", p) else p
    lines = [f"- {exact(s, False)}" for s in skip] + [f"- {e}" for e in excludes]
    if "/" not in paths:
        for p in paths:
            parts = p.strip("/").split("/")
            lines += [f"+ {exact('/' + '/'.join(parts[:i]), False)}/" for i in range(1, len(parts))]
            lines += [f"+ {exact(p, False)}", f"+ {exact(p, True)}/***"]
        lines.append("- *")
    if any(set("\r\n") & set(line) for line in lines):
        raise ReadableError("Names with a line break in them cannot be chosen")
    return "\n".join(lines) + "\n"


def config(root, rules_file):
    """Settings for the sending rsync. The other end may only copy the whole filtered view. Asking for one
    folder, or for links to be followed, could otherwise lead through a link to files outside the job."""
    return ("use chroot = yes\nmunge symlinks = no\nuid = 0\ngid = 0\nnumeric ids = yes\nlist = no\n"
            "refuse options = copy-links copy-dirlinks copy-unsafe-links files-from remove-source-files\n"
            f"[backup]\npath = {root}\nread only = yes\nexclude from = {rules_file}\n"
            'pre-xfer exec = test "$RSYNC_REQUEST" = backup/\n')


def send(url, ssl_context, token, root, filter_text, on_progress, proxy=None):
    """Client side. Returns (snapshot, warnings) once the server has a complete copy."""
    try:
        return asyncio.run(_send(url, ssl_context, token, root, filter_text, on_progress, proxy))
    except InvalidStatus as e:
        raise ReadableError("The server refused. Check that it still lists this machine and runs the same BackUpHub version "
                            f"({e.response.status_code})") from None
    except (OSError, WebSocketException) as e:
        raise ReadableError(f"Lost the connection to the server: {e or type(e).__name__}") from None


async def _send(url, ssl_context, token, root, filter_text, on_progress, proxy):
    # Asynchronous, so that a slow network, which keeps us waiting to send, never stops us from receiving.
    sender = pumping = None

    async def pump(ws, p):
        with contextlib.suppress(WebSocketException, OSError):
            while data := await p.stdout.read(65536):
                await ws.send(data)
            await p.wait()
            await ws.send(json.dumps({"type": "closed"}))

    with tempfile.TemporaryDirectory() as d:
        with open(f"{d}/rules", "w", errors="surrogateescape") as f:
            f.write(filter_text)
        with open(f"{d}/conf", "w") as f:
            f.write(config(root, f"{d}/rules"))
        try:
            async with connect(url, ssl=ssl_context, additional_headers={"Authorization": f"Bearer {token}"}, max_size=None,
                               compression=None, proxy=proxy, open_timeout=15, ping_timeout=60) as ws:
                async for m in ws:
                    if isinstance(m, bytes):
                        with contextlib.suppress(OSError):
                            sender.stdin.write(m)
                            await sender.stdin.drain()
                        continue
                    m = json.loads(m)
                    kind = m.pop("type")
                    if kind == "open":
                        sender = await asyncio.create_subprocess_exec(
                            "rsync", "--server", "--daemon", f"--config={d}/conf", ".",
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                        pumping = asyncio.create_task(pump(ws, sender))
                    elif kind == "close":
                        sender.stdin.close()
                    elif kind == "progress":
                        on_progress(m)
                    elif kind == "done":
                        return m["snapshot"], m["warnings"]
                    elif kind == "failed":
                        raise ReadableError(m["message"])
        finally:
            if pumping:
                pumping.cancel()
            if sender and sender.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    sender.kill()
                await sender.wait()
    raise ReadableError("Lost the connection to the server")
