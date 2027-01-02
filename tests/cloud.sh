#!/bin/bash
# Cloud storage, against a real S3 server (rclone) that only lives in memory. Usage: tests/cloud.sh [IMAGE]
cd "$(dirname "$0")/.." || exit 1
bin=$(mktemp -d); trap 'rm -r "$bin"' EXIT
id=$(docker create rclone/rclone:latest) && docker cp -q "$id:/usr/local/bin/rclone" "$bin/rclone" && docker rm "$id" >/dev/null || exit 1
one() {
  out=$(timeout -k 5 200 docker run --rm --init --cap-add SYS_CHROOT --memory 2g --tmpfs /tmp:size=1g,exec -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPATH=/srv -e HUB_RESERVE=0 \
    -v "$PWD/app:/srv/app:ro" -v "$PWD/tests:/srv/tests:ro" -v "$bin/rclone:/usr/local/bin/rclone:ro" --entrypoint python "$1" -W ignore -m unittest "tests.cloud_check.CloudTestCase.$2" 2>&1) \
    && echo "ok    $2" || { echo "FAIL  $2"; echo "$out" | tail -40; return 1; }
}
pids=(); for t in $(grep -o 'def test_[a-z_0-9]*' tests/cloud_check.py | cut -c5-); do one "${1:-backuphub:dev}" "$t" & pids+=($!); done
bad=0; for p in "${pids[@]}"; do wait "$p" || bad=1; done; exit $bad
