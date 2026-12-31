#!/bin/bash
# Tests the integration and blueprint in a throwaway Home Assistant. Needs backuphub:dev built.
cd "$(dirname "$0")/.." || exit 1
image=${HA_IMAGE:-ghcr.io/home-assistant/home-assistant:stable}
net=backuphub-ha-test-$$; cfg=$(mktemp -d)
trap 'docker rm -f $net $net-ha >/dev/null 2>&1; docker run --rm -v "$cfg:/c" --entrypoint sh backuphub:dev -c "rm -rf /c/* /c/.[!.]*"; rmdir "$cfg"' EXIT
printf 'api:\nconfig:\nhttp:\nmobile_app:\nautomation: !include automations.yaml\n' > "$cfg/configuration.yaml"; echo '[]' > "$cfg/automations.yaml"
mkdir -p "$cfg/custom_components"; cp -r custom_components/backuphub "$cfg/custom_components/"; cp -r blueprints "$cfg/"
docker run -d --init --name $net --cpus 2 --memory 1g -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONUNBUFFERED=1 -v "$PWD/app:/srv/app:ro" -v "$PWD/tests:/srv/tests:ro" -v "$PWD/custom_components/backuphub/brand:/srv/brand:ro" \
  -e PYTHONPATH=/srv --entrypoint sleep backuphub:dev 200 >/dev/null || exit 1
docker run -d --name $net-ha --network container:$net --cpus 4 --memory 2g -v "$cfg:/config" "$image" >/dev/null || exit 1
timeout -k 5 150 docker exec $net python -W ignore tests/ha_check.py; code=$?
docker logs $net-ha 2>&1 | grep -iE 'backuphub|blueprint|automation' | grep -E 'ERROR|WARNING|Error' | grep -v 'custom integration backuphub which has not been tested' | head -20
exit $code
