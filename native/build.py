"""Packs the client with Python and restic. Run it on the kind of machine it is for. Usage: python native/build.py"""
import bz2
import hashlib
import io
import os
import platform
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
                "--python-option", "X utf8_mode=1",  # or Windows reads file names with accents from restic wrongly
                "--paths", ".", "--collect-submodules", "app", "--collect-submodules", "uvicorn",
                "--collect-submodules", "websockets", "--collect-all", "pillow_heif", "--collect-all", "argon2", "--hidden-import", "app.__main__",
                "--add-data", f"{here}/app/static{sep}app/static", "--add-binary", f"{here}/{restic}{sep}.", "--specpath", "build", "native/start.py"], check=True)
# Without the programs for Linux servers, which this does not have.
out = shutil.make_archive(f"dist/BackUpHub-{'windows' if windows else 'mac'}-{arch}", "zip" if windows else "gztar", "dist", "backuphub")
print(out, os.path.getsize(out) >> 20, "MiB")
