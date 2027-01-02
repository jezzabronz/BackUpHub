"""The pages for search, suggestions, speed limits, alerts and two-step sign-in. Run with tests/ui.sh."""
import http.server, os, subprocess, sys, tempfile, threading, time
import httpx
from playwright.sync_api import expect, sync_playwright
from app import twostep

t, PW, SHOTS = tempfile.mkdtemp(), "correct horse battery", "/shots"
for d in ("host/docs/holiday", "host/docs/web/node_modules/x", "targets/mnt", "storage"):
    os.makedirs(f"{t}/{d}")
for name, text in (("holiday/2019 Beach.txt", "sand"), ("holiday/gone.txt", "old")):
    with open(f"{t}/host/docs/{name}", "w") as f:
        f.write(text)
with open(f"{t}/host/docs/web/node_modules/x/big.js", "wb") as f:
    f.write(os.urandom(21 << 20))
got, procs = [], []


class Ntfy(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        got.append((self.headers["Title"], self.rfile.read(int(self.headers["Content-Length"])).decode()))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *_):
        pass


web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Ntfy)
threading.Thread(target=web.serve_forever, daemon=True).start()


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
            return pg

        def tab(pg, name):
            pg.get_by_role("tab", name=name, exact=True).click()

        def box(pg, title):
            return pg.locator("section", has=pg.get_by_role("heading", name=title, exact=True))

        def fits(pg, what):
            pg.set_viewport_size({"width": 390, "height": 800})
            assert pg.evaluate("document.documentElement.scrollWidth") <= 390, f"{what} scrolls sideways on a phone"
            pg.set_viewport_size({"width": 1200, "height": 900})

        s, c = page(9443, "server"), page(9444, "client")
        tab(s, "Storage")
        s.get_by_label("Address clients use").fill("127.0.0.1")
        s.get_by_role("button", name="Save address").click()
        expect(s.get_by_text("Ready for backups")).to_be_visible()
        tab(s, "Clients")
        s.get_by_label("Name for the new client").fill("HomeServer")
        s.get_by_role("button", name="Create pairing code").click()
        c.get_by_label("Pairing code").fill(box(s, "Add a client").locator("code").inner_text())
        c.get_by_role("button", name="Pair", exact=True).click()
        expect(c.get_by_role("heading", name="Recovery key")).to_be_visible(timeout=20000)
        # A job, with the things that are not worth backing up found for it.
        tab(c, "Jobs")
        c.get_by_role("button", name="Add a job").click()
        c.get_by_label("Name", exact=True).fill("Docs")
        c.locator(".pane").get_by_role("button", name="docs, folder").click()
        c.get_by_role("button", name="Add this folder").click()
        c.get_by_role("button", name="Suggest things to leave out").click()
        expect(c.get_by_text("downloaded again by npm")).to_be_visible()
        c.screenshot(path=f"{SHOTS}/handy-suggest.png", full_page=True)
        fits(c, "the job page")
        c.get_by_role("button", name="Leave these out").click()
        expect(c.get_by_text("Added. Save the job to use them.")).to_be_visible()
        c.get_by_role("button", name="Save job").click()
        job = c.locator(".job")

        def back_up():
            job.get_by_role("button", name="Back up now").click()
            time.sleep(1.5)
            expect(c.get_by_text("Backing up now")).to_be_hidden(timeout=60000)
        back_up()
        os.remove(f"{t}/host/docs/holiday/gone.txt")
        back_up()
        # Search on both machines. The left-out file is in no backup.
        for pg, name in ((c, "client"), (s, "server")):
            pg.reload()
            tab(pg, "Explorer")
            find = pg.locator(".finder")
            find.get_by_label("Find a file in every backup").fill("holiday txt")
            find.get_by_role("button", name="Search").click()
            expect(find.get_by_text("2 files found.")).to_be_visible(timeout=40000)
            expect(find.get_by_text("Deleted", exact=True)).to_have_count(1)
            fits(pg, "the search")
            pg.screenshot(path=f"{SHOTS}/handy-search-{name}.png", full_page=True)
            find.get_by_label("Find a file in every backup").fill("big.js")
            find.get_by_role("button", name="Search").click()
            expect(find.get_by_text("No file has all of these words")).to_be_visible(timeout=40000)
        # Settings
        tab(c, "Settings")
        slow = box(c, "Speed limit")
        slow.get_by_label("Limit how fast backups are sent").check()
        slow.get_by_label("At most, in megabits a second").fill("50")
        slow.get_by_label("When").select_option("between")
        slow.get_by_role("button", name="Save").click()
        expect(c.locator("#notice")).to_have_text("Saved.")
        tell = box(c, "Email and ntfy alerts")
        tell.get_by_label("ntfy", exact=True).check()
        tell.get_by_label("Address of the topic").fill(f"http://127.0.0.1:{web.server_address[1]}/topic")
        tell.get_by_label("Email", exact=True).check()
        c.screenshot(path=f"{SHOTS}/handy-settings.png", full_page=True)
        fits(c, "the settings page")
        tell.get_by_label("Email", exact=True).uncheck()
        tell.get_by_role("button", name="Save and send a test").click()
        expect(c.locator("#notice")).to_contain_text("Sent.")
        assert len(got) == 1 and "Docs: ok" in got[0][1], got
        c.reload()
        tab(c, "Settings")
        expect(box(c, "Speed limit").get_by_label("At most, in megabits a second")).to_have_value("50")
        assert not problems, problems
        # Cloud storage cannot be reached from here, and the page has to say so in plain words.
        far = box(c, "Cloud storage")
        far.get_by_text("Set it up").click()
        for label, text in (("Endpoint", "http://127.0.0.1:9"), ("Bucket", "mybucket"), ("Key ID", "me"), ("Secret key", "sesame")):
            far.get_by_label(label, exact=True).fill(text)
        c.screenshot(path=f"{SHOTS}/handy-cloud.png", full_page=True)
        fits(c, "the cloud settings")
        far.get_by_role("button", name="Connect").click()
        expect(c.get_by_text("Nothing answers at that address")).to_be_visible(timeout=40000)
        problems[:] = [x for x in problems if "400" not in x]
        # Two-step sign-in
        two = box(c, "Two-step sign-in")
        two.get_by_label("Your password").fill(PW)
        two.get_by_role("button", name="Set up").click()
        expect(two.locator("svg.qr")).to_be_visible()
        two.get_by_text("I cannot scan it").click()
        secret = two.locator("code").inner_text()
        c.screenshot(path=f"{SHOTS}/handy-twostep.png", full_page=True)
        two.get_by_label("Code from the app").fill(twostep.code(secret, int(time.time() // 30)))
        two.get_by_role("button", name="Turn on").click()
        expect(two.get_by_text("Save these spare codes")).to_be_visible()
        spare = two.locator("code").inner_text().split()
        assert len(spare) == 8, spare
        two.get_by_role("button", name="I have saved them").click()
        expect(two.get_by_text("On. 8 spare codes left.")).to_be_visible()
        c.context.clear_cookies()
        c.goto("https://127.0.0.1:9444/?again")
        code = c.get_by_label("Code from your authenticator app")
        expect(c.get_by_label("Password")).to_be_visible()
        expect(code).to_be_hidden()
        c.get_by_label("Password").fill(PW)
        c.get_by_role("button", name="Sign in").click()
        expect(code).to_be_visible()
        c.screenshot(path=f"{SHOTS}/handy-signin.png")
        code.fill(spare[0])
        c.get_by_role("button", name="Sign in").click()
        expect(c.get_by_role("tab", name="Settings")).to_be_visible()
        problems[:] = [x for x in problems if "428" not in x and "401" not in x]  # the browser notes every refusal
        assert not problems, problems
    print("UI HANDY CHECK PASSED")
finally:
    for x in procs:
        x.terminate()
    for x in procs:
        x.wait()
