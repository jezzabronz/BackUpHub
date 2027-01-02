"""The packed client for Windows or Mac, against a real server on the same machine. Usage: python tests/native_check.py PROGRAM"""
import io, os, shutil, sqlite3, subprocess, sys, tempfile, time
import httpx
from PIL import Image

program, t, PW, WINDOWS = os.path.abspath(sys.argv[1]), os.path.realpath(tempfile.mkdtemp()), "correct horse battery", os.name == "nt"
here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for d in ("storage", "targets/restored", "files/sub", "files/node_modules"):
    os.makedirs(os.path.join(t, d))
files = os.path.join(t, "files")
with open(os.path.join(files, "sub", "été #1.txt"), "w", encoding="utf-8") as f:
    f.write("version one")
with open(os.path.join(files, "sub", "secret.tmp"), "w") as f:
    f.write("leave me out")
with open(os.path.join(files, "node_modules", "x.js"), "wb") as f:
    f.write(os.urandom(21 << 20))
Image.new("RGB", (900, 600), (10, 200, 30)).save(os.path.join(files, "IMG_20190714.jpg"))
live = sqlite3.connect(os.path.join(files, "live.db"))
live.execute("CREATE TABLE t(a)")
live.execute("INSERT INTO t VALUES('kea')")
live.commit()
procs = []


def shown(p):
    return f"/{p[0].upper()}/{p[3:]}".replace("\\", "/") if WINDOWS else p


def start(command, port, **env):
    procs.append(subprocess.Popen(command, cwd=here, env={**os.environ, "HUB_PORT": str(port), "HUB_HEARTBEAT": "1", "HUB_RESERVE": "0", **env}))
    c = httpx.Client(base_url=f"https://127.0.0.1:{port}/api", verify=False, timeout=90)
    for _ in range(300):
        try:
            c.get("/state")
            return c
        except httpx.TransportError:
            if procs[-1].poll() is not None:
                break
            time.sleep(0.2)
    raise SystemExit(f"{command} did not start")


def ok(r):
    assert r.status_code == 200, (r.request.url, r.status_code, r.text[:1500])
    return r.json()


def login(c, data):
    with open(os.path.join(data, "setup-code")) as f:
        code = f.read()  # Windows cannot delete a file that is still open
    ok(c.post("/setup", json={"code": code, "password": PW}))


def until(ask, done, seconds=90):
    for _ in range(seconds * 5):
        if done(x := ask()):
            return x
        time.sleep(0.2)
    raise SystemExit(f"waited too long: {x}")


