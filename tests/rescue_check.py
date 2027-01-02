"""Drives the machines of tests/rescue.sh through their web pages' own addresses."""
import re, time
import httpx

PW = "correct horse battery"


def ok(r):
    assert r.status_code == 200, (str(r.request.url), r.status_code, r.text[:1500])
    return r.json()


def machine(port, code, seconds=60):
    c = httpx.Client(base_url=f"https://127.0.0.1:{port}/api", verify=False, timeout=120)
    for _ in range(seconds):
        try:
            ok(c.get("/state"))
            break
        except (httpx.TransportError, AssertionError):
            time.sleep(1)
    else:
        raise SystemExit(f"nothing on port {port}")
    ok(c.post("/setup", json={"code": code(), "password": PW}))
    return c


def until(ask, done, seconds):
    for _ in range(seconds):
        if done(x := ask()):
            return x
        time.sleep(1)
    raise SystemExit(f"waited too long: {x}")


def on_screen():
    with open("/w/stick.log", errors="replace") as f:
        return re.findall(r"Setup code:\s+([0-9a-f]{16})", f.read())[-1]


s, c = machine(9443, lambda: open("/w/server/setup-code").read()), machine(9444, lambda: open("/w/client/setup-code").read())
ok(s.put("/server/address", json={"address": "10.0.2.2"}))
key = ok(c.post("/client/pair", json={"code": ok(s.post("/server/invites", json={"name": "machine"}))["code"]}))["recovery_key"]
until(lambda: ok(c.get("/client")), lambda d: d["can_compact"], 90)
whole = ok(c.get("/client/machine"))
print("left out:", whole["excludes"][-8:], whole["disks"])
snaps = {}
for kind in ("encrypted", "compact"):
    jid = ok(c.post("/client/jobs", json={"name": "Whole " + kind, "kind": kind, "paths": whole["paths"], "excludes": whole["excludes"]}))["id"]
    began, run = time.time(), ok(c.post(f"/client/jobs/{jid}/run"))["run"]
    r = until(lambda: next(x for x in ok(c.get("/client"))["runs"] if x["id"] == run), lambda r: r["status"] != "running", 300)
    assert r["status"] == "ok", r
    snaps[kind] = r["snapshot"]
    print(kind, "backup took", round(time.time() - began), "s")
cid = ok(s.get("/server"))["clients"][0]["id"]
code = ok(s.post(f"/server/clients/{cid}/replace"))["code"]
stick = machine(8843, on_screen, 180)
print("the stick is up")
assert ok(stick.get("/rescue"))["uefi"]
ok(stick.post("/client/pair", json={"code": code, "recovery_key": key}))
d = until(lambda: ok(stick.get("/rescue")), lambda d: d["disks"], 20)
print("disks:", d["disks"])
assert len(d["disks"]) == 1, "the stick itself must not be offered"
sources = until(lambda: ok(stick.get("/rescue/sources")), lambda l: len(l) == 2, 30)
print([(x["name"], x["kind"], x["whole"]) for x in sources])
assert all(x["whole"] for x in sources)
disk = d["disks"][0]["id"]
assert stick.post("/rescue/start", json={"disk": "/dev/sda9", "base": {"src": "remote", "snapshot": snaps["encrypted"]}}).status_code == 400
for name in ("Whole encrypted", "Whole compact"):  # the second one over the first, as when trying again
    src = next(x for x in sources if x["name"] == name)
    began = time.time()
    ok(stick.post("/rescue/start", json={"disk": disk, "base": {"src": src["src"], "snapshot": src["snapshots"][0]["id"]}}))
    assert stick.post("/rescue/start", json={"disk": disk, "base": {"src": src["src"], "snapshot": src["snapshots"][0]["id"]}}).status_code == 409
    state = until(lambda: ok(stick.get("/rescue"))["state"], lambda x: x["status"] != "running", 400)
    print(name, state, round(time.time() - began), "s")
    assert state["status"] == "ok", state
    assert len(state["notes"]) == 1 and "/data was on another disk" in state["notes"][0], state
ok(stick.post("/rescue/restart"))
