"""Puts a whole Linux machine back on an empty disk. Only used when BackUpHub runs from the rescue stick, where the machine's
own disks are not in use. The result starts with both old (BIOS) and new (UEFI) firmware."""
import json
import os
import re
import shutil
import subprocess
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

ON = os.environ.get("HUB_RESCUE") == "1"
TARGET = "/run/rescue/target"
VIRTUAL = {"proc", "sysfs", "devpts", "tmpfs", "devtmpfs", "cgroup", "cgroup2", "overlay", "squashfs", "efivarfs"}
# What a backup of a whole machine leaves out. Docker fetches its images again, and only its volumes hold anything of value.
LEAVE_OUT = ["/proc/*", "/sys/*", "/dev/*", "/run/*", "/tmp/*", "/var/tmp/*", "/mnt/*", "/media/*", "/lost+found", "/swapfile", "/swap.img", "/boot/efi/*", "/var/cache/apt/archives/*.deb",
             "/var/lib/docker/overlay2", "/var/lib/docker/image", "/var/lib/docker/containers", "/var/lib/docker/buildkit", "/var/lib/docker/btrfs", "/var/lib/docker/rootfs", "/var/lib/containerd"]
SYSTEM = re.compile(r"/(boot|home|usr|var|opt|srv|etc|root)(/.*)?")
ESCAPED = str.maketrans({" ": "\\040", "\t": "\\011"})


def other_disks(root, mountinfo):
    """Mount points, as the machine sees them, of everything that is not part of the system itself"""
    out = set()
    for line in mountinfo.splitlines():
        f = line.split()
        point = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), f[4])
        if point.startswith(root + "/"):
            p = point[len(root):]
            kind = f[f.index("-") + 1]
            if kind not in VIRTUAL and not SYSTEM.fullmatch(p) and not p.startswith(("/mnt/", "/media/", "/proc/", "/sys/", "/dev/", "/run/", "/tmp/")) or kind.startswith(("nfs", "cifs", "fuse")) and not p.startswith("/run/"):
                out.add(p)
    return sorted(p for p in out if not any(p.startswith(o + "/") for o in out))


def nearly_all(part, message):
    """Whether a restore that ended with errors still put back almost everything"""
    done, total = part
    return total > 0 and done >= 0.98 * total and "no space left" not in message.lower()


class Choice(BaseModel):
    src: str = Field(max_length=100)
    snapshot: str = Field(max_length=100)


class Start(BaseModel):
    disk: str = Field(max_length=100)
    base: Choice
    more: list[Choice] = Field(default=[], max_length=50)


def new_fstab(text, root, efi, swap):
    """The machine's list of disks, for its new one. Returns (text, notes)."""
    out, notes, had_swap = [], [], False
    for line in text.splitlines():
        f = line.split()
        if not f or f[0].startswith("#") or len(f) < 3:
            out.append(line)
            continue
        point, kind = f[1], f[2]
        if point == "/":
            out.append(f"UUID={root} / ext4 errors=remount-ro 0 1")
        elif point == "/boot/efi" or point == "/efi":
            pass  # added below
        elif kind == "swap":
            had_swap = True
            out.append("# Before the restore: " + line)
        elif SYSTEM.fullmatch(point) and kind not in VIRTUAL and "bind" not in (f[3] if len(f) > 3 else ""):
            out.append("# Now on the main disk: " + line)
        elif kind in VIRTUAL:
            out.append(line)
        else:
            options = f[3] if len(f) > 3 else "defaults"
            if "nofail" not in options.split(","):
                options += ",nofail,x-systemd.device-timeout=15s"
                notes.append(f"{point} was on another disk. The machine starts without it if that disk is not connected")
            out.append(" ".join([f[0], point, kind, options, *(f[4:6] or ["0", "0"])]))
    out.append(f"UUID={efi} /boot/efi vfat umask=0077,nofail 0 1")
    if had_swap and swap:
        out.append("/swapfile none swap sw 0 0")
    return "\n".join(out) + "\n", notes


