#!/bin/sh
# Check a built server_root/ before (or after) pushing it.
#   verify.sh [--no-hash] [--partial] <server_root>
# Checks:
#   - manifest.json, manifest.json.sig, delegation.json, delegation.json.sig exist and are non-empty
#   - store/ holds only files named by 64 lowercase hex chars, each equal to the sha256 of its content
#   - every hash listed in manifest.json exists in store/ (not with --partial: a MANIFEST-ONLY release, built with
#     `libsync build --manifest-only`, lists files that live only on the drives; blocks/ then may name files absent from store/)
#   - blocks/ (optional block-hash lists): hex-named regular files whose name is a store/ file, whose size
#     is a multiple of 16, and whose sha256 is the `bh` the manifest gives; every `bh` in the manifest has its file
#   - nothing else is present (no keys, notes, scripts, hidden files, symlinks)
# Exit 0 = OK, 1 = problem found, 2 = usage error. Needs only POSIX sh, sha256sum (or shasum), grep, find.
set -u
hash=1; partial=0
while [ $# -gt 1 ]; do
  case "$1" in --no-hash) hash=0 ;; --partial) partial=1 ;; *) break ;; esac
  shift
done
[ $# -eq 1 ] && [ -d "$1" ] || { echo "usage: $0 [--no-hash] [--partial] <server_root>" >&2; exit 2; }
root=$1
bad=0
fail() { echo "FAIL: $*" >&2; bad=1; }

if command -v sha256sum >/dev/null 2>&1; then sha() { sha256sum "$1" | cut -d' ' -f1; }
elif command -v shasum >/dev/null 2>&1; then sha() { shasum -a 256 "$1" | cut -d' ' -f1; }
else echo "need sha256sum or shasum" >&2; exit 2; fi

for f in manifest.json manifest.json.sig delegation.json delegation.json.sig; do
  [ -f "$root/$f" ] && [ ! -L "$root/$f" ] || { fail "missing or not a regular file: $f"; continue; }
  [ -s "$root/$f" ] || fail "empty: $f"
done

# Nothing at the top level except the four files, store/ and (optional) blocks/.
for p in "$root"/* "$root"/.[!.]* "$root"/..?*; do
  [ -e "$p" ] || [ -L "$p" ] || continue
  case "$(basename "$p")" in
    manifest.json|manifest.json.sig|delegation.json|delegation.json.sig|store|blocks) ;;
    *) fail "unexpected top-level entry (never push this): $(basename "$p")" ;;
  esac
done
[ -d "$root/store" ] && [ ! -L "$root/store" ] || fail "store/ missing or is a symlink"

# Anything in store/ that is not a plain file with a hex name.
if [ -d "$root/store" ]; then
  find "$root/store" -mindepth 1 \( ! -type f -o -name '.*' \) -print | while IFS= read -r p; do
    echo "FAIL: store/ contains something that is not a regular visible file: $p" >&2
  done | grep -q . && bad=1
  n=0
  tmp=$(mktemp) || exit 2
  trap 'rm -f "$tmp"' EXIT
  find "$root/store" -mindepth 1 -maxdepth 1 -type f -print > "$tmp"
  while IFS= read -r p; do
    name=$(basename "$p")
    case "$name" in
      *[!0-9a-f]*) fail "store/ name is not lowercase hex: $name"; continue ;;
    esac
    [ ${#name} -eq 64 ] || { fail "store/ name is not 64 chars: $name"; continue; }
    n=$((n+1))
    if [ $hash -eq 1 ]; then
      [ "$(sha "$p")" = "$name" ] || fail "content does not match its name: store/$name"
    fi
  done < "$tmp"
  echo "store: $n files checked$([ $hash -eq 0 ] && echo ' (names only, content not hashed)')"
fi

# Every manifest hash must be in store/ (tolerates any JSON spacing; manifest is machine-written).
if [ -f "$root/manifest.json" ]; then
  tmp2=$(mktemp) || exit 2
  grep -o '"h"[[:space:]]*:[[:space:]]*"[0-9a-f]\{64\}"' "$root/manifest.json" | grep -o '[0-9a-f]\{64\}' | sort -u > "$tmp2"
  want=$(wc -l < "$tmp2" | tr -d ' ')
  [ "$want" -gt 0 ] || fail "no file hashes found in manifest.json"
  while IFS= read -r h; do
    [ $partial -eq 1 ] || [ -f "$root/store/$h" ] || fail "manifest lists $h but store/ lacks it"
  done < "$tmp2"
  rm -f "$tmp2"
  echo "manifest: $want distinct hashes listed$([ $partial -eq 1 ] && echo ' (partial: store/ not required to hold them)')"
fi

# Block lists (optional). Names: lowercase hex of a store/ file; content: multiple of 16 bytes whose sha256 the manifest names.
if [ -e "$root/blocks" ] || [ -L "$root/blocks" ]; then
  if [ ! -d "$root/blocks" ] || [ -L "$root/blocks" ]; then fail "blocks/ is not a plain directory"
  else
    find "$root/blocks" -mindepth 1 \( ! -type f -o -name '.*' \) -print | while IFS= read -r p; do
      echo "FAIL: blocks/ contains something that is not a regular visible file: $p" >&2
    done | grep -q . && bad=1
    tmp3=$(mktemp) || exit 2
    tmp4=$(mktemp) || exit 2
    grep -o '"bh"[[:space:]]*:[[:space:]]*"[0-9a-f]\{64\}"' "$root/manifest.json" 2>/dev/null | grep -o '[0-9a-f]\{64\}' | sort -u > "$tmp3"
    : > "$tmp4"
    nb=0
    find "$root/blocks" -mindepth 1 -maxdepth 1 -type f -print > "$tmp4.l"
    while IFS= read -r p; do
      name=$(basename "$p")
      case "$name" in
        *[!0-9a-f]*) fail "blocks/ name is not lowercase hex: $name"; continue ;;
      esac
      [ ${#name} -eq 64 ] || { fail "blocks/ name is not 64 chars: $name"; continue; }
      [ $partial -eq 1 ] || [ -f "$root/store/$name" ] || fail "blocks/$name has no matching store/ file"
      sz=$(wc -c < "$p" | tr -d ' ')
      { [ "$sz" -gt 0 ] && [ $((sz % 16)) -eq 0 ]; } || fail "blocks/$name size is not a positive multiple of 16: $sz"
      nb=$((nb+1))
      if [ $hash -eq 1 ]; then
        bh=$(sha "$p")
        grep -qx "$bh" "$tmp3" || fail "blocks/$name is not the block list the manifest names (bh)"
        echo "$bh" >> "$tmp4"
      fi
    done < "$tmp4.l"
    if [ $hash -eq 1 ]; then
      sort -u "$tmp4" > "$tmp4.s"
      while IFS= read -r bh; do
        grep -qx "$bh" "$tmp4.s" || fail "manifest names block list $bh but blocks/ lacks it"
      done < "$tmp3"
    fi
    echo "blocks: $nb lists checked$([ $hash -eq 0 ] && echo ' (names and sizes only)')"
    rm -f "$tmp3" "$tmp4" "$tmp4.l" "$tmp4.s"
  fi
fi

if [ $bad -eq 0 ]; then echo "OK: $root"; exit 0; fi
echo "PROBLEMS FOUND: do not push" >&2
exit 1
