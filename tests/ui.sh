#!/bin/bash
# Usage: tests/ui.sh SCREENSHOT_FOLDER
set -e
shots=$(realpath "${1:?give a folder for screenshots}"); cd "$(dirname "$0")/.."
docker build -q -t backup-hub:ui-test -f tests/Dockerfile.ui tests >/dev/null
timeout -k 5 75 docker run --rm --init --cpus 4 --memory 2g --shm-size 512m -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPATH=/srv \
  -v "$PWD/app:/srv/app:ro" -v "$PWD/tests:/srv/tests:ro" -v "$shots:/shots" \
  --entrypoint python backup-hub:ui-test -W ignore tests/ui_check.py
