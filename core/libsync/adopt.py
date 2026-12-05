"""Adopt: make a folder that already holds a release's files a library at that release, copying nothing.

For a drive that was filled by hand (or built from a master copy): the publisher builds a MANIFEST-ONLY pack
(`libsync build --manifest-only`), and `adopt` checks the signed manifest against the folder and writes the
.library records, as if the files had arrived by an import. Later updates then fetch only what changed.
"""
import os

from . import commit, manifest, notices, selection, state
from .errors import LibsyncError
from .paths import to_os
from .util import atomic_write, sha256_file

SHOW = 5


def adopt_library(lib, pack, anchors, verify=False, now=None, progress=None, refresh=False):
    """Returns the number of files adopted. Changes nothing unless every file the manifest lists is present with
    the recorded size (and, with verify=True, the recorded SHA-256). Files in the folder that the manifest does not
    list are left alone and unmanaged.

    A library that already has records is refused (use import for those), unless refresh=True: then the pack must be
    a NEWER release (higher version, delegation serial not lower) and replaces the records wholesale, which is for a
    publisher who changed files on the drive by hand and published a manifest that describes them. The user's
    removals (tombstones) and shown-notice ids are kept, and a file the user removed need not be present."""
    if not os.path.isdir(lib):
        raise LibsyncError("The library folder does not exist: %s" % lib)
    commit.recover(lib)
    st = state.load_state(lib)
    fresh = st["version"] == 0 and not st["have"]
    if not fresh and not refresh:
        raise LibsyncError("This library already has records (version %d); adopt is only for a fresh folder "
                           "(use --refresh for a newer release of files already on the drive)." % st["version"])
    v = manifest.load_verified(pack, anchors, now=now, min_serial=0 if fresh else st["delegation_serial"])
    if not fresh and v.man["version"] <= st["version"]:
        raise LibsyncError("The pack is version %d; the library is already at version %d." % (v.man["version"], st["version"]))
    removed = set(st["removed"])
    files = [e for e in v.man["files"] if e["h"] not in removed]
    missing, wrong = [], []
    total = sum(e["size"] for e in files) if verify else 0
    done = 0
    for e in files:
        if not state.exists_with_size(lib, e["path"], e["size"]):
            missing.append(e["path"])
            continue
        if verify:
            if sha256_file(to_os(lib, e["path"])) != e["h"]:
                wrong.append(e["path"])
            done += e["size"]
            if progress:
                progress("verify", done, max(total, done))
    if missing or wrong:
        lines = ["Not adopted: %d file(s) missing or the wrong size, %d with a different content hash."
                 % (len(missing), len(wrong))]
        lines += ["  " + p for p in (missing + wrong)[:SHOW]]
        raise LibsyncError("\n".join(lines))
    new = {"format": 1, "version": v.man["version"], "delegation_serial": v.deleg["serial"],
           "have": dict((e["path"], [e["h"], e["size"], e["col"]]) for e in files), "removed": list(st["removed"])}
    if notices.SEEN_KEY in st:
        new[notices.SEEN_KEY] = st[notices.SEEN_KEY]
    selection.carry(st, new)
    for name, data in (("manifest.json", v.man_bytes), ("manifest.json.sig", v.man_sig),
                       ("delegation.json", v.deleg_bytes), ("delegation.json.sig", v.deleg_sig)):
        atomic_write(state.meta_path(lib, name), data)
    atomic_write(state.meta_path(lib, "state.json"), state.state_bytes(new))    # last: this is what makes it adopted
    return len(files)
