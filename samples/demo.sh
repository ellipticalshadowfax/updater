#!/bin/sh
# End-to-end demo with the sample library: publisher -> new drive -> friend pack. Uses a scratch dir.
set -e
here=$(cd "$(dirname "$0")" && pwd)
export PYTHONPATH="$here/../core"
w=$(mktemp -d); trap 'rm -rf "$w"' EXIT
ls() { python3 -m libsync "$@"; }
for k in root backup signing; do ls keygen "$w/$k.key" | tail -1 > "$w/$k.pub"; done
ls trust --root "$(cat "$w/root.pub")" --backup-root "$(cat "$w/backup.pub")" "$w/trust.json"
ls delegate --root-key "$w/root.key" --signing-pub "$(cat "$w/signing.pub")" --serial 1 --days 365 --out "$w/d/delegation.json"
ls build --spec "$here/spec.json" --source "$here/source" --key "$w/signing.key" --delegation "$w/d/delegation.json" --out "$w/server_root"
mkdir "$w/drive" "$w/friend"
ls preview --lib "$w/drive" --pack "$w/server_root" --trust "$w/trust.json"
ls import  --lib "$w/drive" --pack "$w/server_root" --trust "$w/trust.json"
ls remove  --lib "$w/drive" Video/480p/lesson.mp4
ls status  --lib "$w/drive"
ls request --lib "$w/friend" --out "$w/request.json" --max-gb 1
ls fill    --lib "$w/drive" --request "$w/request.json" --out "$w/pack" --trust "$w/trust.json"
ls import  --lib "$w/friend" --pack "$w/pack" --trust "$w/trust.json"
