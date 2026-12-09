"""What the user wants on this drive: the selection.

Stored in .library/state.json as two optional fields (old code ignores unknown fields, like notices_seen):
  "wanted":       [entry, ...]   an entry is a collection id, a folder prefix ending in "/" (manifest paths), or one
                                 manifest path. Anything else is ignored. A collection id wins over a same-named path.
  "wanted_known": [collection id, ...]   the collections the drive has already been offered; one in the manifest but not
                                 here is "New" (shown to the user, never downloaded on its own).

No "wanted" field (a drive adopted or imported before the chooser) means "no selection": the importer then behaves as it
always did. `freeze_current` turns such a drive into an explicit "what it has now, nothing new" selection; the launcher
calls it before it offers the first update to a drive that has no selection yet.

A file is wanted if its path is covered by a ticked entry, or it is a sidecar (`with` link) of a wanted file. An
atomic collection is all or nothing: if any of its files is wanted, all are. The selection only decides what is
downloaded: nothing here ever deletes a file from the drive (removal stays in libsync.library).
"""
import os

from . import manifest, state

WANTED_KEY = "wanted"
KNOWN_KEY = "wanted_known"


class Selection(object):
    def __init__(self, wanted=(), known=()):
        self.wanted = _clean(wanted)
        self.known = _clean(known)

    def __eq__(self, other):
        return isinstance(other, Selection) and (self.wanted, self.known) == (other.wanted, other.known)

    def __ne__(self, other):
        return not self == other

    def __repr__(self):
        return "Selection(wanted=%r, known=%r)" % (self.wanted, self.known)

    def copy(self):
        return Selection(self.wanted, self.known)

    def with_entry(self, entry, on=True):
        w = set(self.wanted)
        (w.add if on else w.discard)(entry)
        return Selection(w, self.known)

    def with_known(self, man):
        """Everything in this manifest has now been offered (the user confirmed the New collections)."""
        return Selection(self.wanted, set(self.known) | set(man["collections"]))


def _clean(items):
    return sorted(set(x for x in items if isinstance(x, str) and x))


def from_state(st):
    """The Selection recorded in a loaded state dict, or None when the drive has none."""
    w = st.get(WANTED_KEY)
    if not isinstance(w, list):
        return None
    k = st.get(KNOWN_KEY)
    return Selection(w, k if isinstance(k, list) else ())


def put_in_state(st, sel):
    if sel is None:
        st.pop(WANTED_KEY, None)
        st.pop(KNOWN_KEY, None)
    else:
        st[WANTED_KEY], st[KNOWN_KEY] = list(sel.wanted), list(sel.known)
    return st


def carry(old, new):
    """Copy the selection fields from one state dict to the next (import, adopt)."""
    for k in (WANTED_KEY, KNOWN_KEY):
        if k in old:
            new[k] = old[k]
    return new


def load_selection(lib):
    return from_state(state.load_state(lib))


def save_selection(lib, sel):
    """Record the selection (None clears it, back to the old behaviour). Touches state.json only."""
    st = state.load_state(lib)
    state.save_state(lib, put_in_state(st, sel))


def default_selection(man):
    """the publisher's defaults: the default collections ticked, every collection offered."""
    ids = sorted(man["collections"])
    return Selection([c for c in ids if manifest.collection_default(man["collections"][c])], ids)


def freeze_current(lib, man=None):
    """For a drive with no selection: record exactly the files it has now (and every collection of the current
    manifest as already offered), so an update brings nothing new on its own. Returns the Selection. A drive that
    already has one is left alone. `man` defaults to the library's own installed manifest."""
    st = state.load_state(lib)
    sel = from_state(st)
    if sel is not None:
        return sel
    if man is None:
        p = state.meta_path(lib, "manifest.json")
        with open(p, "rb") as f:
            man = manifest.parse_manifest(f.read())
    sel = Selection(sorted(st["have"]), sorted(man["collections"]))
    state.save_state(lib, put_in_state(st, sel))
    return sel


def _matcher(sel):
    ids, folders, exact = set(), set(), set()
    for x in sel.wanted:
        if x.endswith("/"):
            folders.add(x)
        else:
            exact.add(x)
            ids.add(x)
    return ids, folders, exact


def _direct(sel, e, ids, folders, exact):
    p = e["path"]
    if e["col"] in ids or p in exact:
        return True
    i = p.find("/")
    while i != -1:
        if p[:i + 1] in folders:
            return True
        i = p.find("/", i + 1)
    return False


def wanted_files(man, sel):
    """The set of manifest paths the selection wants. sel None: every file (no selection)."""
    files = man["files"]
    if sel is None:
        return set(e["path"] for e in files)
    ids, folders, exact = _matcher(sel)
    out = set(e["path"] for e in files if _direct(sel, e, ids, folders, exact))
    for side, main in manifest.valid_links(files).items():        # a sidecar follows its main file
        if main in out:
            out.add(side)
    atomic = [cid for cid, c in man["collections"].items() if c["atomic"]]
    if atomic:                                                      # atomic: all or nothing
        by_col = {}
        for e in files:
            by_col.setdefault(e["col"], []).append(e["path"])
        for cid in atomic:
            mine = by_col.get(cid, [])
            if any(p in out for p in mine):
                out.update(mine)
    return out


def new_collections(man, sel):
    """Collection ids in the manifest the drive was never offered. No selection: nothing is new."""
    if sel is None:
        return []
    return sorted(c for c in man["collections"] if c not in set(sel.known))


def _zero():
    return {"have": (0, 0), "queued": (0, 0), "not_wanted": (0, 0), "removed": (0, 0), "total": (0, 0)}


def _add(d, key, size):
    n, b = d[key]
    d[key] = (n + 1, b + size)
    n, b = d["total"]
    d["total"] = (n + 1, b + size)


def statuses(man, sel, have, removed=()):
    """Counts and bytes per collection and per folder: {collection id: {"title", "new", "default", "atomic",
    "counts": C, "folders": {"Books/History/": C, ...}}} where C = {"have", "queued", "not_wanted", "removed",
    "total"}, each (files, bytes). have: {path: [hash, size, col]} (state["have"] or live_entries); a file counts as
    "have" when the drive holds that path with the manifest's hash. "queued" = wanted and not on the drive (an update
    would download it); "removed" = the user's tombstoned contents (never downloaded); "not_wanted" = not on the drive
    and not ticked. Folders are the manifest's own folder prefixes inside the collection."""
    want = wanted_files(man, sel)
    gone = set(removed)
    new = set(new_collections(man, sel))
    out = {}
    for cid, c in sorted(man["collections"].items()):
        out[cid] = {"title": c["title"], "new": cid in new, "default": manifest.collection_default(c),
                    "atomic": c["atomic"], "counts": _zero(), "folders": {}}
    for e in man["files"]:
        o = out[e["col"]]
        ent = have.get(e["path"])
        if ent is not None and ent[0] == e["h"]:
            key = "have"
        elif e["h"] in gone:
            key = "removed"
        elif e["path"] in want:
            key = "queued"
        else:
            key = "not_wanted"
        _add(o["counts"], key, e["size"])
        p = e["path"]
        i = p.find("/")
        while i != -1:
            _add(o["folders"].setdefault(p[:i + 1], _zero()), key, e["size"])
            i = p.find("/", i + 1)
    return out
