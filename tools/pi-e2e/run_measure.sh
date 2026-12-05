#!/bin/sh
# Operator-run measurement of idle / fast / slow(keepalive) / slow(reconnect) on one test file, against the Pi's onion
# service while it carries ONLY test content. Output goes to $OUT (must NOT be inside a drive folder); delete it after.
#
#   ONION=<test>.onion TOR=/path/to/tor AUTH=/dir/with/test01.auth_private \
#   BIGFILE=<the 12 MiB source file> PY=<python> OUT=<scratch dir> sh run_measure.sh
#
# Runs one at a time (never two Tor measurements at once: they share the uplink and the Pi). Long: about 20 minutes.
# The onion address is only ever passed on the command line, and is masked in the log.
set -u
: "${ONION:?}" "${TOR:?}" "${AUTH:?}" "${BIGFILE:?}" "${OUT:?}"
PY=${PY:-python3}
REPO=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$OUT"
H=$(sha256sum "$BIGFILE" | cut -d' ' -f1)
SIZE=$(stat -c %s "$BIGFILE")
cd "$REPO"
unset TCL_LIBRARY
for run in "idle keepalive" "fast keepalive" "slow keepalive" "slow reconnect"; do
  set -- $run
  echo "=== mode=$1 connection=$2"
  $PY tools/measure_modes.py --onion "$ONION" --tor "$TOR" --auth-dir "$AUTH" --data-dir "$OUT/tordata-$1-$2" \
    --path "/store/$H" --size "$SIZE" --mode "$1" --connection "$2" --idle-seconds 265 \
    --out "$OUT/result-$1-$2.json" --confirm-test-onion 2>&1 | sed "s/$ONION/<onion>/g" | tail -8
done
for f in "$OUT"/result-*.json; do echo "$f"; tr -d '\n ' < "$f"; echo; done