def run(*args, timeout=600, **more):
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, errors="replace", **more)
    if p.returncode:
        raise RuntimeError(f"{os.path.basename(args[0])}: {(p.stderr or p.stdout).strip()[-600:] or p.returncode}")
    return p.stdout


def disks():
    """Disks that could be used. Not the stick itself."""
    out = []
    used = {os.path.realpath(line.split()[0]) for line in open("/proc/mounts") if line.startswith("/dev/")}
    for d in json.loads(run("lsblk", "-J", "-b", "-o", "NAME,PATH,SIZE,MODEL,SERIAL,TYPE,TRAN,RO,FSTYPE,LABEL"))["blockdevices"]:
        parts = d.get("children") or []
        if d["type"] != "disk" or d["ro"] or d["name"].startswith(("loop", "zram", "ram", "sr", "fd")) or any(x["path"] in used for x in [d, *parts]) or d["fstype"] == "iso9660" or any(p["fstype"] == "iso9660" for p in parts):
            continue
        out.append({"id": d["path"], "name": " ".join(x.strip() for x in (d["model"], d["serial"]) if x) or d["name"], "size": int(d["size"]), "usb": d["tran"] == "usb",
                    "parts": [" ".join(filter(None, (p["label"], p["fstype"] or "unknown"))) for p in parts] or ([d["fstype"]] if d["fstype"] else [])})
    return out


