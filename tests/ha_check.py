"""Drives a throwaway Home Assistant through setup, alerts and recovery. Run with tests/ha.sh."""
import http.server, json, os, queue, subprocess, sys, tempfile, threading, time
import httpx

t, PW, HA, pushes, procs = tempfile.mkdtemp(), "correct horse battery", "http://127.0.0.1:8123", queue.Queue(), {}
for d in ("host/docs", "plain", "targets", "storage"):
    os.makedirs(f"{t}/{d}")


class Phone(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        pushes.put(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(201); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b"{}")
    def log_message(self, *a): pass


def ok(r):
    assert r.status_code in (200, 201), (r.status_code, r.text, str(r.url))
    return r.json()

def wait(what, fn, seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if v := fn():
                return v
        except httpx.TransportError:
            pass
        time.sleep(0.3)
    raise SystemExit(f"FAILED waiting for: {what}")

def start(role, port):
    procs[role] = subprocess.Popen([sys.executable, "-m", "app"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, env={
        **os.environ, "HUB_ROLE": role, "HUB_PORT": str(port), "HUB_DATA": f"{t}/{role}", "HUB_STORAGE": f"{t}/storage", "HUB_HOST_ROOT": f"{t}/host",
        "HUB_PLAIN": f"{t}/plain", "HUB_TARGETS": f"{t}/targets", "HUB_HEARTBEAT": "1", "HUB_CONTACT_GRACE": "4"})
    c = httpx.Client(base_url=f"https://127.0.0.1:{port}/api", verify=False, timeout=40)
    wait(role, lambda: c.get("/state").status_code == 200)
    if os.path.exists(f"{t}/{role}/setup-code"):
        ok(c.post("/setup", json={"code": open(f"{t}/{role}/setup-code").read(), "password": PW}))
    return c

def push(title):
    try:
        p = pushes.get(timeout=20)
    except queue.Empty:
        raise SystemExit(f"FAILED: no notification titled {title!r}")
    print("  phone got:", p["title"], "|", p["message"].replace("\n", " / "))
    assert p["title"] == title, p
    return p["message"]

try:
    threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", 9999), Phone).serve_forever, daemon=True).start()
    s, c = start("server", 9443), start("client", 9444)
    ok(s.put("/server/address", json={"address": "127.0.0.1"}))
    ok(c.post("/client/pair", json={"code": ok(s.post("/server/invites", json={"name": "home"}))["code"]}))
    ok(c.post("/client/jobs", json={"name": "Docs", "kind": "encrypted", "paths": ["/docs"]}))
    ok(c.post("/client/jobs/1/run"))
    wait("first backup", lambda: ok(c.get("/client"))["runs"][0]["status"] == "ok")

    ha = httpx.Client(base_url=HA, timeout=30)
    wait("Home Assistant", lambda: ha.get("/api/onboarding").status_code == 200, 60)
    code = ok(ha.post("/api/onboarding/users", json={"client_id": HA + "/", "name": "T", "username": "t", "password": PW, "language": "en"}))["auth_code"]
    ha.headers["Authorization"] = "Bearer " + ok(ha.post("/auth/token", data={"client_id": HA + "/", "grant_type": "authorization_code", "code": code}))["access_token"]
    wait("Home Assistant to finish starting", lambda: ok(ha.get("/api/config"))["state"] == "RUNNING")

    def add(host, code):
        f = ok(ha.post("/api/config/config_entries/flow", json={"handler": "backuphub"}))
        r = ok(ha.post(f"/api/config/config_entries/flow/{f['flow_id']}", json={"host": host, "code": code}))
        if r["type"] == "form":
            ha.delete(f"/api/config/config_entries/flow/{f['flow_id']}")
        return r
    old = ok(c.post("/monitor/code"))["code"]
    good, server_code = ok(c.post("/monitor/code"))["code"], ok(s.post("/monitor/code"))["code"]
    import base64
    a, b = (json.loads(base64.urlsafe_b64decode(x)) for x in (good, server_code))
    mixed = base64.urlsafe_b64encode(json.dumps({**a, "f": b["f"]}).encode()).decode()
    for bad, want in (("junk", {"code": "invalid_code"}), (old, {"code": "refused"}), (mixed, {"base": "wrong_machine"})):
        assert add("127.0.0.1", bad)["errors"] == want, (want, bad)
    assert add("127.0.0.1", good)["type"] == "create_entry" and add("127.0.0.1", server_code)["type"] == "create_entry"
    assert add("127.0.0.1", good)["reason"] == "already_configured"
    print("setup flow ok")
    for name in ("icon.png", "icon@2x.png", "logo.png", "logo@2x.png"):
        r = ha.get(f"/api/brands/integration/backuphub/{name}", params={"placeholder": "no"})
        with open(f"/srv/brand/{name}", "rb") as f:
            assert r.status_code == 200 and r.content == f.read(), (name, r.status_code)
    print("Home Assistant serves our icon and logo")

    states = lambda: {x["entity_id"]: x for x in ok(ha.get("/api/states"))}
    ours = wait("entities", lambda: (lambda x: len([k for k in x if "backuphub" in k]) >= 12 and {k: v for k, v in x.items() if "backuphub" in k})(states()))
    for k, v in sorted(ours.items()):
        print("  ", k, "=", v["state"], v["attributes"].get("unit_of_measurement", ""))
        assert v["state"] not in ("unavailable", "unknown"), k
    P = "binary_sensor.backuphub_client_backup_problem"
    assert ours[P]["state"] == "off"

    ok(ha.post("/api/mobile_app/registrations", json={"device_id": "p1", "app_id": "test", "app_name": "test", "app_version": "1", "device_name": "Test Phone",
       "manufacturer": "x", "model": "x", "os_name": "x", "os_version": "1", "supports_encryption": False, "app_data": {"push_token": "x", "push_url": "http://127.0.0.1:9999/push"}}))
    phone = wait("phone", lambda: (lambda x: x if x not in ("None", "") else None)(ha.post("/api/template", json={"template": "{{ device_id('Test Phone') }}"}).text))
    ok(ha.post("/api/config/automation/config/t1", json={"alias": "t1", "use_blueprint": {"path": "backuphub/alerts.yaml", "input": {"problem": P, "phone": phone}}}))
    wait("automation", lambda: states().get("automation.t1", {}).get("state") == "on")
    refresh = lambda: ok(ha.post("/api/services/homeassistant/update_entity", json={"entity_id": P}))
    def until(state, text="", seconds=40):
        def check():
            refresh(); x = states()[P]
            return x["state"] == state and text in x["attributes"]["summary"]
        wait(f"problem {state} {text}", check, seconds)

    ok(c.post("/client/jobs", json={"name": "Bad", "kind": "encrypted", "paths": ["/nope"]}))
    ok(c.post("/client/jobs/2/run"))
    until("on", "Bad failed")
    assert "Bad failed" in push("Backup problem")
    assert states()["sensor.backuphub_client_bad_status"]["state"] == "failed", "a new job should appear by itself"
    os.killpg(procs["server"].pid, 9); procs["server"].wait()
    until("on", "Cannot reach")
    assert "Cannot reach the backup server" in push("Backup problem")
    assert states()["binary_sensor.backuphub_client_backup_server"]["state"] == "off"
    s = start("server", 9443)
    until("on", "Bad failed"); wait("reconnect", lambda: (refresh(), states()[P]["attributes"]["summary"].count("\n") == 0)[1])
    while "Cannot" in (m := push("Backup problem")) or "\n" in m:
        pass
    os.makedirs(f"{t}/host/nope"); ok(c.post("/client/jobs/2/run"))
    until("off"); push("Backups are working again")
    procs["client"].kill(); procs["client"].wait()
    until("on", "Home Assistant cannot reach", 80)  # five missed reads, and Home Assistant allows one manual refresh per 10 s
    push("Backup problem")
    assert states()["sensor.backuphub_client_docs_status"]["state"] == "unavailable"
    time.sleep(1); assert pushes.empty(), "unexpected extra notifications"
    print("HOME ASSISTANT CHECK PASSED")
finally:
    for p in procs.values():
        p.kill()
