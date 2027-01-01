"""Clicks through both web pages in a real browser. Run with tests/ui.sh."""
import struct
import zlib
import os, re, sqlite3, subprocess, sys, tempfile, time, zipfile
import httpx
from playwright.sync_api import expect, sync_playwright

t, PW, SHOTS = tempfile.mkdtemp(), "correct horse battery", "/shots"
for d in ("host/docs", "targets/mnt", "storage", "storage2"):
    os.makedirs(f"{t}/{d}")
EVIL = "<img src=x onerror=alert(1)>.txt"
with open(f"{t}/host/docs/{EVIL}", "w") as f:
    f.write("hello")
procs = []
def start(role, port, **env):
    env.setdefault("HUB_HEARTBEAT", "5")
    procs.append(subprocess.Popen([sys.executable, "-m", "app"], env={**os.environ, "HUB_ROLE": role, "HUB_PORT": str(port), "HUB_DATA": f"{t}/{role}", **env}))
    for _ in range(100):
        try:
            return httpx.get(f"https://127.0.0.1:{port}/api/state", verify=False)
        except httpx.ConnectError:
            time.sleep(0.1)
    raise SystemExit(f"{role} did not start")

try:
    start("server", 9443, HUB_STORAGE=f"{t}/storage", HUB_HOST_ROOT=f"{t}/host", HUB_TARGETS=f"{t}/targets")
    start("client", 9444, HUB_HOST_ROOT=f"{t}/host", HUB_TARGETS=f"{t}/targets")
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
        def tab(pg, name):
            t = pg.get_by_role("tab", name=name, exact=True)
            t.click()
            expect(t).to_have_attribute("aria-selected", "true")
            expect(pg.get_by_role("tabpanel")).to_have_count(1)
        def new_job(pg):
            tab(pg, "Jobs")
            pg.get_by_role("button", name="Add a job").click()
        def add(pg, folder):
            """Chooses a folder to back up: open it, then add it."""
            pg.locator(".pane").get_by_role("button", name=folder + ", folder").click()
            pg.get_by_role("button", name="Add this folder").click()
        s, c = page(9443, "server"), page(9444, "client")
        tab(s, "Storage")
        s.get_by_label("Address clients use").fill("127.0.0.1")
        s.get_by_role("button", name="Save address").click()
        expect(s.get_by_text("Ready for backups")).to_be_visible()
        tab(s, "Clients")
        s.get_by_label("Name for the new client").fill("HomeServer")
        s.get_by_label("Quota in GiB").fill("5")
        s.get_by_role("button", name="Create pairing code").click()
        code = s.locator("section", has=s.get_by_role("heading", name="Add a client")).locator("code").inner_text()
        c.get_by_label("Pairing code").fill(code)
        c.get_by_role("button", name="Pair", exact=True).click()
        expect(c.get_by_role("heading", name="Recovery key")).to_be_visible(timeout=20000)
        key = c.locator("code").first.inner_text()
        for pg in (s, c):
            expect(pg.locator("#version")).to_have_text(re.compile(r"^v\d+\.\d+\.\d+$"))
            assert pg.get_by_role("link", name="GitHub").get_attribute("href") == "https://github.com/jezzabronz/BackUpHub"
        new_job(c)
        c.get_by_label("Name", exact=True).fill("Docs")
        expect(c.get_by_label("Storage", exact=True)).to_have_value("compact")
        c.screenshot(path=f"{SHOTS}/compact-job.png", full_page=True)
        c.get_by_label("Storage", exact=True).select_option("encrypted")
        c.get_by_label("Schedule").select_option("weekly")
        c.get_by_label("Sunday").check()
        c.get_by_label("Time (").fill("03:15")
        add(c, "docs")
        c.get_by_role("button", name="Save job").click()
        expect(c.get_by_text("Every Sunday at 03:15")).to_be_visible()
        c.get_by_role("button", name="Edit", exact=True).click()
        c.get_by_label("Schedule").select_option("daily")
        expect(c.get_by_label("Name", exact=True)).to_have_value("Docs")
        expect(c.get_by_label("Also unencrypt")).to_be_hidden()
        c.get_by_label("Storage", exact=True).select_option("readable")
        expect(c.get_by_label("Also unencrypt")).to_be_checked()
        c.screenshot(path=f"{SHOTS}/edit.png")
        c.get_by_label("Storage", exact=True).select_option("encrypted")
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
        expect(c.get_by_role("tab", name="Jobs")).to_have_attribute("aria-selected", "true")  # a reload stays on the same tab
        new_job(c)
        c.get_by_label("Name", exact=True).fill("Videos")
        c.get_by_label("Storage", exact=True).select_option("encrypted")
        add(c, "videos")
        c.get_by_role("button", name="Save job").click()
        live = c.locator("section", has=c.get_by_role("heading", name="Backing up now"))
        expect(c.locator("strong", has_text="Videos")).to_be_visible()
        expect(live).to_be_hidden()
        c.get_by_role("button", name="Back up now").last.click()
        expect(live.get_by_text("/videos/holiday/beach.mp4")).to_be_visible()
        expect(live.locator(".percent")).to_have_text(re.compile(r"^[1-9]\d?%$"))
        first = live.locator("progress").evaluate("p => p.value")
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
            expect(pg.get_by_role("heading", name="Restore from")).to_be_visible(timeout=15000)
            pg.get_by_role("button", name="docs, folder").click()
            # What can be done with a file only shows once it is clicked.
            expect(pg.get_by_role("button", name="Restore this folder")).to_be_visible()
            expect(pg.get_by_role("button", name="Restore", exact=True)).to_have_count(0)
            pg.locator(".entry", has_text=EVIL).click()
            with pg.expect_download() as d:
                pg.get_by_role("link", name="Download", exact=True).click()
            assert open(d.value.path()).read() == "hello" and d.value.failure() is None
            pg.get_by_role("button", name="Restore", exact=True).click()
            pg.get_by_label("New folder").fill(folder)
            pg.get_by_role("button", name="Start restore").click()
            expect(pg.get_by_text(re.compile(rf"^Finished\..*mnt/{folder}$"))).to_be_visible(timeout=20000)
            assert [f for _, _, fs in os.walk(f"{t}/targets/mnt/{folder}") for f in fs] == [EVIL]
        new_job(c)
        c.get_by_label("Name", exact=True).fill("Notes")
        c.get_by_label("Storage", exact=True).select_option("readable")
        add(c, "docs")
        c.screenshot(path=f"{SHOTS}/readable.png", full_page=True)
        c.get_by_role("button", name="Save job").click()
        expect(c.get_by_text("Readable, on the server: /docs")).to_be_visible()
        c.get_by_role("button", name="Back up now").last.click()
        expect(c.get_by_text("Last run ok")).to_have_count(2, timeout=20000)
        c.get_by_role("button", name="Browse all backups").click()
        c.get_by_role("button", name="Browse Notes").click()
        expect(c.get_by_role("button", name="docs, folder")).to_be_visible()
        c.get_by_role("button", name="Back", exact=True).click()
        c.get_by_role("button", name="Back", exact=True).click()
        c.get_by_role("button", name="Browse and restore").first.click()
        walk(c, "from-client")
        # A web page from a backup is shown, but its script must not run.
        with open(f"{t}/host/docs/page.html", "w") as f:
            f.write("<title>safe</title><p>shown</p><script>document.title = 'ran'</script>")
        # A file that was replaced and then deleted: find it, and get the older version back.
        c.get_by_role("button", name="Back", exact=True).click()
        for text in ("first", "second!", None):
            if text:
                with open(f"{t}/host/docs/report.txt", "w") as f:
                    f.write(text)
            else:
                os.remove(f"{t}/host/docs/report.txt")
                os.remove(f"{t}/host/docs/page.html")
            time.sleep(1.1)
            state = lambda: c.evaluate("() => fetch('/api/client').then(r => r.json())")["runs"]
            last = state()[0]["id"]
            c.get_by_role("button", name="Back up now").last.click()
            for _ in range(75):
                run = state()[0]
                if run["id"] != last and run["status"] != "running":
                    break
                time.sleep(0.2)
            assert run["id"] != last and run["status"] == "ok", run
        c.get_by_role("button", name="Browse and restore").last.click()
        # The trash can, by way of the tree.
        tree = c.get_by_role("navigation", name="Folders")
        tree.get_by_role("button", name="Trash can", exact=False).last.click()
        c.locator(".pane").get_by_role("button", name="docs, folder").click()
        gone = c.locator(".pane .entry", has_text="report.txt")
        expect(gone).to_be_visible()
        expect(c.locator(".pane .entry", has_text="page.html")).to_be_visible()
        c.screenshot(path=f"{SHOTS}/trash.png", full_page=True)
        gone.click()
        c.get_by_role("button", name="Restore", exact=True).click()
        c.get_by_label("New folder").fill("from-trash")
        c.get_by_role("button", name="Start restore").click()
        expect(c.get_by_text(re.compile(r"^Finished\..*mnt/from-trash$"))).to_be_visible(timeout=20000)
        assert [open(os.path.join(d, f)).read() for d, _, fs in os.walk(f"{t}/targets/mnt/from-trash") for f in fs] == ["second!"]
        tree.get_by_role("button", name="Backup", exact=True).click()
        tree.get_by_role("button", name="docs", exact=True).first.click()
        expect(c.locator(".pane").get_by_text(EVIL, exact=True)).to_be_visible()
        c.locator(".entry", has_text=EVIL).click()
        c.screenshot(path=f"{SHOTS}/explorer.png", full_page=True)
        # Icons instead of a list, remembered for next time.
        c.get_by_role("button", name="Icons").click()
        expect(c.locator(".files.icons .entry").first).to_be_visible()
        c.screenshot(path=f"{SHOTS}/icons.png", full_page=True)
        c.get_by_role("button", name="Recently changed files").click()
        c.get_by_role("button", name="Back", exact=True).click()
        c.get_by_role("button", name="Browse and restore").last.click()
        expect(c.locator(".files.icons .entry").first).to_be_visible()
        c.get_by_role("button", name="List", exact=True).click()
        expect(c.locator(".files.icons")).to_have_count(0)
        c.get_by_role("button", name="Recently changed files").click()
        expect(c.get_by_text("2 changed files, latest")).to_be_visible(timeout=10000)
        c.get_by_role("button", name="docs/").click()
        expect(c.get_by_text("Deleted", exact=True)).to_have_count(2)
        c.get_by_role("button", name="report.txt").click()
        expect(c.locator(".version")).to_have_count(2)
        c.screenshot(path=f"{SHOTS}/versions.png", full_page=True)
        with c.expect_popup() as shown:
            c.evaluate("""() => fetch('/api/client').then(r => r.json()).then(d => {
                const job = d.runs[0].job, snap = d.runs[1].snapshot;
                window.open('/api/client/sources/' + job + '/' + snap + '/download?show=true&path=/docs/page.html'); })""")
        expect(shown.value.get_by_text("shown")).to_be_visible()
        assert shown.value.title() == "safe", "a script from a backup ran"
        problems[:] = [x for x in problems if "sandboxed" not in x]  # the browser says that it blocked the script
        shown.value.close()
        c.get_by_label("Find by name").fill("nothing like this")
        c.get_by_label("Find by name").press("Enter")
        expect(c.get_by_text("No matching changes")).to_be_visible()
        c.locator(".version").last.get_by_role("button", name="Open").click()
        expect(c.get_by_role("dialog").get_by_text("first", exact=True)).to_be_visible()
        expect(c.get_by_role("button", name="Next")).to_have_count(0)
        c.get_by_role("dialog").get_by_role("button", name="Close").click()
        # What changed since the version before, as in a code review. The oldest has nothing to compare with.
        expect(c.get_by_role("button", name="Compare with previous")).to_have_count(1)
        c.locator(".version").first.get_by_role("button", name="Compare with previous").click()
        expect(c.locator(".diff .removed .code")).to_have_text("first")
        expect(c.locator(".diff .added .code")).to_have_text("second!")
        c.keyboard.press("Escape")
        c.locator(".version").last.get_by_role("button", name="Restore this version").click()
        c.get_by_label("New folder").fill("older")
        c.get_by_role("button", name="Start restore").click()
        expect(c.get_by_text(re.compile(r"^Finished\..*mnt/older$"))).to_be_visible(timeout=20000)
        assert [open(os.path.join(d, f)).read() for d, _, fs in os.walk(f"{t}/targets/mnt/older") for f in fs] == ["first"]
        tab(s, "Clients")
        expect(s.get_by_text("Docs: ok")).to_be_visible(timeout=15000)
        # Quotas and graphs, with a made-up fortnight of history.
        now, G = int(time.time() // 3600), 1 << 30
        with sqlite3.connect(f"{t}/server/server.db", timeout=10) as db:
            cid = db.execute("SELECT id FROM clients").fetchone()[0]
            db.executemany("INSERT OR REPLACE INTO history VALUES(?,?,?)", [(who, now - h, int(n * G)) for h in range(1, 336) for who, n in ((cid, 4.2 - h // 24 * .25), ("", 200 - h / 24))])
        c.reload()
        for pg, tag in ((s, "server"), (c, "client")):
            tab(pg, "Settings")
            remote = pg.locator("section", has=pg.get_by_role("heading", name="Remote access"))
            remote.get_by_text("How to get a key").click()
            expect(remote.get_by_text(f"choose tag:backuphub-{tag}")).to_be_visible()
            expect(remote.get_by_role("button", name="Connect to Tailscale")).to_be_visible()
            remote.screenshot(path=f"{SHOTS}/remote-{tag}.png")
        tab(c, "Overview")
        ring = c.locator("section", has=c.get_by_role("heading", name="What uses the space"))
        expect(ring.get_by_text("of 5.0 GiB used")).to_be_visible(timeout=15000)
        expect(ring.locator(".share li .name")).to_have_text(["Encrypted backups", "Notes", "Trash can"])
        ring.locator(".share li").nth(1).hover()
        expect(ring.locator(".share li.dim")).to_have_count(2)
        expect(c.locator(".bars .fill")).to_have_count(2)
        expect(c.get_by_role("img", name=re.compile("All OK, [1-9]"))).to_have_count(2)
        for width in (390, 1100, 2560):
            c.set_viewport_size({"width": width, "height": 900})
            assert c.evaluate("document.documentElement.scrollWidth") <= width, f"scrolls sideways at {width}"
            c.screenshot(path=f"{SHOTS}/overview-{width}.png", full_page=True)
        c.set_viewport_size({"width": 1100, "height": 900})
        c.get_by_role("tab", name="Overview").press("ArrowRight")
        expect(c.get_by_role("tab", name="Explorer")).to_be_focused()
        # The client's own backups as folders, without being asked for a key.
        c.get_by_role("button", name="Encrypted backups, folder").click()
        c.get_by_role("button", name="Docs, folder", exact=True).click()
        c.get_by_role("button", name="docs, folder", exact=True).click()
        c.locator(".entry", has_text=EVIL).click()
        expect(c.get_by_role("button", name="Older versions")).to_be_visible()
        c.screenshot(path=f"{SHOTS}/explorer-client.png", full_page=True)
        tab(c, "History")
        expect(c.get_by_role("cell", name="Notes").first).to_be_visible()
        tab(c, "Overview")
        mine = c.locator("section", has=c.get_by_role("heading", name="Space used over time"))
        expect(mine.locator("svg")).to_have_count(1)
        mine.locator("svg").hover(position={"x": 300, "y": 80})
        mine.screenshot(path=f"{SHOTS}/quota-client.png")
        mine.get_by_text("Show as a table").click()
        expect(mine.get_by_role("row").nth(10)).to_be_visible()
        s.reload()
        tab(s, "Overview")
        expect(s.locator("#panel-overview svg")).to_have_count(2)
        tab(s, "Storage")
        expect(s.locator("#panel-storage svg")).to_have_count(1)
        tab(s, "Clients")
        s.screenshot(path=f"{SHOTS}/server.png", full_page=True)
        s.emulate_media(color_scheme="dark")
        s.screenshot(path=f"{SHOTS}/server-dark.png", full_page=True)
        s.emulate_media(color_scheme="light")
        s.get_by_role("button", name="Old backups", exact=True).click()
        s.get_by_role("button", name="Show what would be deleted").click()
        expect(s.get_by_text("0 of ")).to_be_visible()
        s.screenshot(path=f"{SHOTS}/old-backups.png", full_page=True)
        s.get_by_label("Delete old backups automatically").uncheck()
        s.get_by_role("button", name="Save", exact=True).click()
        s.get_by_role("button", name="Quota and privacy").click()
        expect(s.get_by_label("Quota in GiB")).to_have_value("5")
        s.get_by_label("Quota in GiB").fill("0.5")
        s.get_by_role("button", name="Save", exact=True).click()
        expect(s.get_by_text("Full: new backups have stopped")).to_be_visible()
        s.screenshot(path=f"{SHOTS}/server-full.png", full_page=True)
        # The client dies: everything below uses the server alone.
        c.set_viewport_size({"width": 390, "height": 800})
        assert c.evaluate("document.documentElement.scrollWidth") <= 390, "page scrolls sideways on a phone"
        c.close()
        procs[1].kill()
        tab(s, "Recovery")
        expect(s.get_by_role("heading", name="Choose how to recover")).to_be_visible()
        s.screenshot(path=f"{SHOTS}/guide.png", full_page=True)
        tab(s, "Clients")
        s.get_by_role("button", name="Browse encrypted backups").click()
        s.get_by_label("Recovery key for HomeServer").fill(key)
        s.get_by_role("button", name="Open backups").click()
        s.get_by_label("Backup from").select_option(index=1)  # the newest is Videos
        expect(s.get_by_role("button", name="docs, folder")).to_be_visible()
        with s.expect_download() as d:
            s.get_by_role("link", name="Download as ZIP").click()
        assert zipfile.is_zipfile(d.value.path())
        walk(s, "from-server")
        s.screenshot(path=f"{SHOTS}/server-restore.png", full_page=True)
        # Deleting asks for a typed word, and anything else changes nothing.
        s.get_by_role("button", name="Delete encrypted backups").click()
        expect(s.get_by_role("button", name="Delete these").first).to_be_visible()
        s.screenshot(path=f"{SHOTS}/delete.png", full_page=True)
        rows = s.get_by_role("button", name="Delete these").count()
        s.evaluate("window.prompt = () => 'no'")
        s.get_by_role("button", name="Delete these").first.click()
        expect(s.get_by_role("button", name="Delete these")).to_have_count(rows)
        s.evaluate("window.prompt = () => 'DELETE'")
        s.get_by_role("button", name="Delete these").first.click()
        expect(s.get_by_role("button", name="Delete these")).to_have_count(rows - 1, timeout=15000)
        s.get_by_role("button", name="Back", exact=True).click()
        # The key is asked for every time, however the backups were left, and the server itself has locked them.
        snapshots = "async () => { const d = await (await fetch('/api/server')).json(); return (await fetch('/api/server/sources/' + d.clients[0].id + '/snapshots')).status; }"
        for leave in ("button", "reload", "elsewhere"):
            s.get_by_role("button", name="Browse encrypted backups").click()
            s.get_by_label("Recovery key for HomeServer").fill(key)
            s.get_by_role("button", name="Open backups").click()
            expect(s.get_by_label("Backup from")).to_be_visible()
            assert s.evaluate(snapshots) == 200
            if leave == "button":
                s.get_by_role("button", name="Lock and go back").click()
            elif leave == "reload":
                s.reload()
            else:
                s.goto("about:blank")
                s.go_back()
            expect(s.get_by_role("button", name="Browse encrypted backups")).to_be_visible()
            before = len(problems)
            assert s.evaluate(snapshots) == 423, leave
            s.wait_for_timeout(200)
            assert all("423" in x for x in problems[before:]), problems
            del problems[before:]
        s.get_by_role("button", name="Browse encrypted backups").click()
        expect(s.get_by_label("Recovery key for HomeServer")).to_have_value("")
        s.get_by_role("button", name="Back", exact=True).click()
        # The Explorer tab: machines, then backups, then files. Encrypted ones ask each time they are entered.
        tab(s, "Explorer")
        s.get_by_role("button", name="HomeServer, folder").click()
        s.screenshot(path=f"{SHOTS}/explorer-machine.png", full_page=True)
        for again in (False, True):
            s.get_by_role("button", name="Encrypted backups, folder").click()
            expect(s.get_by_label("Recovery key for HomeServer")).to_have_value("")
            s.screenshot(path=f"{SHOTS}/explorer-locked.png", full_page=True)
            s.get_by_label("Recovery key for HomeServer").fill(key)
            s.get_by_role("button", name="Unlock").click()
            s.locator(".entry").first.click()
            expect(s.get_by_label("Files as they were on")).to_be_visible()
            assert s.evaluate(snapshots) == 200
            if again:  # leaving by another tab
                tab(s, "Storage")
                expect(s.locator("#panel-explorer .unlock")).to_have_count(0)
                s.wait_for_timeout(700)
            else:  # leaving by another folder
                s.locator(".crumbs").get_by_role("button", name="HomeServer").click()
                expect(s.get_by_role("button", name="Encrypted backups, folder")).to_be_visible()
                s.wait_for_timeout(700)
            before = len(problems)
            assert s.evaluate(snapshots) == 423, again
            s.wait_for_timeout(200)
            assert all("423" in x for x in problems[before:]), problems
            del problems[before:]
            assert s.locator(".tree").get_by_role("button", name="Docs", exact=True).count() == 0
            expect(s.get_by_label("Files as they were on")).to_have_count(0)
            if again:
                tab(s, "Explorer")
        # Files to look at, put straight into the newest readable backup and taken out again below.
        src = s.evaluate("async () => { const c = (await (await fetch('/api/server')).json()).clients[0]; return [c.id, c.readable.find(b => b.name === 'Notes').id]; }")
        latest = s.evaluate("async src => (await (await fetch('/api/server/sources/' + src.join('.') + '/snapshots')).json())[0].id", src)
        newest = next(d for d, _, _ in os.walk(f"{t}/storage/readable") if d.endswith(f"/{latest}/docs") and src[0] in d and src[1] in d)
        def png(color):
            part = lambda k, d: struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d))
            return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", 900, 600, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress((b"\0" + bytes(color) * 900) * 600)) + part(b"IEND", b"")
        def pdf():
            text, out, at = b"BT /F1 40 Tf 60 700 Td (A page from a backup) Tj ET", b"%PDF-1.4\n", []
            for i, x in enumerate((b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>", b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
                                   b"<</Length %d>>stream\n%s\nendstream" % (len(text), text), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"), 1):
                at.append(len(out))
                out += b"%d 0 obj%s endobj\n" % (i, x)
            return out + b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % n for n in at) + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % len(out)
        extras = {"a.png": png((200, 90, 30)), "b.png": png((30, 120, 200)), "c.png": png((40, 150, 90)), "broken.jpg": b"not a picture", "long.txt": b"line of text\n" * 200000, "fake.txt": b"\0\1\2" * 50,
                  "page.html": b"<title>t</title><p>page shown</p><script>parent.document.title = 'ran'</script>", "paper.pdf": pdf()}
        # A program with two older versions, in the two backups before the newest.
        others = s.evaluate("async src => (await (await fetch('/api/server/sources/' + src.join('.') + '/snapshots')).json()).map(x => x.id)", src)[1:3]
        code = [f"line {n}" for n in range(1, 81)]
        texts = [code, [*code[:39], "line 40, now longer", *code[40:60], *code[62:], "<b>new</b> last line"]]
        for folder, lines in zip((newest, *(newest.replace(latest, o) for o in others)), (texts[1], texts[0], code[:10])):
            with open(f"{folder}/program.py", "w") as f:
                f.write("\n".join(lines) + "\n")
            os.utime(f"{folder}/program.py", (time.time() - len(lines),) * 2)
        for name, data in extras.items():
            with open(f"{newest}/{name}", "wb") as f:
                f.write(data)
        s.get_by_role("button", name="Notes, folder").click()
        s.get_by_role("button", name="docs, folder").click()
        box, entry = s.get_by_role("dialog"), lambda name: s.locator(".pane .entry", has_text=name)
        photo = lambda name: s.wait_for_function("n => { const i = document.querySelector('.stage img'); return i && i.alt === n && i.naturalWidth === 900; }", arg=name)
        entry("a.png").click()
        s.get_by_role("button", name="Open", exact=True).click()
        photo("a.png")
        expect(box.get_by_text("1 of 4")).to_be_visible()  # only the pictures
        s.screenshot(path=f"{SHOTS}/viewer-photo.png")
        box.get_by_role("button", name="Next").click()
        photo("b.png")
        s.keyboard.press("ArrowRight")
        expect(box.get_by_text("could not show this file")).to_be_visible()  # broken.jpg
        s.keyboard.press("ArrowRight")
        photo("c.png")
        s.keyboard.press("ArrowRight")
        photo("a.png")  # and round again
        box.get_by_role("button", name="Previous").click()
        photo("c.png")
        s.keyboard.press("Escape")
        expect(box).to_have_count(0)
        entry("long.txt").dblclick()
        expect(box.get_by_text("Only the start is shown")).to_be_visible()
        assert 1 << 20 <= s.evaluate("document.querySelector('.stage pre').textContent.length") < 2400000
        s.screenshot(path=f"{SHOTS}/viewer-text.png")
        s.keyboard.press("Escape")
        entry("program.py").dblclick()
        expect(box.get_by_text("line 80")).to_be_visible()
        box.get_by_role("button", name="Compare with previous").click()
        expect(box.get_by_text("2 lines added")).to_be_visible()
        expect(box.get_by_text("3 lines removed")).to_be_visible()
        expect(s.locator(".diff .removed .code")).to_have_text(["line 40", "line 61", "line 62"])
        expect(s.locator(".diff .added .code")).to_have_text(["line 40, now longer", "<b>new</b> last line"])
        expect(s.locator(".diff mark").last).to_have_text(", now longer")
        s.screenshot(path=f"{SHOTS}/compare.png")
        expect(s.locator(".diff").get_by_text("line 20", exact=True)).to_have_count(0)
        box.get_by_role("button", name="Show 36 lines that did not change").click()
        expect(s.locator(".diff").get_by_text("line 20", exact=True)).to_be_visible()
        box.get_by_label("Compared with the version from").select_option(index=1)
        expect(box.get_by_text("69 lines added")).to_be_visible()
        s.set_viewport_size({"width": 390, "height": 800})
        s.screenshot(path=f"{SHOTS}/compare-phone.png")
        s.set_viewport_size({"width": 1100, "height": 900})
        box.get_by_role("button", name="Show the file").click()
        expect(box.get_by_role("button", name="Compare with previous")).to_be_visible()
        s.keyboard.press("ArrowRight")  # a file without an older version
        expect(box.get_by_text("program.py")).to_have_count(0)
        s.wait_for_timeout(1000)
        expect(box.get_by_role("button", name="Compare with previous")).to_have_count(0)
        s.keyboard.press("Escape")
        before = len(problems)
        entry("fake.txt").dblclick()
        expect(box.get_by_text("This file is not text")).to_be_visible()
        s.keyboard.press("Escape")
        s.wait_for_timeout(200)
        assert all("415" in x for x in problems[before:]), problems
        del problems[before:]
        entry("page.html").dblclick()
        expect(s.frame_locator(".stage iframe").get_by_text("page shown")).to_be_visible()
        s.wait_for_timeout(300)
        assert s.title() == "BackUpHub", "a script from a backup ran"
        assert all("sandboxed" in x for x in problems[before:]), problems
        del problems[before:]
        s.keyboard.press("Escape")
        entry("paper.pdf").dblclick()
        expect(s.locator(".stage.pdf iframe")).to_have_count(1)
        s.wait_for_timeout(1500)
        s.screenshot(path=f"{SHOTS}/viewer-pdf.png")
        box.get_by_role("button", name="Close").click()
        s.set_viewport_size({"width": 390, "height": 800})
        entry("a.png").dblclick()
        photo("a.png")
        s.screenshot(path=f"{SHOTS}/viewer-phone.png")
        s.keyboard.press("Escape")
        s.set_viewport_size({"width": 1100, "height": 900})
        for name in extras:
            os.remove(f"{newest}/{name}")
        for folder in (newest, *(newest.replace(latest, o) for o in others)):
            os.remove(f"{folder}/program.py")
        s.locator(".entry", has_text=EVIL).click()
        with s.expect_download() as d:
            s.get_by_role("link", name="Download", exact=True).click()
        assert open(d.value.path()).read() == "hello"
        s.get_by_role("button", name="Restore", exact=True).click()
        s.get_by_label("New folder").fill("from-explorer")
        s.get_by_role("button", name="Start restore").click()
        expect(s.get_by_text(re.compile(r"^Finished\..*mnt/from-explorer$"))).to_be_visible(timeout=20000)
        for width in (390, 1100, 2560):
            s.set_viewport_size({"width": width, "height": 900 if width < 2000 else 1440})
            assert s.evaluate("document.documentElement.scrollWidth") <= width, f"explorer scrolls sideways at {width}"
            s.screenshot(path=f"{SHOTS}/explorer-{width}.png", full_page=True)
        s.set_viewport_size({"width": 1100, "height": 900})
        tab(s, "Clients")
        # Readable backups need no key.
        s.get_by_role("button", name="Browse Notes").click()
        walk(s, "from-readable")
        s.set_viewport_size({"width": 390, "height": 800})
        assert s.evaluate("document.documentElement.scrollWidth") <= 390, "server page scrolls sideways on a phone"
        # Guided setup of two new machines: a server, and a friend's client. Then the client becomes a server as well.
        os.makedirs(f"{t}/storage3")
        for name, port in (("one", 9480), ("two", 9490)):
            start("", port, HUB_DATA=f"{t}/{name}", HUB_SECOND_PORT=str(port + 1), HUB_STORE_PORT=str(port + 2), HUB_STORAGE=f"{t}/storage3", HUB_HOST_ROOT=f"{t}/host", HUB_TARGETS=f"{t}/targets")
        one, two = page(9480, "one"), page(9490, "two")
        before = len(problems)
        expect(one.get_by_role("heading", name="What should this machine do?")).to_be_visible()
        one.screenshot(path=f"{SHOTS}/setup-role.png")
        one.get_by_role("button", name="Store backups for other machines").click()
        expect(one.get_by_text("This is the system disk")).to_be_visible(timeout=20000)
        one.screenshot(path=f"{SHOTS}/setup-disk.png")
        one.get_by_role("button", name="Use this disk").click()
        expect(one.get_by_label("This machine's address")).to_have_value("127.0.0.1", timeout=20000)
        one.get_by_role("button", name="Continue").click()
        expect(one.get_by_role("heading", name="Remote access")).to_be_visible()
        one.get_by_role("button", name="Continue").click()
        one.get_by_label("Name for the first client").fill("Friend")
        one.get_by_label("Only accept encrypted backups").check()
        one.get_by_role("button", name="Create pairing code").click()
        pairing = one.locator("code").inner_text()
        one.screenshot(path=f"{SHOTS}/setup-client.png")
        one.get_by_role("button", name="Done").click()
        expect(one.get_by_text("Ready for backups")).to_be_visible()
        two.get_by_role("button", name="Back up this machine").click()
        two.get_by_role("button", name="On this network").click(timeout=20000)
        two.get_by_label("Pairing code").fill(pairing)
        two.get_by_role("button", name="Pair", exact=True).click()
        expect(two.get_by_role("heading", name="Save your recovery key")).to_be_visible(timeout=20000)
        expect(two.get_by_role("button", name="Continue")).to_be_disabled()
        two.screenshot(path=f"{SHOTS}/setup-key.png")
        two.get_by_label("I have saved it").check()
        two.get_by_role("button", name="Continue").click()
        for _ in range(20):  # the client hears about the rule when it next checks in
            expect(two.get_by_role("button", name="Save job")).to_be_visible()
            if two.get_by_label("Storage", exact=True).locator("option").count() == 1:
                break
            two.wait_for_timeout(500)
            two.reload()
            new_job(two)
        assert two.get_by_label("Storage", exact=True).locator("option").all_inner_texts() == ["Encrypted"]
        two.get_by_label("Name", exact=True).fill("Mine")
        add(two, "docs")
        two.get_by_role("button", name="Save job").click()
        two.get_by_role("button", name="Back up now").click()
        expect(two.get_by_text("Last run ok")).to_be_visible(timeout=20000)
        two.get_by_role("button", name="Show what would be deleted").click()
        expect(two.get_by_text("0 of 1 encrypted backups")).to_be_visible(timeout=15000)
        two.screenshot(path=f"{SHOTS}/client-friend.png", full_page=True)
        tab(two, "Settings")
        two.get_by_role("button", name="Add the server").click()
        expect(two.get_by_role("link", name="Go to the server page")).to_have_attribute("href", "https://127.0.0.1:9491/", timeout=25000)
        tab(two, "Jobs")
        expect(two.locator("strong", has_text="Mine")).to_be_visible()
        # The page asks while the machine starts again, so those requests may fail. Nothing else may.
        assert all("Failed to load resource" in x for x in problems[before:]), problems[before:]
        del problems[before:]
        for pg in (one, two):
            pg.close()
        # Compact storage: made, browsed on the server without a key, and cleaned up. Then an older job is moved to it.
        s.set_viewport_size({"width": 1100, "height": 900})
        os.makedirs(f"{t}/host/small/junk"); open(f"{t}/host/small/junk/big.bin", "wb").write(os.urandom(300_000)); open(f"{t}/host/small/note.txt", "w").write("hi")
        start("client", 9444, HUB_HOST_ROOT=f"{t}/host", HUB_TARGETS=f"{t}/targets")
        c = b.new_context(ignore_https_errors=True, viewport={"width": 1100, "height": 900}).new_page()
        c.set_default_timeout(12000)
        c.on("pageerror", lambda e: problems.append(f"client: {e}"))
        c.goto("https://127.0.0.1:9444/")
        c.locator("input[type=password]").fill(PW)
        c.get_by_role("button", name="Sign in").click()
        new_job(c)
        c.get_by_label("Name", exact=True).fill("Small")
        add(c, "small")
        c.get_by_role("button", name="Save job").click()
        small = c.locator(".job", has=c.locator("strong", has_text="Small"))
        expect(small.get_by_text("Compact, on the server: /small")).to_be_visible()
        small.get_by_role("button", name="Back up now").click()
        expect(small.get_by_text("Last run ok")).to_be_visible(timeout=20000)
        s.goto("https://127.0.0.1:9443/")
        tab(s, "Clients")
        mine = s.locator(".client", has=s.get_by_role("heading", name="HomeServer"))
        expect(mine.get_by_role("button", name="Browse Small")).to_be_visible(timeout=25000)
        s.screenshot(path=f"{SHOTS}/server-compact.png", full_page=True)
        mine.get_by_role("button", name="Clean up").click()
        row = lambda text: s.locator("main .item", has=s.locator("strong", has_text="Small" if text == "Small" else text))
        row("Small").get_by_role("button", name="Delete left-out files").click()
        s.get_by_label("Delete what these patterns match").fill("junk\n")
        s.get_by_role("button", name="Show what would be deleted").click()
        expect(s.get_by_text("/small/junk")).to_be_visible(timeout=30000)
        s.screenshot(path=f"{SHOTS}/clean-up.png", full_page=True)
        s.evaluate("window.prompt = () => 'DELETE'; window.confirm = () => true")
        s.get_by_role("button", name="Delete these for good").click()
        expect(s.get_by_text("Deleted from 1 backup.")).to_be_visible(timeout=30000)
        s.set_viewport_size({"width": 390, "height": 800})
        assert s.evaluate("document.documentElement.scrollWidth") <= 390, "the clean-up page scrolls sideways on a phone"
        s.set_viewport_size({"width": 1100, "height": 900})
        notes = c.locator(".job", has=c.locator("strong", has_text="Notes"))
        notes.get_by_role("button", name="Edit", exact=True).click()
        c.get_by_label("Storage", exact=True).select_option("compact")
        expect(c.get_by_text("Older backups stay in normal folders")).to_be_visible()
        c.get_by_role("button", name="Save changes").click()
        notes.get_by_role("button", name="Back up now").click()
        expect(c.get_by_text("Backing up now")).to_be_hidden(timeout=30000)
        expect(notes.get_by_text("Last run ok")).to_be_visible(timeout=20000)
        s.get_by_role("button", name="Back", exact=True).click()
        expect(mine.get_by_text("Older, normal folders")).to_be_visible(timeout=25000)
        mine.get_by_role("button", name="Clean up").click()
        s.get_by_role("button", name="Copy to compact storage").click()
        expect(s.get_by_text(re.compile(r"^\d+ backups? copied"))).to_be_visible(timeout=60000)
        s.screenshot(path=f"{SHOTS}/clean-up-moved.png", full_page=True)
        s.get_by_role("button", name="Delete normal folders").click()
        expect(s.get_by_text("Deleted.", exact=True)).to_be_visible(timeout=30000)
        expect(s.get_by_role("button", name="Copy to compact storage")).to_have_count(0)
        # A server and a client on one machine, with a page each and a link between them.
        start("both", 9470, HUB_SECOND_PORT="9471", HUB_STORE_PORT="8201", HUB_STORAGE=f"{t}/storage2", HUB_HOST_ROOT=f"{t}/host", HUB_TARGETS=f"{t}/targets")
        for _ in range(100):
            if os.path.exists(f"{t}/both/client/setup-code"):
                break
            time.sleep(0.1)
        time.sleep(1)
        two, mine = page(9470, "both"), page(9471, "both/client")
        expect(two.get_by_role("link", name="Go to the client page")).to_have_attribute("href", "https://127.0.0.1:9471/")
        expect(mine.get_by_role("link", name="Go to the server page")).to_have_attribute("href", "https://127.0.0.1:9470/")
        s.set_viewport_size({"width": 1100, "height": 900})
        s.goto("https://127.0.0.1:9443/")
        tab(s, "Clients")
        s.get_by_label("Name for the new client").fill("Partner")
        s.get_by_role("button", name="Create pairing code").click()
        mine.get_by_label("Pairing code").fill(s.locator("section", has=s.get_by_role("heading", name="Add a client")).locator("code").inner_text())
        mine.get_by_role("button", name="Pair", exact=True).click()
        expect(mine.get_by_role("heading", name="Recovery key")).to_be_visible(timeout=20000)
        mine.screenshot(path=f"{SHOTS}/both.png", full_page=True)
        tab(mine, "Jobs")
        mine.get_by_role("button", name="Save copy job").click()
        expect(mine.get_by_text("Newest backup of every job on this server")).to_be_visible()
        expect(mine.get_by_role("button", name="Save copy job")).to_have_count(0)
        b.close()
        assert not problems, problems
    print("UI CHECK PASSED")
finally:
    for p in procs:
        p.terminate()
    for p in procs:
        p.wait()
