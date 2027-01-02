#!/bin/bash
# Usage: tests/ui.sh SCREENSHOT_FOLDER [ONE_TEST.py]
set -e
shots=$(realpath "${1:?give a folder for screenshots}"); cd "$(dirname "$0")/.."
docker build -q -t backuphub:ui-test -f tests/Dockerfile.ui tests >/dev/null
one() {
  timeout -k 5 330 docker run --rm --init --cpus 4 --memory 5g --shm-size 512m --tmpfs /tmp:size=3g,exec -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPATH=/srv \
    -v "$PWD/app:/srv/app:ro" -v "$PWD/tests:/srv/tests:ro" -v "$shots:/shots" \
    --entrypoint python backuphub:ui-test -W ignore "tests/$1"
}
if [ -n "$2" ]; then one "$2"; exit; fi
one ui_trust.py & small=$!
one ui_handy.py & handy=$!
one ui_photos.py & photos=$!
one ui_rescue.py & rescue=$!
one ui_check.py
wait $small
wait $handy
wait $photos
wait $rescue
