#!/bin/bash
# Makes dist/backuphub-rescue.iso. Usage: rescue/build.sh [IMAGE]
set -e; cd "$(dirname "$0")/.."
docker build -q --build-arg APP="${1:-backuphub:dev}" -t backuphub:rescue -f rescue/Dockerfile . >/dev/null
mkdir -p dist; id=$(docker create backuphub:rescue true); docker cp -q "$id:/backuphub-rescue.iso" dist/; docker rm "$id" >/dev/null
ls -lh dist/backuphub-rescue.iso
