#!/bin/bash
# Runs every test in its own throwaway container, at most 6 at once, and no more than there are processors, each with a hard time limit.
cd "$(dirname "$0")/.." || exit 1
export ROOT=$PWD LOGS=$(mktemp -d); trap 'rm -rf "$LOGS"' EXIT
one() {
  local t0=$SECONDS
  timeout -k 5 150 docker run --rm --init --cpus 2 --memory 1g -e PYTHONDONTWRITEBYTECODE=1 \
    -v "$ROOT/app:/srv/app:ro" -v "$ROOT/tests:/srv/tests:ro" -v "$ROOT/native:/srv/native:ro" \
    --entrypoint python backuphub:dev -W ignore -m unittest "$1" >"$LOGS/$1" 2>&1
  code=$?
  if [ $code = 0 ]; then echo "ok    $((SECONDS-t0))s  $1"; else echo "FAIL  $1 (exit $code)"; cat "$LOGS/$1"; exit 1; fi
}
export -f one
only=${1:-.}
tests=$(awk 'FNR==1{m=FILENAME; sub(/.*\//,"",m); sub(/\.py$/,"",m)} /^class .*TestCase/{c=$2; sub(/\(.*/,"",c)} /^    def test_/{t=$2; sub(/\(.*/,"",t); print "tests." m "." c "." t}' tests/test_*.py | grep -E -- "$only")
[ -n "$tests" ] || { echo "no tests found"; exit 1; }
# Slowest first, so one long test does not run alone at the end.
tests=$(grep -E "untrusted|delete|e2e|test_compact|incremental$" <<<"$tests"; grep -vE "untrusted|delete|e2e|test_compact|incremental$" <<<"$tests")
echo "$(wc -l <<<"$tests") tests"
xargs -P "$(($(nproc) < 6 ? $(nproc) : 6))" -I{} bash -c 'one {}' <<<"$tests" || { echo "SOME TESTS FAILED"; exit 1; }
echo "ALL PASSED"
