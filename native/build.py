"""Packs the client with Python and restic. Run it on the kind of machine it is for. Usage: python native/build.py"""
import bz2
import hashlib
import io
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile

RESTIC = "0.18.0"  # the same as in the Dockerfile
here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(here)
windows = os.name == "nt"
system = "windows" if windows else "darwin"
arch = {"arm64": "arm64", "aarch64": "arm64"}.get(platform.machine().lower(), "amd64")


def fetch(name):
    with urllib.request.urlopen(f"https://github.com/restic/restic/releases/download/v{RESTIC}/{name}", timeout=60) as r:
        return r.read()


name = f"restic_{RESTIC}_{system}_{arch}"
packed = name + (".zip" if windows else ".bz2")
data = fetch(packed)
want = re.search(rf"^([0-9a-f]{{64}})\s+{re.escape(packed)}$", fetch("SHA256SUMS").decode(), re.M)[1]
if hashlib.sha256(data).hexdigest() != want:
    raise SystemExit("restic did not arrive whole")
os.makedirs("build", exist_ok=True)
restic = "build/restic.exe" if windows else "build/restic"
with open(restic, "wb") as f:
    f.write(zipfile.ZipFile(io.BytesIO(data)).read(name + ".exe") if windows else bz2.decompress(data))
os.chmod(restic, 0o755)
sep = os.pathsep
subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--name", "backuphub", "--console",
                "--python-option", "X utf8=1",  # or Windows reads file names with accents from restic wrongly
                "--paths", ".", "--collect-submodules", "app", "--collect-submodules", "uvicorn",
                "--collect-submodules", "websockets", "--collect-all", "pillow_heif", "--collect-all", "argon2", "--hidden-import", "app.__main__",
                "--add-data", f"{here}/app/static{sep}app/static", "--add-binary", f"{here}/{restic}{sep}.", "--specpath", "build", "native/start.py"], check=True)

# The tray icon and the window. In a folder of its own, as it has its own libraries.
icon = "build/icon.ico" if windows else "build/icon.icns"
from PIL import Image  # noqa: E402
Image.open("app/static/icon-512.png").convert("RGBA").save(icon, **({"sizes": [(n, n) for n in (16, 24, 32, 48, 64, 128, 256)]} if windows else {}))
subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--name", "BackUpHub", "--windowed", "--python-option", "X utf8=1",
                "--icon", f"{here}/{icon}", "--add-data", f"{here}/app/static/icon-192.png{sep}.", "--hidden-import", "pystray._win32" if windows else "pystray._darwin",
                "--hidden-import", "webview.platforms.winforms" if windows else "webview.platforms.cocoa", "--specpath", "build/desktop", "--workpath", "build/desktop/work",
                *([] if windows else ["--osx-bundle-identifier", "io.github.jezzabronz.backuphub.desktop"]), "--distpath", "dist/desktop", "native/desktop.py"], check=True)
version = re.search(r'"(.+)"', open("app/__init__.py").read())[1]
if windows:
    compiler = shutil.which("iscc") or os.path.join(os.environ["ProgramFiles(x86)"], "Inno Setup 6", "ISCC.exe")
    subprocess.run([compiler, "/Q", f"/DVersion={version}", "native\\windows.iss"], check=True)
    out = "dist/BackUpHub-Setup.exe"
else:
    bundle = "dist/desktop/BackUpHub.app"
    info = f"{bundle}/Contents/Info.plist"
    with open(info, "rb") as f:
        plist = plistlib.load(f)
    plist.update(LSUIElement=True, CFBundleShortVersionString=version, CFBundleVersion=version)  # no Dock icon for the tray icon; the window has one
    with open(info, "wb") as f:
        plistlib.dump(plist, f)
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", bundle], check=True)  # the change above broke its checksum
    root = "build/root"
    shutil.rmtree(root, ignore_errors=True)
    shutil.copytree(bundle, f"{root}/Applications/BackUpHub.app", symlinks=True)
    shutil.copytree("dist/backuphub", f"{root}/usr/local/backuphub", symlinks=True)
    shutil.copy("native/mac/uninstall.sh", f"{root}/usr/local/backuphub/uninstall.sh")
    for where, name in (("LaunchDaemons", "io.github.jezzabronz.backuphub"), ("LaunchAgents", "io.github.jezzabronz.backuphub.tray")):
        os.makedirs(f"{root}/Library/{where}", exist_ok=True)
        shutil.copy(f"native/mac/{name}.plist", f"{root}/Library/{where}/{name}.plist")
    # Always into /Applications, and not over a copy that the user has put somewhere else.
    subprocess.run(["pkgbuild", "--analyze", "--root", root, "build/parts.plist"], check=True)
    with open("build/parts.plist", "rb") as f:
        parts = plistlib.load(f)
    for p in parts:
        p["BundleIsRelocatable"] = False
    with open("build/parts.plist", "wb") as f:
        plistlib.dump(parts, f)
    subprocess.run(["pkgbuild", "--root", root, "--component-plist", "build/parts.plist", "--scripts", "native/mac/scripts", "--ownership", "recommended",
                    "--identifier", "io.github.jezzabronz.backuphub", "--version", version, "build/part.pkg"], check=True)
    with open("native/mac/distribution.xml") as f:
        text = f.read().replace("ARCH", "arm64" if arch == "arm64" else "x86_64").replace("VERSION", version)
    with open("build/distribution.xml", "w") as f:
        f.write(text)
    out = f"dist/BackUpHub-mac-{'apple' if arch == 'arm64' else 'intel'}.pkg"
    subprocess.run(["productbuild", "--distribution", "build/distribution.xml", "--package-path", "build", out], check=True)
print(out, os.path.getsize(out) >> 20, "MiB")
