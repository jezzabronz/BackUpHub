#!/bin/bash
# The client backs up a folder that holds its own plain backups, with the same mounts as docker-compose.yml.
cd "$(dirname "$0")/.." || exit 1
t=$(mktemp -d); trap 'docker run --rm -v "$t:/t" --entrypoint sh backuphub:dev -c "rm -rf /t/*"; rmdir "$t"' EXIT
mkdir -p "$t/home/hub/"{plain,data/cache} "$t/home/docs"; echo hello > "$t/home/docs/a.txt"; echo x > "$t/home/hub/data/cache/c"; echo s > "$t/home/hub/settings"
timeout -k 5 50 docker run --rm --init --memory 1g -i -e PYTHONPATH=/srv -e HUB_ROLE=client -e HUB_DATA=/data -e PYTHONDONTWRITEBYTECODE=1 -e "JOB=$t/home" \
  -v "$PWD/app:/srv/app:ro" -v /:/host:ro,rslave -v "$t/home/hub/plain:/plain" -v "$t/home/hub/data:/data" --entrypoint python backuphub:dev -W ignore - <<'PY'
import os, subprocess, sys, time, httpx
p = subprocess.Popen([sys.executable, "-m", "app"], stdout=subprocess.DEVNULL)
try:
    c = httpx.Client(base_url="https://127.0.0.1:8443/api", verify=False, timeout=20)
    for _ in range(100):
        try:
            c.get("/state"); break
        except httpx.ConnectError:
            time.sleep(0.1)
    c.post("/setup", json={"code": open("/data/setup-code").read(), "password": "correct horse battery"}).raise_for_status()
    home = os.environ["JOB"]
    for bad in (home + "/hub/plain", home + "/hub/plain/1"):
        r = c.post("/client/jobs", json={"name": "bad", "kind": "plain", "paths": [bad]})
        assert r.status_code == 400, (bad, r.text)
    c.post("/client/jobs", json={"name": "home", "kind": "plain", "paths": [home]}).raise_for_status()
    for n in range(1, 4):
        c.post("/client/jobs/1/run").raise_for_status()
        while (run := c.get("/client").json()["runs"][0])["status"] == "running":
            time.sleep(0.1)
        assert run["status"] == "ok", run
        time.sleep(1.1)  # backups are named to the second
    kept = sorted(os.listdir("/plain/1"))
    assert len(kept) == 3, kept
    for k in kept:
        top = f"/plain/1/{k}/host{home}"
        found = sorted(os.path.relpath(os.path.join(d, f), top) for d, _, fs in os.walk(top) for f in fs)
        assert "docs/a.txt" in found and "hub/settings" in found and not [f for f in found if f.startswith(("hub/plain", "hub/data/cache"))], found
    print("SELF-BACKUP CHECK PASSED")
finally:
    p.terminate(); p.wait()
PY
