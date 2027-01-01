#!/bin/bash
# Backs up through the real / mount from docker-compose.yml, which the other tests do not have.
cd "$(dirname "$0")/.." || exit 1
t=$(mktemp -d); trap 'docker run --rm -v "$t:/t" --entrypoint sh backuphub:dev -c "rm -rf /t/*"; rmdir "$t"' EXIT
mkdir -p "$t/home/hub/data/cache" "$t/home/docs"; echo hello > "$t/home/docs/a.txt"; echo s > "$t/home/hub/settings"
timeout -k 5 55 docker run --rm --init --memory 1g -i -e PYTHONPATH=/srv -e PYTHONDONTWRITEBYTECODE=1 -e "JOB=$t/home" \
  -v "$PWD/app:/srv/app:ro" -v /:/host:ro,rslave -v "$t/home/hub/data:/data" --tmpfs /targets/mnt/usb --entrypoint python backuphub:dev -W ignore - <<'PY'
import os, subprocess, sys, time, httpx
os.makedirs("/storage"); procs = []
def start(role, port, data):
    procs.append(subprocess.Popen([sys.executable, "-m", "app"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, "HUB_ROLE": role, "HUB_PORT": str(port), "HUB_DATA": data}))
    c = httpx.Client(base_url=f"https://127.0.0.1:{port}/api", verify=False, timeout=30)
    for _ in range(100):
        try:
            c.get("/state"); break
        except httpx.ConnectError:
            time.sleep(0.1)
    ok(c.post("/setup", json={"code": open(f"{data}/setup-code").read(), "password": "correct horse battery"}))
    return c
def ok(r):
    assert r.status_code == 200, r.text
    return r.json()
try:
    s, c = start("server", 9443, "/srvdata"), start("client", 9444, "/data")
    ok(s.put("/server/address", json={"address": "127.0.0.1"}))
    ok(c.post("/client/pair", json={"code": ok(s.post("/server/invites", json={"name": "home"}))["code"]}))
    home = os.environ["JOB"]
    for kind in ("encrypted", "readable"):
        jid = ok(c.post("/client/jobs", json={"name": kind, "kind": kind, "paths": [home]}))["id"]
        for _ in range(2):
            ok(c.post(f"/client/jobs/{jid}/run"))
            while (run := ok(c.get("/client"))["runs"][0])["status"] == "running":
                time.sleep(0.1)
            assert run["status"] == "ok", run
            time.sleep(1.1)  # readable backups are named to the second
        ls = lambda p: [n["name"] for n in ok(c.get(f"/client/sources/{jid}/{run['snapshot']}/files", params={"path": home + p}))]
        assert ls("") == ["docs", "hub"] and ls("/docs") == ["a.txt"] and "settings" in ls("/hub"), ls("")
        assert "client.db" in ls("/hub/data") and "cache" not in ls("/hub/data"), ls("/hub/data")
    # Disks mounted under /mnt are offered for storage, and one that goes missing is noticed.
    sys.path.insert(0, "/srv")
    from app.core import DB
    from app.storage import Place
    db = DB("/tmp/t.db", "CREATE TABLE clients(id);")
    p = Place(db, "/srvdata", "/storage", "/targets")
    usb = next(o for o in p.options() if o["name"] == "/mnt/usb")
    assert usb["folder"] and not usb["system"] and usb["total"], usb
    p.choose(usb["id"], "my backups/here")
    assert p.ok() and p.path == "/targets/mnt/usb/my backups/here" and p.shown(p.path) == "/mnt/usb/my backups/here", p.path
    os.rename("/targets/mnt/usb/my backups", "/targets/mnt/usb/gone")
    assert not p.ok() and "missing" in p.problem()
    print("MOUNT CHECK PASSED")
finally:
    for p in procs:
        p.terminate(); p.wait()
PY
