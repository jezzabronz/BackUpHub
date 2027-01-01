#!/bin/bash
# Starts the real docker-compose.yml, as the README says, with the image that was just built.
cd "$(dirname "$0")/.." || exit 1
if docker container inspect backuphub >/dev/null 2>&1; then echo "BackUpHub is installed here, so this would clash with it. It runs on GitHub."; exit 1; fi
t=$(mktemp -d); cp docker-compose.yml "$t"; cd "$t" || exit 1
printf 'services:\n  backuphub:\n    image: backuphub:dev\n' > docker-compose.override.yml
trap 'docker compose down -t 5 2>/dev/null; docker run --rm -v "$t:/t" --entrypoint sh backuphub:dev -c "rm -rf /t/* /t/.env"; rmdir "$t"' EXIT
state() { for _ in $(seq 60); do s=$(curl -sk --max-time 3 "https://127.0.0.1:$1/api/state") && grep -q "$2" <<<"$s" && return; sleep 0.5; done; echo "no answer with $2 on port $1: $s"; docker compose logs --tail 30; exit 1; }
post() { curl -sk --fail-with-body -b jar -c jar -H 'Content-Type: application/json' -d "$3" "https://127.0.0.1:$1/api$2" || { echo " failed: $2"; exit 1; }; }
docker compose up -d && state 8443 '"role":"new"'
code=$(docker compose logs | grep -oE 'setup code: [0-9a-f]+' | awk '{print $3}')
post 8443 /setup "{\"code\":\"$code\",\"password\":\"correct horse battery\"}"
post 8443 /role '{"role":"both"}'; state 8443 '"other_port":8444'; state 8444 '"role":"client"'
post 8443 /server/storage '{"disk":"/storage"}'; sleep 3; state 8443 '"role":"server"'
# A folder from .env, other ports, and the choices kept by a new container.
printf 'HUB_PORT=9443\nHUB_SECOND_PORT=9444\n' > .env; docker compose up -d && state 9443 '"other_port":9444' && state 9444 '"role":"client"'
curl -sk --fail-with-body -X PUT -b jar -H "Content-Type: application/json" -d "{\"address\":\"127.0.0.1\"}" https://127.0.0.1:9443/api/server/address || exit 1
for _ in $(seq 20); do curl -sk -o /dev/null https://127.0.0.1:8200/ && { echo; echo "INSTALL CHECK PASSED"; exit 0; }; sleep 0.5; done
echo "the storage service is not reachable"; exit 1
