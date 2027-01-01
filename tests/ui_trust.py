"""The pages for test restores, Keep forever, unusual changes, disk checks and databases. Run with tests/ui.sh."""
import os, re, subprocess, sys, tempfile, time
import httpx
from playwright.sync_api import expect, sync_playwright

t, PW, SHOTS = tempfile.mkdtemp(), "correct horse battery", "/shots"
for d in ("host/docs/many", "targets/mnt", "storage"):
    os.makedirs(f"{t}/{d}")
for i in range(700):
    with open(f"{t}/host/docs/many/{i}.txt", "w") as f:
        f.write(f"file {i}")
procs = []
def start(role, port, **env):
    procs.append(subprocess.Popen([sys.executable, "-m", "app"], env={**os.environ, "HUB_ROLE": role, "HUB_PORT": str(port), "HUB_DATA": f"{t}/{role}", "HUB_HEARTBEAT": "1",
                                                                     "HUB_HOST_ROOT": f"{t}/host", "HUB_TARGETS": f"{t}/targets", **env}))
    for _ in range(150):
        try:
            return httpx.get(f"https://127.0.0.1:{port}/api/state", verify=False)
        except httpx.ConnectError:
            time.sleep(0.1)
    raise SystemExit(f"{role} did not start")

try:
    start("server", 9443, HUB_STORAGE=f"{t}/storage")
    start("client", 9444)
    with sync_playwright() as p:
        b, problems = p.chromium.launch(executable_path="/usr/bin/chromium", args=["--no-sandbox"]), []
        def page(port, role):
            pg = b.new_context(ignore_https_errors=True, viewport={"width": 1200, "height": 900}).new_page()
            pg.set_default_timeout(15000)
            pg.on("pageerror", lambda e: problems.append(f"{role}: {e}"))
            pg.on("console", lambda m: m.type == "error" and problems.append(f"{role}: {m.text}"))
            pg.goto(f"https://127.0.0.1:{port}/")
            with open(f"{t}/{role}/setup-code") as f:
                pg.get_by_label("Setup code").fill(f.read())
            pg.get_by_label("Choose a password").fill(PW)
            pg.get_by_role("button", name="Finish setup").click()
            expect(pg.get_by_role("tab", name="Settings")).to_be_visible()
            pg.evaluate("window.confirm = () => true; window.prompt = () => 'before the move'")
            return pg
        def tab(pg, name):
            pg.get_by_role("tab", name=name, exact=True).click()
        def fits(pg, what):
            pg.set_viewport_size({"width": 390, "height": 800})
            assert pg.evaluate("document.documentElement.scrollWidth") <= 390, f"{what} scrolls sideways on a phone"
            pg.set_viewport_size({"width": 1200, "height": 900})
        s, c = page(9443, "server"), page(9444, "client")
        tab(s, "Storage")
        expect(s.get_by_text("Not checked yet")).to_be_visible()
        s.get_by_label("Address clients use").fill("127.0.0.1")
        s.get_by_role("button", name="Save address").click()
        expect(s.get_by_text("Ready for backups")).to_be_visible()
        tab(s, "Clients")
        s.get_by_label("Name for the new client").fill("HomeServer")
        s.get_by_role("button", name="Create pairing code").click()
        c.get_by_label("Pairing code").fill(s.locator("section", has=s.get_by_role("heading", name="Add a client")).locator("code").inner_text())
        c.get_by_role("button", name="Pair", exact=True).click()
        expect(c.get_by_role("heading", name="Recovery key")).to_be_visible(timeout=20000)
        # There is no Docker here, and the page has to say so.
        tab(c, "Settings")
        expect(c.get_by_text("Docker was not found on this machine.")).to_be_visible()
        tab(c, "Jobs")
        c.get_by_role("button", name="Add a job").click()
        safe = c.get_by_label("Make safe copies of databases first")
        expect(safe).to_be_checked()
        c.get_by_label("Name", exact=True).fill("Docs")
        c.locator(".pane").get_by_role("button", name="docs, folder").click()
        c.get_by_role("button", name="Add this folder").click()
        c.screenshot(path=f"{SHOTS}/trust-job.png", full_page=True)
        c.get_by_role("button", name="Save job").click()
        job = c.locator(".job")
        job.get_by_role("button", name="Edit", exact=True).click()
        expect(safe).to_be_checked()
        c.get_by_role("button", name="Back", exact=True).click()
        def back_up():
            job.get_by_role("button", name="Back up now").click()
            time.sleep(1.5)
            expect(c.get_by_text("Backing up now")).to_be_hidden(timeout=60000)
        back_up()
        expect(job.get_by_text(re.compile(r"^Restore tested .* files came back whole$"))).to_be_visible(timeout=20000)
        job.get_by_role("button", name="Test a restore").click()
        expect(c.get_by_text(re.compile(r"files were read back whole"))).to_be_visible(timeout=90000)
        expect(c.locator("#notice")).to_have_class("good")
        c.screenshot(path=f"{SHOTS}/trust-jobs.png", full_page=True)
        # Keep a backup for ever, which only the server can undo.
        job.get_by_role("button", name="Browse and restore").click()
        c.get_by_role("button", name="Keep forever").click()
        expect(c.get_by_text("This backup is kept forever: before the move.")).to_be_visible()
        assert "kept forever: before the move" in c.get_by_label("Backup from").locator("option").first.inner_text()
        c.screenshot(path=f"{SHOTS}/trust-keep.png", full_page=True)
        assert not problems, problems
        c.get_by_role("button", name="Stop keeping it").click()
        expect(c.get_by_text("only be undone on the server")).to_be_visible()
        problems[:] = [x for x in problems if "403" not in x]  # the browser notes every refusal
        fits(c, "the restore page")
        # Ransomware: every file gets another name.
        for i in range(700):
            os.rename(f"{t}/host/docs/many/{i}.txt", f"{t}/host/docs/many/{i}.txt.locked")
        c.goto("https://127.0.0.1:9444/")
        tab(c, "Jobs")
        back_up()
        expect(c.get_by_text(re.compile("700 files changed or disappeared in Docs.*on the server's page"))).to_be_visible(timeout=30000)
        s.goto("https://127.0.0.1:9443/")
        s.evaluate("window.confirm = () => true")
        tab(s, "Clients")
        odd = s.locator(".odd")
        expect(odd).to_contain_text("700 files changed or disappeared in Docs", timeout=20000)
        s.screenshot(path=f"{SHOTS}/trust-unusual.png", full_page=True)
        fits(s, "the client's card")
        odd.get_by_role("button", name="See what changed").click()
        expect(s.get_by_role("button", name="docs/", exact=True)).to_be_visible(timeout=30000)
        s.screenshot(path=f"{SHOTS}/trust-changed.png", full_page=True)
        s.get_by_role("button", name="Back", exact=True).click()
        tab(s, "Clients")
        odd.get_by_role("button", name="This is fine").click()
        expect(odd).to_have_count(0)
        s.get_by_role("button", name="Browse Docs").click()
        s.get_by_label("Backup from").select_option(index=1)
        expect(s.get_by_text("This backup is kept forever: before the move.")).to_be_visible()
        s.get_by_role("button", name="Stop keeping it").click()
        expect(s.get_by_role("button", name="Keep forever")).to_be_visible()
        s.get_by_role("button", name="Back", exact=True).click()
        # A failing disk.
        tab(s, "Storage")
        s.get_by_role("button", name="Check everything now").click()
        expect(s.get_by_text(re.compile("^HomeServer: no damage found"))).to_be_visible(timeout=40000)
        s.screenshot(path=f"{SHOTS}/trust-disk.png", full_page=True)
        pack = next(os.path.join(d, f) for d, _, fs in os.walk(f"{t}/storage") if "/data/" in d for f in fs)
        os.chmod(pack, 0o600)
        with open(pack, "r+b") as f:
            f.write(b"damage")
        s.get_by_role("button", name="Check everything now").click()
        expect(s.get_by_text(re.compile("^HomeServer: 1 damaged file"))).to_be_visible(timeout=40000)
        s.screenshot(path=f"{SHOTS}/trust-damage.png", full_page=True)
        fits(s, "the storage page")
        expect(c.get_by_text(re.compile("1 damaged file found on the server's disk"))).to_be_visible(timeout=20000)
        assert not problems, problems
    print("UI TRUST CHECK PASSED")
finally:
    for x in procs:
        x.terminate()
    for x in procs:
        x.wait()
