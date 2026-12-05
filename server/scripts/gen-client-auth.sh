#!/bin/sh
# Generate a v3 onion client-authorization key pair for one batch of drives.
# Run on the SIGNING / admin machine (never on the Pi). Needs openssl (1.1+/3.x) and base32 (coreutils).
#   gen-client-auth.sh <batch-name> <onion-address-without-.onion> [outdir]
# Writes (mode 600/644), no timestamps in the contents:
#   <outdir>/<batch>.auth          PUBLIC line for the Pi:   descriptor:x25519:<B32>
#   <outdir>/<batch>.auth_private  PRIVATE line for clients: <onion>:descriptor:x25519:<B32>
# Put the .auth file in /var/lib/tor/library_hs/authorized_clients/ on the Pi.
# Ship the .auth_private line inside the launcher bundle for that batch. Keep a copy offline.
set -eu
umask 077
[ $# -ge 2 ] || { echo "usage: $0 <batch-name> <onion-address-without-.onion> [outdir]" >&2; exit 2; }
batch=$1; onion=$2; out=${3:-.}
case "$batch" in *[!A-Za-z0-9_-]*|"") echo "batch name: letters, digits, _ and - only" >&2; exit 2;; esac
case "$onion" in *[!a-z2-7]*) echo "onion address: 56 chars a-z2-7, no .onion" >&2; exit 2;; esac
[ ${#onion} -eq 56 ] || { echo "onion address must be 56 characters" >&2; exit 2; }
mkdir -p "$out"
[ ! -e "$out/$batch.auth" ] || { echo "refusing to overwrite $out/$batch.auth" >&2; exit 1; }
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
openssl genpkey -algorithm x25519 -out "$tmp"
# last 32 bytes of the DER encodings are the raw keys
priv=$(openssl pkey -in "$tmp" -outform DER | tail -c 32 | base32 | tr -d '=\n')
pub=$(openssl pkey -in "$tmp" -pubout -outform DER | tail -c 32 | base32 | tr -d '=\n')
[ ${#priv} -eq 52 ] && [ ${#pub} -eq 52 ] || { echo "unexpected key length" >&2; exit 1; }
echo "descriptor:x25519:$pub" > "$out/$batch.auth"
echo "$onion:descriptor:x25519:$priv" > "$out/$batch.auth_private"
chmod 644 "$out/$batch.auth"; chmod 600 "$out/$batch.auth_private"
echo "wrote $out/$batch.auth (give to the Pi) and $out/$batch.auth_private (give to the batch; keep offline copy)"
