"""Clicks through both web pages in a real browser. Run with tests/ui.sh."""
import os, re, subprocess, sys, tempfile, time, zipfile
import httpx
from playwright.sync_api import expect, sync_playwright

t, PW, SHOTS = tempfile.mkdtemp(), "correct horse battery", "/shots"
for d in ("host/docs", "plain", "targets/mnt", "storage"):
    os.makedirs(f"{t}/{d}")
EVIL = "<img src=x onerror=alert(1)>.txt"
with open(f"{t}/host/docs/{EVIL}", "w") as f:
    f.write("hello")
procs = []
def start(role, port, **env):
    procs.append(subprocess.Popen([sys.executable, "-m", "app"], env={**os.environ, "HUB_ROLE": role, "HUB_PORT": str(port), "HUB_DATA": f"{t}/{role}", **env}))
    for _ in range(100):
        try:
            return httpx.get(f"https://127.0.0.1:{port}/api/state", verify=False)
        except httpx.ConnectError:
            time.sleep(0.1)
    raise SystemExit(f"{role} did not start")

try:
    start("server", 9443, HUB_STORAGE=f"{t}/storage", HUB_HOST_ROOT=f"{t}/host", HUB_TARGETS=f"{t}/targets")
    start("client", 9444, HUB_HOST_ROOT=f"{t}/host", HUB_PLAIN=f"{t}/plain", HUB_TARGETS=f"{t}/targets")
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/chromium", args=["--no-sandbox"])
        problems = []
        def page(port, role):
            pg = b.new_context(ignore_https_errors=True, viewport={"width": 1100, "height": 900}).new_page()
            pg.set_default_timeout(12000)
            pg.on("pageerror", lambda e: problems.append(f"{role}: {e}"))
            pg.on("console", lambda m: m.type == "error" and problems.append(f"{role}: {m.text}"))
            pg.on("dialog", lambda d: (problems.append(f"{role} dialog: {d.message}"), d.dismiss()))
            pg.goto(f"https://127.0.0.1:{port}/")
            with open(f"{t}/{role}/setup-code") as f:
                pg.get_by_label("Setup code").fill(f.read())
            pg.get_by_label("Choose a password").fill(PW)
            pg.get_by_role("button", name="Finish setup").click()
            return pg
        s, c = page(9443, "server"), page(9444, "client")
        s.get_by_label("Address clients use").fill("127.0.0.1")
        s.get_by_role("button", name="Save address").click()
        expect(s.get_by_text("Ready for backups")).to_be_visible()
        s.get_by_label("Name for the new client").fill("HomeServer")
        s.get_by_role("button", name="Create pairing code").click()
        code = s.locator("code").inner_text()
        c.get_by_label("Pairing code").fill(code)
        c.get_by_role("button", name="Pair", exact=True).click()
        expect(c.get_by_role("heading", name="Recovery key")).to_be_visible(timeout=20000)
        key = c.locator("code").first.inner_text()
        c.get_by_label("Name", exact=True).fill("Docs")
        c.get_by_label("Schedule").select_option("weekly")
        c.get_by_label("Sunday").check()
        c.get_by_label("Time (").fill("03:15")
        c.get_by_role("button", name="Add", exact=True).click()
        c.get_by_role("button", name="Save job").click()
        expect(c.get_by_text("Every Sunday at 03:15")).to_be_visible()
        c.get_by_role("button", name="Edit", exact=True).click()
        c.get_by_label("Schedule").select_option("daily")
        expect(c.get_by_label("Name", exact=True)).to_have_value("Docs")
        c.screenshot(path=f"{SHOTS}/edit.png")
        c.get_by_role("button", name="Save changes").click()
        expect(c.get_by_text("Every day at 03:15")).to_be_visible()
        c.get_by_role("button", name="Back up now").click()
        expect(c.get_by_text("Last run ok")).to_be_visible(timeout=20000)
        c.screenshot(path=f"{SHOTS}/client.png", full_page=True)
        assert c.evaluate("document.querySelector('.brand img').naturalWidth") > 0, "logo did not load"
        for icon in ["/favicon.ico", *(c.evaluate("[...document.querySelectorAll('link[rel~=icon],link[rel=apple-touch-icon],link[rel=manifest]')].map(l => l.getAttribute('href'))")),
                     *(i["src"] for i in httpx.get("https://127.0.0.1:9444/static/site.webmanifest", verify=False).json()["icons"])]:
            assert httpx.get("https://127.0.0.1:9444" + icon, verify=False).status_code == 200, icon
        # A backup big enough to watch.
        os.makedirs(f"{t}/host/videos/holiday")
        with open(f"{t}/host/videos/holiday/beach.mp4", "wb") as f:
            for _ in range(36):
                f.write(os.urandom(25_000_000))
        c.reload()
        c.get_by_label("Name", exact=True).fill("Videos")
        c.locator(".item", has_text="videos/").get_by_role("button", name="Add", exact=True).click()
        c.get_by_role("button", name="Save job").click()
        live = c.locator("section", has=c.get_by_role("heading", name="Backing up now"))
        expect(c.locator("strong", has_text="Videos")).to_be_visible()
        expect(live).to_be_hidden()
        c.get_by_role("button", name="Back up now").last.click()
        expect(live.get_by_text("/videos/holiday/beach.mp4")).to_be_visible()
        expect(live.locator(".percent")).to_have_text(re.compile(r"^[1-9]\d?%$"))
        first = c.locator("progress").evaluate("p => p.value")
        c.wait_for_timeout(1000)  # let the bar finish sliding
        c.screenshot(path=f"{SHOTS}/progress.png")
        c.set_viewport_size({"width": 390, "height": 800})
        assert c.evaluate("document.documentElement.scrollWidth") <= 390, "progress card scrolls sideways on a phone"
        c.screenshot(path=f"{SHOTS}/progress-phone.png")
        c.set_viewport_size({"width": 1100, "height": 900})
        c.wait_for_function("v => document.querySelector('progress').value > v", arg=first)
        expect(live).to_be_hidden(timeout=30000)
        expect(c.get_by_text("Last run ok")).to_have_count(2)
        c.get_by_role("button", name="Edit", exact=True).last.click()
        c.evaluate("window.confirm = () => true")
        c.get_by_role("button", name="Delete job").click()
        expect(c.locator("strong", has_text="Docs")).to_be_visible()
        expect(c.locator("strong", has_text="Videos")).to_have_count(0)
        def walk(pg, folder):
            pg.get_by_role("button", name="docs/").click()
            expect(pg.get_by_text(EVIL, exact=True)).to_be_visible()
            with pg.expect_download() as d:
                pg.get_by_role("link", name="Download").click()
            assert open(d.value.path()).read() == "hello" and d.value.failure() is None
            pg.get_by_role("button", name="Restore", exact=True).click()
            pg.get_by_label("New folder").fill(folder)
            pg.get_by_role("button", name="Start restore").click()
            expect(pg.get_by_text("Finished.")).to_be_visible(timeout=20000)
            assert [f for _, _, fs in os.walk(f"{t}/targets/mnt/{folder}") for f in fs] == [EVIL]
        c.get_by_role("button", name="Browse and restore").first.click()
        walk(c, "from-client")
        expect(s.get_by_text("Docs: ok")).to_be_visible(timeout=15000)
        s.screenshot(path=f"{SHOTS}/server.png", full_page=True)
        # The client dies: everything below uses the server alone.
        c.set_viewport_size({"width": 390, "height": 800})
        assert c.evaluate("document.documentElement.scrollWidth") <= 390, "page scrolls sideways on a phone"
        c.close()
        procs[1].kill()
        s.get_by_role("button", name="Open the recovery guide").click()
        expect(s.get_by_role("heading", name="Choose how to recover")).to_be_visible()
        s.screenshot(path=f"{SHOTS}/guide.png", full_page=True)
        s.get_by_role("button", name="Back", exact=True).click()
        before = len(problems)
        s.get_by_role("button", name="Browse and restore").click()
        s.get_by_label("Recovery key for HomeServer").fill(key)
        assert all("423" in x for x in problems[before:]), problems
        del problems[before:]
        s.get_by_role("button", name="Open backups").click()
        s.get_by_label("Backup from").select_option(index=1)  # the newest is Videos
        expect(s.get_by_role("button", name="docs/")).to_be_visible()
        with s.expect_download() as d:
            s.get_by_role("link", name="ZIP").click()
        assert zipfile.is_zipfile(d.value.path())
        walk(s, "from-server")
        s.screenshot(path=f"{SHOTS}/server-restore.png", full_page=True)
        s.set_viewport_size({"width": 390, "height": 800})
        assert s.evaluate("document.documentElement.scrollWidth") <= 390, "server page scrolls sideways on a phone"
        b.close()
        assert not problems, problems
    print("UI CHECK PASSED")
finally:
    for p in procs:
        p.terminate()
    for p in procs:
        p.wait()
