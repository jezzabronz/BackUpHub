"""The photo timeline. Run with tests/ui.sh."""
import io, os, re, subprocess, sys, tempfile, time
import httpx
from playwright.sync_api import expect, sync_playwright
from PIL import Image

t, PW, SHOTS = tempfile.mkdtemp(), "correct horse battery", "/shots"
for d in ("host/pics/2019", "targets/mnt", "storage"):
    os.makedirs(f"{t}/{d}")


def photo(name, color, year, month, size=(1200, 800), kind="JPEG"):
    p = f"{t}/host/pics/{name}"
    Image.new("RGB", size, color).save(p, kind)
    at = time.mktime((year, month, 10, 12, 0, 0, 0, 0, -1))
    os.utime(p, (at, at))


for i in range(5):
    photo(f"2019/IMG_2019071{i}_101500.jpg", (40 * i, 120, 200), 2019, 7)
photo("2019/gone.jpg", (250, 0, 0), 2019, 7)
photo("snow.png", (240, 240, 255), 2021, 1, kind="PNG")
photo("old.tif", (90, 60, 30), 2021, 1, kind="TIFF")
with open(f"{t}/host/pics/broken.jpg", "wb") as f:
    f.write(b"not a photo")
os.utime(f"{t}/host/pics/broken.jpg", (1610000000, 1610000000))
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
            return pg

        def tab(pg, name):
            pg.get_by_role("tab", name=name, exact=True).click()

        def box(pg, title):
            return pg.locator("section", has=pg.get_by_role("heading", name=title, exact=True))

        def fits(pg, what):
            pg.set_viewport_size({"width": 390, "height": 800})
            assert pg.evaluate("document.documentElement.scrollWidth") <= 390, f"{what} scrolls sideways on a phone"
            pg.set_viewport_size({"width": 1200, "height": 900})

        def until(pg, what):
            for _ in range(200):
                if pg.evaluate(what):
                    return
                time.sleep(0.2)
            raise AssertionError(what)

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
        for kind in ("compact", "encrypted"):
            tab(c, "Jobs")
            c.get_by_role("button", name="Add a job").click()
            c.get_by_label("Name", exact=True).fill("Pics " + kind)
            c.get_by_label("Storage").select_option(kind)
            c.locator(".pane").get_by_role("button", name="pics, folder").click()
            c.get_by_role("button", name="Add this folder").click()
            c.get_by_role("button", name="Save job").click()

        def back_up(name):
            c.locator(".job", has_text=name).get_by_role("button", name="Back up now").click()
            time.sleep(1.5)
            expect(c.get_by_text("Backing up now")).to_be_hidden(timeout=60000)
        back_up("Pics compact")
        back_up("Pics encrypted")
        os.remove(f"{t}/host/pics/2019/gone.jpg")
        back_up("Pics compact")
        for pg, name in ((c, "client"), (s, "server")):
            pg.reload()
            tab(pg, "Photos")
            card = box(pg, "Photos")
            expect(card.get_by_text("3 photos and films in January 2021")).to_be_visible(timeout=60000)
            card.get_by_role("button", name="Older").click()
            expect(card.get_by_text("6 photos and films in July 2019")).to_be_visible(timeout=30000)
            until(pg, "[...document.querySelectorAll('.photos img')].filter(x => x.complete && x.naturalWidth > 0).length === 6")
            pg.screenshot(path=f"{SHOTS}/photos-{name}.png", full_page=True)
            fits(pg, "the photos")
            if name == "server":
                expect(card.get_by_text("Deleted", exact=True)).to_have_count(1)
                expect(card.get_by_text("Photos in encrypted backups are not shown")).to_be_visible()
            card.locator(".photo").first.click()
            expect(pg.locator("dialog.viewer img")).to_be_visible()
            expect(pg.locator("dialog.viewer")).to_contain_text("1 of 6")
            pg.keyboard.press("ArrowRight")
            expect(pg.locator("dialog.viewer")).to_contain_text("2 of 6")
            pg.keyboard.press("Escape")
            # A kind that browsers cannot show is turned into one they can.
            card.get_by_role("button", name="Newer").click()
            card.get_by_title(re.compile("old.tif")).click()
            until(pg, "document.querySelector('dialog.viewer img')?.naturalWidth > 1000")
            pg.keyboard.press("Escape")
            card.get_by_role("button", name="Versions of snow.png").click()
            expect(card.get_by_role("button", name="Restore this version").first).to_be_visible(timeout=20000)
        problems[:] = [x for x in problems if "415" not in x]  # the broken one
        assert not problems, problems
    print("UI PHOTOS CHECK PASSED")
finally:
    for x in procs:
        x.terminate()
    for x in procs:
        x.wait()
