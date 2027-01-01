#!/bin/bash
# Safe copies of real database servers in Docker, which are then loaded into empty ones. They only live in memory.
cd "$(dirname "$0")/.." || exit 1
n=bhtest-$$; trap 'docker rm -f $n-maria $n-mysql $n-pg >/dev/null 2>&1' EXIT
images=${IMAGES:-maria mysql pg}
start() { docker run -d --name "$n-$1" --network none --memory 1500m --tmpfs /var/lib/mysql:size=900m --tmpfs /var/lib/postgresql:size=900m "${@:2}" >/dev/null; }
want() { [[ " $images " == *" $1 "* ]]; }
if want maria; then start maria -e MARIADB_ROOT_PASSWORD="it's a \$ecret" mariadb:11 & fi
if want mysql; then start mysql -e MYSQL_ROOT_PASSWORD=secret2 mysql:latest & fi
if want pg; then start pg -e POSTGRES_USER=boss -e POSTGRES_PASSWORD=secret3 postgres:17 & fi
wait
maria() { docker exec -i -e MYSQL_PWD="it's a \$ecret" $n-maria mariadb -uroot "$@"; }
mysql() { docker exec -i -e MYSQL_PWD=secret2 $n-mysql mysql -uroot "$@"; }
pg() { docker exec -i $n-pg psql -q -U boss "$@"; }
# The images start once to set themselves up, then again for real, so wait for a server that stays.
ready() { for _ in $(seq 90); do if docker logs "$n-$1" 2>&1 | grep -qE "$2" && "$1" ${3:+"$3" "$4"} <<<'SELECT 1;' >/dev/null 2>&1; then return 0; fi; sleep 1; done; echo "$1 did not start"; docker logs --tail 20 "$n-$1"; exit 1; }
if want maria; then ready maria 'init process done' || exit 1; maria <<<"CREATE DATABASE shop; CREATE TABLE shop.t(a TEXT); INSERT INTO shop.t VALUES('kākāpō');" || exit 1; fi
if want mysql; then ready mysql 'init process done' || exit 1; mysql <<<"CREATE DATABASE shop; CREATE TABLE shop.t(a TEXT); INSERT INTO shop.t VALUES('kea');" || exit 1; fi
if want pg; then ready pg 'init process complete' -d postgres || exit 1; pg -d postgres <<<"CREATE TABLE t(a TEXT); INSERT INTO t VALUES('weka');" || exit 1; fi
out=$(mktemp -d); trap 'docker rm -f $n-maria $n-mysql $n-pg >/dev/null 2>&1; docker run --rm -v "$out:/out" --entrypoint sh backuphub:dev -c "rm -rf /out/*"; rmdir "$out"' EXIT
docker run --rm -i --network none -e HUB_RESERVE=0 -e PYTHONPATH=/srv -v /var/run/docker.sock:/host/run/docker.sock -v "$out:/out" --entrypoint python backuphub:dev - "$n" <<'PY' || exit 1
import os, sys
from app.databases import Docker, DatabaseError
d = Docker("/host")
mine = [x for x in d.databases() if x["name"].startswith(sys.argv[1])]  # never another one on this machine
print([x["kind"] for x in mine])
for x in mine:
    d.dump(x, f"/out/{x['name']}.sql")
    print(x["name"], os.path.getsize(f"/out/{x['name']}.sql"), "bytes")
try:
    d.dump({**mine[0], "id": "nothere"}, "/out/none")
except DatabaseError as e:
    print("refused as it should:", e)
else:
    raise SystemExit("a missing container was not noticed")
os.unlink("/out/none")
os.chmod("/out", 0o755)
PY
check() { [ "$2" = "$3" ] || { echo "$1 gave back '$2' and not '$3'"; exit 1; }; echo "$1 came back"; }
if want maria; then maria <<<"DROP DATABASE shop"; maria < "$out/$n-maria.sql" || exit 1; check maria "$(maria -N <<<'SELECT a FROM shop.t')" kākāpō; fi
if want mysql; then mysql <<<"DROP DATABASE shop"; mysql < "$out/$n-mysql.sql" || exit 1; check mysql "$(mysql -N <<<'SELECT a FROM shop.t')" kea; fi
if want pg; then pg -d postgres <<<"DROP TABLE t"; pg -d postgres < "$out/$n-pg.sql" >/dev/null 2>&1; check pg "$(pg -d postgres -tA <<<'SELECT a FROM t')" weka; fi
echo "DATABASE CHECK PASSED"
