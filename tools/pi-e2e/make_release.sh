#!/bin/sh
# Build a throwaway TEST release in $T (keys, trust, delegation, random test content). Test keys only:
# never reuse them for a real release. Releases are cumulative:
#   1  books + a 5 MiB and a 12 MiB random file (block hashes and slow mode get exercised)
#   2  adds book6 and a plain-text notice (no address, no root signature needed)
#   3  adds a notice with an address, signed by the TEST root key (System/notices.json.sig)
#   4  adds a 25 MiB random file (for the interrupted-download and resume test)
# Usage: make_release.sh <scratch-dir> <1|2|3|4>      (run from anywhere; needs the system python3 with PyNaCl)
set -eu
T=$1; N=${2:-1}
REPO=$(cd "$(dirname "$0")/../.." && pwd)
export PYTHONPATH=$REPO/core
PY=${PY:-/usr/bin/python3}
ls() { $PY -m libsync "$@"; }
mkdir -p "$T/keys" "$T/deleg"
if [ ! -f "$T/keys/root.key" ]; then
  for k in root backup signing; do ls keygen "$T/keys/$k.key" | tail -1 > "$T/keys/$k.pub"; done
  ls trust --root "$(cat "$T/keys/root.pub")" --backup-root "$(cat "$T/keys/backup.pub")" "$T/trust.json"
  ls delegate --root-key "$T/keys/root.key" --signing-pub "$(cat "$T/keys/signing.pub")" --serial 1 --days 90 --out "$T/deleg/delegation.json"
fi
S=$T/source
mkdir -p "$S/test-books" "$S/test-data" "$S/test-video" "$S/test-system"
if [ ! -f "$S/test-books/book1.txt" ]; then
  for i in 1 2 3 4 5; do printf 'Test book %s. Placeholder text for an end-to-end test.\n' "$i" > "$S/test-books/book$i.txt"; done
  $PY - "$S" <<'EOF'
import os, sys
s = sys.argv[1]
open(os.path.join(s, "test-data", "blob-5mb.bin"), "wb").write(os.urandom(5 * 1024 * 1024 + 123))
open(os.path.join(s, "test-video", "clip-12mb.bin"), "wb").write(os.urandom(12 * 1024 * 1024))
EOF
fi
[ "$N" -ge 2 ] && printf 'Test book 6, added in release 2.\n' > "$S/test-books/book6.txt"
if [ "$N" -ge 4 ] && [ ! -f "$S/test-data/blob-25mb.bin" ]; then
  $PY -c "import os,sys;open(sys.argv[1],'wb').write(os.urandom(25*1024*1024))" "$S/test-data/blob-25mb.bin"
fi
$PY - "$T/spec.json" "$N" <<'EOF'
import json, sys
n = int(sys.argv[2])
col = lambda title, typ, dest, ver: {"title": {"en": title}, "type": typ, "lang": "en", "dest": dest,
                                     "atomic": False, "version": ver}
spec = {"version": n, "collections": {
    "test-books": col("Test books", "books", "Books/Test", 2 if n >= 2 else 1),
    "test-data": col("Test data", "data", "Data/Test", 2 if n >= 4 else 1),
    "test-video": col("Test video", "video", "Video/Test", 1)}}
if n >= 2:
    spec["collections"]["test-system"] = col("System", "books", "System", n - 1)
json.dump(spec, open(sys.argv[1], "w"), indent=1)
EOF
rm -f "$S/test-system/notices.json" "$S/test-system/notices.json.sig"
if [ "$N" -ge 2 ]; then
  ls notice --out "$S/test-system" --id test-n1 --date 2026-12-01 --expires 2027-01-31 \
    --title-en "Test notice" --text-en "This is a plain test notice delivered with the update." \
    --title-es "Aviso de prueba" --text-es "Este es un aviso de prueba que llega con la actualizacion."
fi
if [ "$N" -ge 3 ]; then
  ls notice --out "$S/test-system" --id test-n2 --date 2026-12-01 --expires 2027-01-31 \
    --title-en "Address test" --text-en "Example only: visit http://example.invalid/test for details." \
    --title-es "Prueba de direccion" --text-es "Solo ejemplo: visite http://example.invalid/test para mas datos." \
    --root-key "$T/keys/root.key" --trust "$T/trust.json"
fi
rm -rf "$T/server_root_$N"
ls build --spec "$T/spec.json" --source "$S" --key "$T/keys/signing.key" --delegation "$T/deleg/delegation.json" --out "$T/server_root_$N"
echo "built $T/server_root_$N"
