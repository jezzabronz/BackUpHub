"""The page of the rescue stick, with pretend disks. Run with tests/ui.sh. tests/rescue.sh does the real thing."""
import json, os, re, subprocess, sys, tempfile, time
import httpx
from playwright.sync_api import expect, sync_playwright

t, PW, SHOTS = tempfile.mkdtemp(), "correct horse battery", "/shots"
for d in ("host/etc", "host/usr/bin", "host/boot", "host/home/kea", "targets/mnt", "storage", "bin"):
    os.makedirs(f"{t}/{d}")
for p, text in (("etc/fstab", "UUID=a / ext4 defaults 0 1\n"), ("usr/bin/tool", "x"), ("boot/vmlinuz-6", "x"), ("home/kea/file.txt", "mine")):
    with open(f"{t}/host/{p}", "w") as f:
        f.write(text)
part = lambda n, kind, label=None: {"name": n, "path": "/dev/" + n, "size": 1, "model": None, "serial": None, "type": "part", "tran": None, "ro": False, "fstype": kind, "label": label}
disk = lambda n, model, size, tran, *parts, ro=False: {"name": n, "path": "/dev/" + n, "size": size, "model": model, "serial": "123", "type": "disk", "tran": tran, "ro": ro, "fstype": None, "label": None, "children": list(parts)}
with open(f"{t}/disks", "w") as f:
    json.dump({"blockdevices": [disk("pretend0", "Full disk", 500 << 30, "sata", part("pretend0p1", "ntfs", "Windows")), disk("pretend1", "New disk", 1000 << 30, "nvme"),
                                disk("pretend2", "The stick", 8 << 30, "usb", part("pretend2p1", "iso9660")), disk("pretend3", "Locked", 8 << 30, "usb", ro=True)]}, f)
# No command here can reach a real disk: these take the place of the real ones.
for name, does in (("lsblk", f'case "$*" in "-J -b "*) cat {t}/disks;; *) echo \'{{"blockdevices": []}}\';; esac'), *((n, "echo 'pretend: the disk is busy' >&2; exit 1") for n in ("wipefs", "sgdisk", "mkfs.ext4", "mkfs.vfat", "mount", "grub-install"))):
    with open(f"{t}/bin/{name}", "w") as f:
        f.write("#!/bin/sh\n" + does + "\n")
    os.chmod(f"{t}/bin/{name}", 0o755)
procs = []


def start(name, role, port, **env):
    procs.append(subprocess.Popen([sys.executable, "-m", "app"], env={**os.environ, "HUB_ROLE": role, "HUB_PORT": str(port), "HUB_DATA": f"{t}/{name}", "HUB_HEARTBEAT": "1",
                                                                     "HUB_HOST_ROOT": f"{t}/host", "HUB_TARGETS": f"{t}/targets", "PATH": f"{t}/bin:" + os.environ["PATH"], **env}))
    for _ in range(150):
        try:
            return httpx.get(f"https://127.0.0.1:{port}/api/state", verify=False)
        except httpx.ConnectError:
            time.sleep(0.1)
    raise SystemExit(f"{name} did not start")


