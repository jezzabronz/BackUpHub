#!/bin/bash
# Backs up through Tailscale between throwaway containers, with our own control server (headscale). Needs internet access,
# because Tailscale always wants a relay to fall back on.
cd "$(dirname "$0")/.." || exit 1
n=backuphub-ts-$$; cfg=$(mktemp -d); chmod 755 "$cfg"
trap 'docker rm -f $n-hs $n-server $n-home $n-away $n-other >/dev/null 2>&1; docker network rm $n >/dev/null 2>&1; rm -rf "$cfg"' EXIT
fail() { echo "FAILED: $*"; for x in server home away; do echo "-- $x"; docker logs $n-$x 2>&1 | grep -v code | tail -8; done; exit 1; }
cat > "$cfg/config.yaml" <<'Y'
server_url: http://hs:8080
listen_addr: 0.0.0.0:8080
noise: {private_key_path: /var/lib/headscale/noise.key}
prefixes: {v4: 100.64.0.0/10, allocation: sequential}
derp: {server: {enabled: false}, urls: ["https://controlplane.tailscale.com/derpmap/default"], auto_update_enabled: false}
database: {type: sqlite, sqlite: {path: /var/lib/headscale/db.sqlite}}
dns: {magic_dns: false, base_domain: t.example, override_local_dns: false, nameservers: {global: []}}
policy: {mode: file, path: /etc/headscale/policy.json}
Y
cat > "$cfg/policy.json" <<'J'
{"tagOwners": {"tag:backuphub-server": ["t@"], "tag:backuphub-client": ["t@"]},
 "acls": [{"action": "accept", "src": ["autogroup:member"], "dst": ["*:*"]},
          {"action": "accept", "src": ["tag:backuphub-client"], "dst": ["tag:backuphub-server:8443,8200"]}]}
