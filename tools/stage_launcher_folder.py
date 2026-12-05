#!/usr/bin/env python3
"""Stage a built launcher folder as the "Launcher update" collection of ordinary library files.

    python tools/stage_launcher_folder.py <LAUNCHER_FOLDER> --source <SPEC_SOURCE_ROOT> [--name "Launcher update"]
           [--store <PACK>/store] [--known-hashes-out FILE]

What it does, and nothing else:
  * lists every file of the folder with its SHA-256 (the same scan and the same refusals as `libsync launcher-release
    issue`: no trust.json, online.json, ClientAuth, keys, links, device names ...);
  * copies the folder to <SPEC_SOURCE_ROOT>/<name>/ (the folder the spec's launcher collection reads) and writes
    <name>/SHA256SUMS.txt in sha256sum's layout (`<hex>  <relative path>`, LF);
  * with --store, also copies each file to <PACK>/store/<sha256> (the layout push.sh -p uploads), once per content;
  * with --known-hashes-out, writes `<hex>  <name>/<path>` lines for `libsync build --known-hashes`;
  * prints the SHA-256 of SHA256SUMS.txt: the one value the root-signed notice names.

It refuses an existing target folder (never merges into one) and reads nothing but the launcher folder. It never reads,
asks for or writes a key.
"""
import argparse
import hashlib
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.join(os.path.dirname(HERE), "core")
if CORE not in sys.path:
    sys.path.insert(0, CORE)

from libsync import launcher_release  # noqa: E402

SUMS_NAME = "SHA256SUMS.txt"


class StageError(Exception):
    pass


class Staged(object):
    def __init__(self, files, sums_sha256, dest, total_bytes, known_lines):
        self.files, self.sums_sha256, self.dest = files, sums_sha256, dest
        self.total_bytes, self.known_lines = total_bytes, known_lines


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sums_bytes(files):
    return "".join("%s  %s\n" % (f.sha256, f.path) for f in files).encode("utf-8")


def stage(folder, source_root, name="Launcher update", store=None, known_hashes_out=None):
    if not name or name in (".", "..") or "/" in name or "\\" in name or ":" in name:
        raise StageError("The collection folder name must be one plain name, not a path: %r" % name)
    if not os.path.isdir(source_root):
        raise StageError("The spec source folder does not exist: %s" % source_root)
    dest = os.path.join(source_root, name)
    if os.path.lexists(dest):
        raise StageError("%s already exists; remove it yourself first (this tool never merges)." % dest)
    if known_hashes_out and os.path.lexists(known_hashes_out):
        raise StageError("%s already exists; this tool never overwrites." % known_hashes_out)
    if store is not None and not os.path.isdir(store):
        raise StageError("The store folder does not exist: %s" % store)
    try:
        files = launcher_release.scan_folder(folder)      # refuses keys, settings, links, empty folders
    except launcher_release.LauncherReleaseRefused as e:
        raise StageError(str(e))
    if any(f.path == SUMS_NAME for f in files):
        raise StageError("The launcher folder already holds a file called %s." % SUMS_NAME)
    sums = _sums_bytes(files)
    sums_sha = hashlib.sha256(sums).hexdigest()
    tmp = dest + ".partial"
    if os.path.lexists(tmp):
        raise StageError("%s is left over from an earlier run; remove it first." % tmp)
    try:
        for f in files:
            to = os.path.join(tmp, *f.path.split("/"))
            os.makedirs(os.path.dirname(to), exist_ok=True)
            shutil.copyfile(os.path.join(folder, *f.path.split("/")), to)
            if _sha256_file(to) != f.sha256:
                raise StageError("%s changed while it was copied." % f.path)
        with open(os.path.join(tmp, SUMS_NAME), "wb") as out:
            out.write(sums)
        os.rename(tmp, dest)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    known = ["%s  %s/%s" % (f.sha256, name, f.path) for f in files] + ["%s  %s/%s" % (sums_sha, name, SUMS_NAME)]
    if store is not None:
        seen = set()
        for f in files:
            if f.sha256 in seen:
                continue
            seen.add(f.sha256)
            to = os.path.join(store, f.sha256)
            if not os.path.exists(to):
                shutil.copyfile(os.path.join(folder, *f.path.split("/")), to)
        to = os.path.join(store, sums_sha)
        if not os.path.exists(to):
            with open(to, "wb") as out:
                out.write(sums)
    if known_hashes_out:
        with open(known_hashes_out, "wb") as out:
            out.write(("\n".join(known) + "\n").encode("utf-8"))
    return Staged(files, sums_sha, dest, sum(f.size for f in files), known)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("folder", help="the built launcher folder, e.g. dist/modern/Launcher")
    ap.add_argument("--source", required=True, help="the spec's source root; the folder is created inside it")
    ap.add_argument("--name", default="Launcher update", help="folder name under --source (default: Launcher update)")
    ap.add_argument("--store", default=None, help="<PACK>/store: also copy each file there as store/<sha256>")
    ap.add_argument("--known-hashes-out", default=None, help="write `libsync build --known-hashes` lines here")
    a = ap.parse_args(argv)
    try:
        got = stage(a.folder, a.source, a.name, a.store, a.known_hashes_out)
    except StageError as e:
        print("Nothing was staged: %s" % e, file=sys.stderr)
        return 1
    print("Staged %d file(s), %.1f MB, into %s" % (len(got.files), got.total_bytes / 1e6, got.dest))
    print("SHA-256 of %s (the value the notice names):" % SUMS_NAME)
    print(got.sums_sha256)
    return 0


if __name__ == "__main__":
    sys.exit(main())
