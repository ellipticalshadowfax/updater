#!/bin/sh
# Push a built server_root/ from the signing machine to the Pi. Run on the signing/build machine.
#
#   PI_HOST=192.0.2.10 PI_USER=deploy scripts/push.sh [-n] [-p] /path/to/server_root
#
# Environment (all but PI_HOST have defaults):
#   PI_HOST      address of the Pi on the MANAGEMENT VLAN (required)
#   PI_USER      deploy account on the Pi              (default: deploy)
#   PI_PORT      ssh port                              (default: 22)
#   PI_BASE      library base dir on the Pi            (default: /srv/library)
#   PI_SSH_KEY   ssh identity file to use              (default: ssh's own choice)
#   PUSH_LOCAL_DIR  test mode: use this local dir as PI_BASE, no ssh at all
# Option -n: dry run (verify locally, show what rsync would send, change nothing).
# Option -p: partial release: the manifest may list files that are not in store/ here or on the Pi (a drive that already
#            holds them; see `libsync build --manifest-only`). Those files cannot be downloaded until they are uploaded.
#
# Remote layout (created by the runbook, not by this script):
#   $PI_BASE/store/<sha256>               shared by all releases
#   $PI_BASE/blocks/<sha256>              optional block-hash lists, shared by all releases
#   $PI_BASE/releases/<id>/               manifest.json, manifest.json.sig, delegation.json(.sig), store -> ../../store,
#                                         blocks -> ../../blocks (only when $PI_BASE/blocks exists)
#   $PI_BASE/current -> releases/<id>     what nginx serves
#
# Order: (1) local verify, (2) store files and block lists, (3) new release dir, (4) one atomic symlink swap.
# Clients therefore never see a manifest whose files are not yet on the server, and never see
# a manifest without its matching signature. Only 4 named files + store/<hex> + blocks/<hex> are ever sent;
# verify.sh refuses anything else, so keys cannot be pushed by accident.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
dry=0; partial=0
while [ $# -gt 1 ]; do
  case "$1" in -n) dry=1 ;; -p) partial=1 ;; *) break ;; esac
  shift
done
[ $# -eq 1 ] && [ -d "$1" ] || { echo "usage: PI_HOST=... $0 [-n] [-p] <server_root>" >&2; exit 2; }
src=$(cd "$1" && pwd)

PI_USER=${PI_USER:-deploy}; PI_PORT=${PI_PORT:-22}; PI_BASE=${PI_BASE:-/srv/library}
local_mode=0
if [ -n "${PUSH_LOCAL_DIR:-}" ]; then local_mode=1; PI_BASE=$PUSH_LOCAL_DIR
else : "${PI_HOST:?set PI_HOST to the Pi's management-VLAN address}"; fi
case "$PI_BASE" in *[!A-Za-z0-9_./-]*|"") echo "PI_BASE has unsafe characters" >&2; exit 2;; esac

echo "== 1/4 verifying $src"
if [ $partial -eq 1 ]; then sh "$here/verify.sh" --partial "$src"; else sh "$here/verify.sh" "$src"; fi

if [ $local_mode -eq 1 ]; then
  rsh_cmd() { sh -s -- "$@"; }
  dest=$PI_BASE
else
  sshopts="-p $PI_PORT -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes -o BatchMode=yes"
  [ -n "${PI_SSH_KEY:-}" ] && sshopts="$sshopts -i $PI_SSH_KEY"
  # shellcheck disable=SC2086
  rsh_cmd() { ssh $sshopts "$PI_USER@$PI_HOST" sh -s -- "$@"; }
  dest="$PI_USER@$PI_HOST:$PI_BASE"
fi
rs() {  # rsync wrapper; no owner/group/times from this machine are preserved
  if [ $local_mode -eq 1 ]; then rsync "$@"; else rsync -e "ssh $sshopts" "$@"; fi
}
common="-rp --chmod=D755,F644 --partial --partial-dir=.rsync-partial --no-owner --no-group"
[ $dry -eq 1 ] && common="$common -n -v"

echo "== 2/4 uploading store/ (new files only; content-addressed, resumable)"
# shellcheck disable=SC2086
rs $common --ignore-existing "$src/store/" "$dest/store/"
if [ -d "$src/blocks" ]; then
  # Block lists are tiny and named by the FILE hash, so a changed block size changes a list's content under the
  # same name: send by content (--checksum), not by name. Clients that cannot use a list just check whole files.
  echo "== 2/4 uploading blocks/ (block-hash lists, optional)"
  # shellcheck disable=SC2086
  rs $common --checksum "$src/blocks/" "$dest/blocks/"
fi

if [ $dry -eq 1 ]; then echo "dry run: stopping before release step"; exit 0; fi

if command -v sha256sum >/dev/null 2>&1; then id=$(sha256sum "$src/manifest.json" | cut -c1-16)
else id=$(shasum -a 256 "$src/manifest.json" | cut -c1-16); fi

echo "== 3/4 uploading release $id"
# shellcheck disable=SC2086
rs $common \
  "$src/manifest.json" "$src/manifest.json.sig" "$src/delegation.json" "$src/delegation.json.sig" \
  "$dest/releases/$id.tmp/"

echo "== 4/4 activating release $id (atomic)"
rsh_cmd "$PI_BASE" "$id" "$partial" <<'REMOTE'
set -eu
base=$1; id=$2; partial=$3
cd "$base/releases"
tmp="$id.tmp"
# every file the manifest lists must already be in store/ (guards against a half-finished upload)
if [ "$partial" != 1 ]; then
  grep -o '"h"[[:space:]]*:[[:space:]]*"[0-9a-f]\{64\}"' "$tmp/manifest.json" | grep -o '[0-9a-f]\{64\}' | sort -u |
  while IFS= read -r h; do
    [ -f "$base/store/$h" ] || { echo "REMOTE: store/$h missing, not activating" >&2; exit 1; }
  done
fi
# Identical, boring timestamps so Last-Modified headers reveal nothing about the build.
find "$base/store" -type f -exec touch -d '2000-01-01T00:00:00Z' {} +
touch -d '2000-01-01T00:00:00Z' "$tmp/manifest.json" "$tmp/manifest.json.sig" "$tmp/delegation.json" "$tmp/delegation.json.sig"
rm -rf "$id"; ln -s ../../store "$tmp/store"
if [ -d "$base/blocks" ]; then
  find "$base/blocks" -type f -exec touch -d '2000-01-01T00:00:00Z' {} +
  ln -s ../../blocks "$tmp/blocks"
fi
mv "$tmp" "$id"
ln -s "releases/$id" "$base/.current.new"
mv -T "$base/.current.new" "$base/current"      # the atomic switch
# keep the active release and the one before it; remove older ones
ls -1t "$base/releases" | tail -n +3 | while IFS= read -r old; do rm -rf "$base/releases/$old"; done
echo "active release: $id"
REMOTE
echo "done. Not automated on purpose: removing unreferenced store files (see runbook, 'Pruning')."
