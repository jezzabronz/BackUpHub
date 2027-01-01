#!/bin/bash
# What Btrfs and XFS can do to save space in normal folders. Needs root for the disk images, so it has a container of its own.
cd "$(dirname "$0")/.." || exit 1
timeout -k 5 100 docker run --rm --init --privileged --memory 2g --tmpfs /img:size=1500m,exec -i -e PYTHONPATH=/srv -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$PWD/app:/srv/app:ro" --entrypoint bash backuphub:dev -s <<'SH'
set -e
apt-get update -qq >/dev/null && apt-get install -y -qq xfsprogs >/dev/null 2>&1
for fs in btrfs xfs; do
  truncate -s 500M /img/$fs; mkfs.$fs -q /img/$fs; mkdir -p /m/$fs; mount -o loop /img/$fs /m/$fs
done
trap 'umount /m/btrfs /m/xfs' EXIT
python - <<'PY'
import datetime, os, subprocess
from app.readable import Readable
T = [datetime.datetime(2026, 1, d) for d in (1, 2)]
def used(top):
    subprocess.run(["sync", "-f", top], check=True)
    fs = os.statvfs(top)
    return (fs.f_blocks - fs.f_bfree) * fs.f_frsize / (1 << 20)
def put(path, data, at):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    os.utime(path, (at, at))
big, near = os.urandom(40_000_123), None
near = big[:-1] + bytes([big[-1] ^ 1])
for n, name in enumerate(("btrfs", "xfs")):
    src, store = f"/src{n}", Readable(f"/m/{name}/job")
    put(f"{src}/one", big, 1e9); put(f"{src}/d/two", big, 1.1e9); put(f"{src}/near", near, 1.2e9)
    put(f"{src}/text", b"the same line again\n" * 2_000_000, 1e9)
    a, _ = store.backup(["--", src + "/"], T[0])
    os.rename(f"{src}/one", f"{src}/moved")
    b, _ = store.backup(["--", src + "/"], T[1])
    before = used(f"/m/{name}")
    assert store.squeeze() is True
    after = used(f"/m/{name}")
    print(f"{name}: {before:.0f} MB, then {after:.0f} MB")
    assert before - after > 70, (name, before, after)  # two of the copies, and not the one that only looks alike
    for s, f, data, at in ((a, "one", big, 1e9), (a, "d/two", big, 1.1e9), (a, "near", near, 1.2e9), (b, "moved", big, 1e9)):
        p = store.path(s, f)
        assert open(p, "rb").read() == data and os.stat(p).st_mtime == at, (name, s, f)
    if name == "btrfs":
        assert os.getxattr(store.path(b, "text"), "btrfs.compression") == b"zstd"
        put(f"{src}/text2", b"another line of text\n" * 2_000_000, 1e9)
        store.backup(["--", src + "/"], T[1] + datetime.timedelta(1))
        assert used(f"/m/{name}") - after < 10, "new text was not compressed"
    assert store.squeeze() is (name == "btrfs") and not [x for x in os.listdir(f"/m/{name}") if x.startswith(".share-")]
print("DISK CHECK PASSED")
PY
SH