J
net=10.231.77; docker network create --subnet $net.0/24 $n >/dev/null || exit 1
docker run -d --name $n-hs --network $n --ip $net.5 --network-alias hs -v "$cfg:/etc/headscale:ro" headscale/headscale:v0.29.9 serve >/dev/null || exit 1
app() { # name role ip
  docker run -d --name $n-$1 --network $n --ip $3 --memory 1g -e HUB_ROLE=$2 -e HUB_HEARTBEAT=2 -e HUB_TAILSCALE_STUCK=8 -e HUB_TAILSCALE_LOGIN_SERVER=http://hs:8080 -e PYTHONDONTWRITEBYTECODE=1 \
    -v "$PWD/app:/srv/app:ro" -v "$PWD/tests:/srv/tests:ro" --tmpfs /storage --tmpfs /host --tmpfs /targets --tmpfs /data backuphub:dev >/dev/null || exit 1
  for _ in {1..40}; do docker exec $n-$1 test -s /data/setup-code && api $1 GET /state >/dev/null 2>&1 && break; sleep .3; done
  api $1 POST /setup "{\"code\":\"$(docker exec $n-$1 cat /data/setup-code)\",\"password\":\"correct horse battery\"}" >/dev/null || fail "setup $1"
}
api() { docker exec $n-$1 python -W ignore tests/api.py "${@:2}"; }
get() { api "$1" GET "$2" | python3 -c "import json,sys; d=json.load(sys.stdin); print($3)"; }
until_is() { local v; for _ in {1..90}; do v=$(get "$1" "$2" "$3" 2>/dev/null); [ "$v" = "$4" ] && return; sleep .5; done; fail "$1 $2 $3 is '$v', expected '$4'"; }
key() { docker exec $n-hs headscale preauthkeys create -u 1 --tags tag:backuphub-$1 2>/dev/null | tail -1; }
join() { api $1 POST /tailnet "{\"auth_key\":\"$(key $2)\"}" >/dev/null || fail "$1 could not join"; until_is $1 /tailnet 'd["connected"]' True; }
code() { api server POST /server/invites "{\"name\":\"$1\"}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["code"])'; }
backup() { # name job
  api $1 POST /client/jobs/$2/run >/dev/null || fail "$1 could not start job $2"
  until_is $1 /client 'd["runs"][0]["status"] in ("ok","warning","failed")' True
  [ "$(get $1 /client 'd["runs"][0]["status"]')" = ok ] || fail "$1 job $2: $(get $1 /client 'd["runs"][0]["message"]')"
}
jobs() { docker exec $n-$1 sh -c 'mkdir -p /host/docs; head -c 30000000 /dev/urandom > /host/docs/big'; for k in encrypted readable; do api $1 POST /client/jobs "{\"name\":\"$k\",\"kind\":\"$k\",\"paths\":[\"/docs\"]}" >/dev/null || fail jobs; done; }

app server server $net.10 & app home client $net.11 & app away client $net.12 & wait
for _ in {1..40}; do docker exec $n-hs headscale users create t >/dev/null 2>&1 && break; sleep .3; done
api server POST /tailnet '{"auth_key":"not-a-real-key"}' >/dev/null && fail "a bad key was accepted"
[ "$(get server /tailnet 'd["joined"]')" = False ] || fail "a bad key left something behind"
api server PUT /server/address "{\"address\":\"$net.10\"}" >/dev/null
# Paired at home, without Tailscale, as existing machines are.
api home POST /client/pair "{\"code\":\"$(code home)\"}" >/dev/null || fail "pairing at home"
jobs home; backup home 1
join server server & join home client & wait
until_is home /client 'bool(d["server"]["tail"])' True
sleep 1.1; backup home 1; backup home 2
[ "$(get home /client 'd["server"]["via"]')" = direct ] || fail "should prefer the direct way"
echo "at home: direct"
# The server moves to another network, and a different BackUpHub server now answers at its old address.
docker network disconnect $n $n-server; docker network connect --ip $net.20 $n $n-server
app other server $net.10
sleep 12  # by now it has noticed that it is offline
until_is server /tailnet 'd["connected"]' True
until_is home /client 'd["server"]["via"]' tailscale
sleep 1.1; backup home 1; backup home 2
[ "$(get home /client/sources/1/snapshots 'len(d)') $(get home /client/sources/2/snapshots 'len(d)')" = "3 2" ] || fail "backups missing after the move"
[ "$(get other /server 'len(d["clients"])')" = 0 ] || fail "talked to the wrong server"
echo "after the move: through Tailscale, both kinds, older backups still there"
# A new remote client: refused with a hint, then works once it has joined.
c=$(code away)
said=$(api away POST /client/pair "{\"code\":\"$c\"}"); grep -q "connect this machine to Tailscale first" <<<"$said" || fail "no hint: $said, server: $(api server GET /tailnet)"
join away client
said=$(api away POST /client/pair "{\"code\":\"$c\"}") || fail "pairing through Tailscale: $said"
jobs away; backup away 1; sleep 1.1; backup away 2
echo "new remote client: paired and backed up through Tailscale"
# Clients reach only the two ports of the server, and nothing reaches a client.
reach() { docker exec $n-$1 python -c "
from app.tailnet import Tailnet
t = Tailnet.__new__(Tailnet)
try: t.open('$2', $3, 6); print('open')
except OSError: print('closed')"; }
sip=$(get server /tailnet 'd["address"]') hip=$(get home /tailnet 'd["address"]')
docker exec -d $n-server python -m http.server 9999 --bind 127.0.0.1; sleep .5
[ "$(reach away $sip 8443) $(reach away $sip 9999) $(reach away $hip 8443) $(reach server $hip 8443)" = "open closed closed closed" ] || fail "access rules"
# It comes back by itself after a restart (a crash here, since the data is in memory).
docker exec $n-home python -c "
import os,signal
for p in filter(str.isdigit, os.listdir('/proc')):
    try:
        if open(f'/proc/{p}/cmdline').read().startswith('tailscaled'): os.kill(int(p), 9)
    except OSError: pass"
sleep 3; until_is home /tailnet 'd["connected"]' True
sleep 1.1; backup home 2
api home DELETE /tailnet >/dev/null; [ "$(get home /tailnet 'd["joined"]')" = False ] || fail "leaving"
docker exec $n-home test -e /data/tailscale && fail "Tailscale's files were left behind"
echo "TAILNET CHECK PASSED"
