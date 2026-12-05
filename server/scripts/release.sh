#!/bin/sh
# Thin wrapper: build + verify + leak-scan + push in one go, on the SIGNING machine.
#   PI_HOST=... PI_USER=... server/scripts/release.sh --spec S --source D --key K --delegation DEL \
#       --trust trust.json --out NEW_EMPTY_DIR --push [--warn-days 30] [--forbid NAME ...] [--dry-run]
# Without --push it only builds and verifies. See docs/operator-runbook.md, "One-command release".
set -eu
here=$(cd "$(dirname "$0")" && pwd)
PYTHONPATH="$here/../../core${PYTHONPATH:+:$PYTHONPATH}" exec python3 -m libsync release "$@"
