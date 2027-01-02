"""What the packed program for Windows and Mac runs."""
import os
import runpy
import shutil
import sys

if not sys.flags.utf8_mode:
    raise SystemExit("This program was packed wrongly: names with accents would be lost")

if len(sys.argv) > 2 and sys.argv[1] == "--script":
    if sys.argv[2] != "thumb":
        raise SystemExit(2)
    sys.argv = sys.argv[2:]
    runpy.run_module("app.thumb", run_name="__main__")
    raise SystemExit

home = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "BackUpHub") if os.name == "nt" else "/Library/Application Support/BackUpHub"
for name, value in {"HUB_NATIVE": "1", "HUB_ROLE": "client", "HUB_DATA": os.path.join(home, "data"), "HUB_TARGETS": os.path.join(home, "targets"),
                    "HUB_BIND": "127.0.0.1"}.items():
    os.environ.setdefault(name, value)
os.makedirs(os.path.join(os.environ["HUB_TARGETS"], "restored"), exist_ok=True)
os.environ["PATH"] = sys._MEIPASS + os.pathsep + os.environ.get("PATH", "")  # restic is in here
if sys.stdout is None or os.environ.get("HUB_LOG"):  # started by the system, with nowhere to write
    sys.stdout = sys.stderr = open(os.environ.get("HUB_LOG") or os.path.join(home, "log.txt"), "w", buffering=1, encoding="utf-8")
# The desktop app compares the certificate with this copy. Only administrators can change the folder it is in.
from app import certs  # noqa: E402
data = os.environ["HUB_DATA"]
crt, key = os.path.join(data, "web.crt"), os.path.join(data, "web.key")
os.makedirs(data, mode=0o700, exist_ok=True)
if not (os.path.exists(crt) and os.path.exists(key)):
    certs.create(crt, key, "backuphub")
copy = os.path.join(os.path.dirname(sys.executable), "web.crt")
try:
    shutil.copyfile(crt, copy)
    os.chmod(copy, 0o644)
except OSError as e:
    print(f"The desktop app will not find the certificate: {e}", flush=True)
runpy.run_module("app", run_name="__main__")