class Rescue:
    def __init__(self, browser, engine_for, groups):
        """groups() gives [{src, name, kind, snapshots}] of every backup that can be opened."""
        self.browser, self.engine_for, self.groups = browser, engine_for, groups
        self.state, self.lock = {"status": "idle"}, threading.Lock()

    def sources(self):
        out = []
        for g in self.groups():
            if not g["snapshots"]:
                continue
            e, newest = self.engine_for(g["src"]), g["snapshots"][0]["id"]

            def has(folder, name):
                try:
                    return any(n["name"] == name for n in e.ls(newest, self.browser.stored(e, folder)))
                except Exception:
                    return False
            g["whole"] = has("/etc", "fstab") and has("/", "usr") and has("/", "boot")
            out.append(g)
        return out

    def begin(self, body):
        if body.disk not in [d["id"] for d in disks()]:
            raise HTTPException(400, "Choose one of the disks")
        with self.lock:
            if self.state["status"] == "running":
                raise HTTPException(409, "It is already running")
            self.state = {"status": "running", "step": "Starting", "percent": None, "notes": [], "missing": False, "message": "", "started": time.time()}
        threading.Thread(target=self._work, args=(body,), daemon=True).start()

    def _work(self, body):
        s = self.state
        try:
            self._restore(body, s)
            s.update(status="ok", step="Done", percent=100)
        except Exception as e:
            s.update(status="failed", message=str(getattr(e, "detail", None) or e or type(e).__name__)[:2000])
        finally:
            for p in ("dev/pts", "dev", "proc", "sys", "run", "boot/efi", ""):
                subprocess.run(["umount", "-l", os.path.join(TARGET, p)], capture_output=True)
            s["finished"] = time.time()

    def _restore(self, body, s):
        def say(step, percent=None):
            s.update(step=step, percent=percent)
        base = self.engine_for(body.base.src)
        size = next(d["size"] for d in disks() if d["id"] == body.disk)
        say("Checking that the disk is big enough")
        need = sum(e.size(c.snapshot) for c in (body.base, *body.more) if hasattr(e := self.engine_for(c.src), "size"))
        if need * 1.05 + (2 << 30) > size:
            raise RuntimeError(f"The backup needs {need / (1 << 30):.0f} GiB and some room to work, and this disk has {size / (1 << 30):.0f} GiB. Nothing was changed on it")
        say("Preparing the disk")
        disk = body.disk
        run("wipefs", "-a", *[p["path"] for p in self._parts(disk)], disk)
        run("sgdisk", "--zap-all", disk)
        run("sgdisk", "-n1:0:+1M", "-t1:ef02", "-n2:0:+512M", "-t2:ef00", "-n3:0:0", "-t3:8300", disk)
        run("partprobe", disk)
        run("udevadm", "settle")
        parts = [p["path"] for p in self._parts(disk)]
        if len(parts) != 3:
            raise RuntimeError("The disk could not be divided")
        efi, root = parts[1], parts[2]
        run("mkfs.vfat", "-F32", efi)
        run("mkfs.ext4", "-q", "-F", root, timeout=1800)
        uuid = lambda p: run("blkid", "-p", "-s", "UUID", "-o", "value", p).strip()
        os.makedirs(TARGET, exist_ok=True)
        run("mount", root, TARGET)
        for n, c in enumerate((body.base, *body.more), 1):
            self._unpack(self.engine_for(c.src), c.snapshot, s, f"Restoring files, part {n} of {len(body.more) + 1}" if body.more else "Restoring files")
        say("Making it able to start")
        at = lambda *p: os.path.join(TARGET, *p)
        for d in ("proc", "sys", "dev", "run", "mnt", "media"):
            os.makedirs(at(d), exist_ok=True)
        for d in ("tmp", "var/tmp"):
            os.makedirs(at(d), exist_ok=True)
            os.chmod(at(d), 0o1777)
        if not os.path.isfile(at("etc/fstab")):
            raise RuntimeError("The backup has no /etc/fstab, so it is not of a whole machine")
        # The files of the old starting partition are of no use under the new one.
        shutil.rmtree(at("boot/efi"), ignore_errors=True)
        os.makedirs(at("boot/efi"))
        run("mount", efi, at("boot/efi"))
        with open(at("etc/fstab")) as f:
            old = f.read()
        room = shutil.disk_usage(TARGET).free
        had_swap = bool(re.search(r"^[^#\n]*\sswap\s", old, re.M))
        swap = had_swap and room > 8 << 30
        if had_swap and not swap:
            s["notes"].append("The machine had swap space. It was left out, as the new disk has little room")
        text, notes = new_fstab(old, uuid(root), uuid(efi), swap)
        s["notes"] += notes
        shutil.copyfile(at("etc/fstab"), at("etc/fstab.before-restore"))
        with open(at("etc/fstab"), "w") as f:
            f.write(text)
        if swap and not os.path.exists(at("swapfile")):
            run("fallocate", "-l", "2G", at("swapfile"))
            os.chmod(at("swapfile"), 0o600)
            run("mkswap", at("swapfile"))
        if os.path.exists(at("etc/crypttab")):
            with open(at("etc/crypttab")) as f:
                lines = f.read().splitlines()
            if any(x.strip() and not x.startswith("#") for x in lines):
                s["notes"].append("The old disk was encrypted. The new one is not")
                with open(at("etc/crypttab"), "w") as f:
                    f.write("".join(f"# {x}\n" for x in lines))
        if os.path.exists(at("etc/initramfs-tools")):
            os.makedirs(at("etc/initramfs-tools/conf.d"), exist_ok=True)
            with open(at("etc/initramfs-tools/conf.d/resume"), "w") as f:
                f.write("RESUME=none\n")
        if os.path.exists(at("etc/selinux/config")):
            open(at(".autorelabel"), "w").close()
        for d in ("dev", "dev/pts", "proc", "sys", "run"):
            run("mount", "--bind", "/" + d, at(d))
        self._tools(at, s, say)
        say("Installing the program that starts it")
        run("grub-install", "--target=i386-pc", "--boot-directory=" + at("boot"), disk)
        run("grub-install", "--target=x86_64-efi", "--efi-directory=" + at("boot/efi"), "--boot-directory=" + at("boot"), "--removable", "--no-nvram")
        self._menu(at, uuid(root), s)
        say("Writing the last files to the disk")
        run("sync", timeout=3600)

    def _parts(self, disk):
        return [p for p in self._flat(json.loads(run("lsblk", "-J", "-o", "PATH,TYPE", disk))["blockdevices"]) if p["type"] == "part"]

    def _flat(self, nodes):
        return [x for n in nodes for x in (n, *self._flat(n.get("children") or []))]

    def _unpack(self, e, snapshot, s, step):
        s.update(step=step, percent=None)
        part = [0, 0]

        def on_progress(done, total):
            part[:] = done, total
            s["percent"] = min(99, int(100 * done / total)) if total else None
        try:
            if hasattr(e, "unpack"):
                e.unpack(snapshot, TARGET, self.browser.root if e.prefixed else "/", on_progress)
            else:
                e.restore(snapshot, "/", TARGET)
        except Exception as x:
            # One odd file must not stop a machine from coming back, but it has to be said. Half a machine is a failure.
            if not nearly_all(part, str(x)):
                raise
            s["missing"] = True
            s["notes"].append("Some files could not be restored: " + str(x)[:500])

    def _tools(self, at, s, say):
        """The machine's own start files, which are made for its disks. They are made again for the new ones."""
        say("Preparing the machine for its new disk")
        for program, args in (("usr/sbin/update-initramfs", ["-u", "-k", "all"]), ("usr/bin/dracut", ["--regenerate-all", "--force"]), ("usr/bin/mkinitcpio", ["-P"])):
            if os.path.exists(at(program)):
                try:
                    run("chroot", TARGET, "/" + program, *args, timeout=1800, env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"})
                except Exception as x:
                    s["notes"].append(f"The start files could not be made again, so the old ones are used: {str(x)[-300:]}")
                return

    def _menu(self, at, root, s):
        boot = at("boot")
        folder = os.path.join(boot, "grub")
        for program, name in (("grub-mkconfig", "grub"), ("grub2-mkconfig", "grub2")):
            if any(os.path.exists(at(d, program)) for d in ("usr/sbin", "usr/bin")):
                try:
                    os.makedirs(os.path.join(boot, name), exist_ok=True)
                    run("chroot", TARGET, program, "-o", f"/boot/{name}/grub.cfg", env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"})
                    if name == "grub2":
                        with open(os.path.join(folder, "grub.cfg"), "w") as f:
                            f.write("configfile /boot/grub2/grub.cfg\n")
                    with open(os.path.join(boot, name, "grub.cfg")) as f:
                        if re.search(r"^\s*linux", f.read(), re.M):
                            return
                except Exception as x:
                    s["notes"].append(f"The machine's own start menu could not be made, so a simple one is used: {str(x)[-300:]}")
        kernels = sorted((n for n in os.listdir(boot) if n.startswith("vmlinuz")), key=lambda n: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", n)], reverse=True)
        if not kernels:
            raise RuntimeError("The backup has no kernel in /boot, so the machine cannot start")
        entries = []
        for k in kernels:
            version = k.removeprefix("vmlinuz").lstrip("-")
            first = next((n for n in (f"initrd.img-{version}", f"initramfs-{version}.img", f"initramfs-{version}-fallback.img", "initrd.img") if os.path.exists(os.path.join(boot, n))), None)
            entries.append(f"menuentry '{version or k}' {{\n  search --no-floppy --fs-uuid --set=root {root}\n  linux /boot/{k} root=UUID={root} ro\n" + (f"  initrd /boot/{first}\n" if first else "") + "}\n")
        with open(os.path.join(folder, "grub.cfg"), "w") as f:
            f.write("set timeout=5\n" + "".join(entries))

    def router(self, require):
        r = APIRouter(prefix="/api/rescue", dependencies=[Depends(require)])

        @r.get("")
        def show():
            return {"disks": disks(), "uefi": os.path.isdir("/sys/firmware/efi"), "state": self.state}

        @r.get("/sources")
        def sources():
            return self.sources()

        @r.post("/start")
        def start(body: Start):
            self.begin(body)
            return {"ok": True}

        @r.post("/restart")
        def restart():
            if self.state["status"] == "running":
                raise HTTPException(409, "Wait until the restore is done")
            threading.Timer(1, lambda: subprocess.run(["systemctl", "reboot"])).start()
            return {"ok": True}
        return r