try:
    start("server", "server", 9443, HUB_STORAGE=f"{t}/storage")
    start("client", "client", 9444)
    start("stick", "client", 9445, HUB_RESCUE="1")
    with sync_playwright() as p:
        b, problems = p.chromium.launch(executable_path="/usr/bin/chromium", args=["--no-sandbox"]), []

        def page(port, name):
            pg = b.new_context(ignore_https_errors=True, viewport={"width": 1200, "height": 900}).new_page()
            pg.set_default_timeout(15000)
            pg.on("pageerror", lambda e: problems.append(f"{name}: {e}"))
            pg.on("console", lambda m: m.type == "error" and problems.append(f"{name}: {m.text}"))
            pg.goto(f"https://127.0.0.1:{port}/")
            with open(f"{t}/{name}/setup-code") as f:
                pg.get_by_label("Setup code").fill(f.read())
            pg.get_by_label("Choose a password").fill(PW)
            pg.get_by_role("button", name="Finish setup").click()
            expect(pg.get_by_role("tab", name="Settings")).to_be_visible()
            return pg

        tab = lambda pg, name: pg.get_by_role("tab", name=name, exact=True).click()
        box = lambda pg, title: pg.locator("section", has=pg.get_by_role("heading", name=title, exact=True))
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
        key = re.search(r"\S{20,}", box(c, "Recovery key").locator("code").first.inner_text())[0]
        # The button that fills in a whole machine keeps what was typed before.
        tab(c, "Jobs")
        c.get_by_role("button", name="Add a job").click()
        c.get_by_label("Name", exact=True).fill("Everything")
        c.get_by_label("Storage").select_option("encrypted")
        out = c.get_by_label("Leave out")
        out.fill("*.iso")
        c.get_by_role("button", name="Whole machine").click()
        expect(c.get_by_text("so that a rescue stick can put")).to_be_visible()
        assert {"*.iso", "/proc/*", "/var/lib/docker/overlay2"} <= set(out.input_value().split("\n")), out.input_value()
        c.screenshot(path=f"{SHOTS}/rescue-job.png", full_page=True)
        c.get_by_role("button", name="Save job").click()
        c.get_by_role("button", name="Add a job").click()
        c.get_by_label("Name", exact=True).fill("Home")
        c.get_by_label("Storage").select_option("compact")
        c.locator(".pane").get_by_role("button", name="home, folder").click()
        c.get_by_role("button", name="Add this folder").click()
        c.get_by_role("button", name="Save job").click()
        for name in ("Everything", "Home"):
            c.locator(".job", has_text=name).get_by_role("button", name="Back up now").click()
            time.sleep(1.5)
            expect(c.get_by_text("Backing up now")).to_be_hidden(timeout=60000)
        assert c.get_by_role("heading", name="Restore a whole machine").count() == 0, "only the stick may offer this"

        r = page(9445, "stick")
        card = box(r, "Restore a whole machine")
        expect(card.get_by_text("First connect it to your backups")).to_be_visible()
        r.screenshot(path=f"{SHOTS}/rescue-start.png", full_page=True)
        s.reload()
        tab(s, "Clients")
        s.get_by_role("button", name="Replace this machine").click()
        code = s.locator("code", has_text=re.compile(r"\S{60,}")).first
        expect(code).to_be_visible()
        r.get_by_label("Pairing code").fill(code.inner_text())
        r.get_by_label("Recovery key (only when").fill(key)
        r.get_by_role("button", name="Pair", exact=True).click()
        expect(card.get_by_label("Onto this disk")).to_be_visible(timeout=60000)
        assert card.get_by_label("Machine").locator("option").all_inner_texts() == ["Everything (Encrypted)"]
        offered = card.get_by_label("Onto this disk").locator("option").all_inner_texts()
        assert len(offered) == 3 and "has data on it" in offered[1] and "empty" in offered[2], offered
        expect(card.get_by_label("Home (Compact)")).not_to_be_checked()
        card.get_by_label("Onto this disk").select_option("/dev/pretend0")
        expect(card.get_by_text("Everything on this disk will be deleted. It has: Windows ntfs.")).to_be_visible()
        card.get_by_label("Home (Compact)").check()
        r.screenshot(path=f"{SHOTS}/rescue-choose.png", full_page=True)
        r.set_viewport_size({"width": 390, "height": 800})
        assert r.evaluate("document.documentElement.scrollWidth") <= 390, "scrolls sideways on a phone"
        r.set_viewport_size({"width": 1200, "height": 900})
        go, state = card.get_by_role("button", name="Erase the disk and restore"), lambda: r.evaluate("fetch('/api/rescue').then(r => r.json())")["state"]
        r.once("dialog", lambda d: d.accept("yes"))
        go.click()
        time.sleep(1)
        assert state()["status"] == "idle", "it must not start without the word ERASE"
        r.once("dialog", lambda d: d.accept("ERASE"))
        go.click()
        expect(card.get_by_text("It did not work: wipefs: pretend: the disk is busy")).to_be_visible(timeout=60000)
        r.reload()  # and it is still told after opening the page again
        expect(card.get_by_role("button", name="Try again")).to_be_visible()
        # How the rest looks, with made-up answers.
        now = {"status": "running", "step": "Restoring files", "percent": 42, "notes": [], "message": "", "missing": False}
        r.route("**/api/rescue", lambda route: route.fulfill(json={"disks": [], "uefi": True, "state": now}))
        r.reload()
        expect(card.get_by_text("42%. Leave the machine on")).to_be_visible()
        r.screenshot(path=f"{SHOTS}/rescue-busy.png", full_page=True)
        now.update(status="ok", missing=True, notes=["Some files could not be restored: x"])
        expect(card.get_by_text("but some files are missing")).to_be_visible()
        now.update(missing=False, notes=["/data was on another disk. The machine starts without it if that disk is not connected"])
        r.reload()
        expect(card.get_by_text("Done. The machine is on its new disk.")).to_be_visible()
        expect(card.get_by_role("button", name="Restart")).to_be_visible()
        r.screenshot(path=f"{SHOTS}/rescue-done.png", full_page=True)
        assert not problems, problems
        b.close()
    print("RESCUE PAGE CHECK PASSED")
finally:
    for x in procs:
        x.terminate()
