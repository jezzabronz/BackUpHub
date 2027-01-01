"""Clicks through both web pages in a real browser. Run with tests/ui.sh."""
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
        with c.expect_popup() as shown:
            c.locator(".version").last.get_by_role("link", name="Open").click()
        expect(shown.value.get_by_text("first")).to_be_visible()
        shown.value.close()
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
        expect(c.get_by_role("tab", name="Jobs")).to_be_focused()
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
        before = len(problems)
        s.get_by_role("button", name="Browse encrypted backups").click()
        s.get_by_label("Recovery key for HomeServer").fill(key)
        assert all("423" in x for x in problems[before:]), problems
        del problems[before:]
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
        s.get_by_role("button", name="Browse encrypted backups").click()
        # Readable backups need no key.
        s.get_by_role("button", name="Lock", exact=True).click()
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
        assert two.get_by_label("Storage", exact=True).locator("option").all_inner_texts() == ["Encrypted, on the server"]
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