try:
    s = start([sys.executable, "-m", "app"], 9443, HUB_ROLE="server", HUB_DATA=os.path.join(t, "server"), HUB_STORAGE=os.path.join(t, "storage"), HUB_TARGETS=os.path.join(t, "none"))
    data = os.path.join(t, "client")
    c = start([program], 9444, HUB_DATA=data, HUB_TARGETS=os.path.join(t, "targets"), HUB_LOG=os.path.join(t, "log.txt"))
    login(s, os.path.join(t, "server"))
    login(c, data)
    ok(s.put("/server/address", json={"address": "127.0.0.1"}))
    key = ok(c.post("/client/pair", json={"code": ok(s.post("/server/invites", json={"name": "laptop"}))["code"]}))["recovery_key"]
    overview = until(lambda: ok(c.get("/client")), lambda d: d["can_compact"])
    assert overview["native"]
    top = ok(c.get("/client/files"))
    print("top:", [x["path"] for x in top][:12])
    assert any(shown(files).startswith(x["path"]) for x in top)
    assert {"sub", "IMG_20190714.jpg"} <= {x["name"] for x in ok(c.get("/client/files", params={"path": shown(files)}))}
    assert c.get("/client/files", params={"path": shown(files) + "/../.."}).status_code == 400
    ok(c.post("/client/suggest", json={"paths": [shown(files)]}))
    found = until(lambda: ok(c.get("/client/suggest")), lambda d: d["status"] != "running")
    assert found["status"] == "ok", found
    assert [f["pattern"] for f in found["found"]] == ["node_modules"], found
    assert c.post("/client/jobs", json={"name": "x", "kind": "readable", "paths": [shown(files)]}).status_code == 400
    client = ok(s.get("/server"))["clients"][0]["id"]
    file = shown(os.path.join(files, "sub", "été #1.txt"))
    for kind in ("compact", "encrypted"):
        began = time.time()
        jid = ok(c.post("/client/jobs", json={"name": "My " + kind, "kind": kind, "paths": [shown(files)], "databases": True, "excludes": ["node_modules", shown(files) + "/sub/*.tmp"]}))["id"]
        run = ok(c.post(f"/client/jobs/{jid}/run"))["run"]
        r = until(lambda: next(x for x in ok(c.get("/client"))["runs"] if x["id"] == run), lambda r: r["status"] != "running")
        assert r["status"] == "ok", r
        proof = ok(c.get("/client"))["status"][str(jid)]["proof"]
        assert proof["ok"] and proof["compared"] >= 2, proof
        src = f"/client/sources/{jid}"
        assert [x["id"] for x in ok(c.get(src + "/snapshots"))] == [r["snapshot"]]
        names = [x["path"] for x in ok(c.get(f"{src}/{r['snapshot']}/files", params={"path": shown(files) + "/sub"}))]
        assert names == [file], names
        assert "node_modules" not in {x["name"] for x in ok(c.get(f"{src}/{r['snapshot']}/files", params={"path": shown(files)}))}
        assert c.get(f"{src}/{r['snapshot']}/download", params={"path": file}).text == "version one"
        assert [f["path"] for f in ok(c.get(src + "/search", params={"q": "été"}))["files"]] == [file]
        album = ok(c.get(src + "/photos", params={"month": "2019-07"}))["photos"]
        small = c.get(f"{src}/{album[0]['snapshot']}/thumb", params={"path": album[0]["path"]})
        assert small.status_code == 200 and Image.open(io.BytesIO(small.content)).size == (320, 213), small.text[:300]
        # The safe copy of the database is in the backup as well.
        assert ok(c.get(src + "/search", params={"q": "exports live"}))["files"], "no safe copy"
        ok(c.post(f"{src}/{r['snapshot']}/restore", json={"path": file, "target": "restored", "folder": kind}))
        done = until(lambda: ok(c.get("/restores"))[0], lambda r: r["status"] != "running")
        assert done["status"] == "ok", done
        back = [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(t, "targets", "restored", kind)) for f in fs]
        assert len(back) == 1 and open(back[0], encoding="utf-8").read() == "version one", back
        # The same on the server's page.
        there = f"/server/sources/{client}"
        if kind == "encrypted":
            ok(s.post(there + "/unlock", json={"recovery_key": key}))
        else:
            there += "." + until(lambda: ok(s.get("/server"))["clients"][0]["readable"], bool)[0]["id"]
        snaps = ok(s.get(there + "/snapshots"))
        print(kind, snaps[0]["paths"], round(time.time() - began, 1), "s")
        assert s.get(f"{there}/{snaps[0]['id']}/download", params={"path": file}).text == "version one"
        assert [x["path"] for x in ok(s.get(f"{there}/{snaps[0]['id']}/files", params={"path": shown(files) + "/sub"}))] == [file]
    problems = ok(c.get("/client"))["problems"]
    print("problems:", problems, "disk:", shutil.disk_usage(t))
    # The disk of a test machine may really be nearly full.
    assert [p for p in problems if "% full" not in p] == [], problems
    page = httpx.get("https://127.0.0.1:9444/static/app.js", verify=False)
    assert page.status_code == 200 and len(page.text) > 50000
    # The tray icon may look and start backups without signing in. Web pages may not.
    stranger, tray = httpx.Client(base_url=c.base_url, verify=False), {"X-BackUpHub": "tray"}
    assert stranger.get("/tray").status_code == 403 and stranger.post("/tray/run").status_code == 403
    shown_now = ok(stranger.get("/tray", headers=tray))
    assert shown_now["jobs"] == 2 and shown_now["problems"] == len(problems) and time.time() - shown_now["last"] < 300, shown_now
    runs = len(ok(c.get("/client"))["runs"])
    ok(stranger.post("/tray/run", headers=tray))
    until(lambda: ok(c.get("/client"))["runs"], lambda r: len(r) == runs + 2 and all(x["status"] == "ok" for x in r))
    # The window itself.
    sys.path.insert(0, here)
    from app import certs
    certs.create(os.path.join(t, "wrong.crt"), os.path.join(t, "wrong.key"), "backuphub")
    window = {**os.environ, "HUB_PORT": "9444", "HUB_DESKTOP": os.path.join(t, "desktop"), "PASSWORD": PW, "EXPECT": "version one",
              "LINK": f"/api/client/sources/{jid}/{r['snapshot']}/download?" + str(httpx.QueryParams(path=file))}
    for more in ({"HUB_CERT": os.path.join(data, "web.crt")}, {"HUB_CERT": os.path.join(data, "web.crt"), "FAKE": os.path.join(t, "wrong")}):
        subprocess.run([sys.executable, os.path.join(here, "tests", "desktop_check.py")], env={**window, **more}, check=True, timeout=150)
    print("NATIVE CHECK PASSED")
except BaseException:
    log = os.path.join(t, "log.txt")
    print("The client's log:\n" + (open(log, encoding="utf-8", errors="replace").read()[-6000:] if os.path.exists(log) else "none"))
    raise
finally:
    for p in procs:
        p.terminate()
    for p in procs:
        p.wait(20)
