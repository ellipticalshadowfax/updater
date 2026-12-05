"""What an update would change on this drive, in four groups, and what an apply did.

`classify` compares the drive's records with a manifest and returns a Changes object:
  new      files the manifest lists that the drive does not have (nothing downloads on its own: `wanted` says whether
           the selection would fetch it)
  updated  same path, different content, on the drive: a new edition (the Updates list, ticked by default)
  moved    same content, new path: applied automatically, shown afterwards
  removed  on the drive, listed by the previous manifest, not by this one (the Removed list, KEEP by default)
Each item is a dict with search-friendly fields: path, title (file name), type (extension, lower case, no dot),
col, col_title, size. Updated adds old_size; moved has src and dst (path is dst); new adds wanted and atomic.

A file the drive already keeps although the manifest no longer lists it (an earlier KEEP) is not listed again: it is
neither in the previous nor in this manifest. `kept_files` is the core's notion of those, the same one the launcher's
`_kept_files` shows (live managed files that no manifest lists).
"""
import posixpath

from . import plan as planmod, selection as selmod
from .state import live_entries
from .manifest import valid_supersedes


def _fields(path, col, man):
    name = posixpath.basename(path)
    ext = posixpath.splitext(name)[1].lstrip(".").lower()
    c = man["collections"].get(col) or {}
    return {"path": path, "title": name, "type": ext, "col": col, "col_title": c.get("title", col)}


class Changes(object):
    def __init__(self, new, updated, moved, removed):
        self.new, self.updated, self.moved, self.removed = new, updated, moved, removed

    @property
    def empty(self):
        return not (self.updated or self.moved or self.removed)      # "new" is the chooser's business

    def bytes(self, group, accepted=None):
        items = getattr(self, group)
        if accepted is not None:
            items = [i for i in items if i["path"] in accepted]
        return sum(i["size"] for i in items)


def classify(lib, man, st, find=None, removed=None, selection=None, prev_paths=None):
    """Pure comparison; nothing is written. find(hash, size) is the pack-store lookup (None: nothing is at hand).
    removed: the tombstoned hashes (default st["removed"]). selection: a Selection or None (no selection: all wanted).
    prev_paths: the paths the previous manifest listed (default: none known, so nothing counts as removed)."""
    find = find or (lambda h, s: None)
    removed = set(st["removed"] if removed is None else removed)
    live = live_entries(lib, st)
    target = dict((e["path"], e) for e in man["files"])
    wanted = selmod.wanted_files(man, selection)
    pl = planmod.make_plan(lib, man, st, find, removed, wanted=None)           # moves and deferrals, as an apply would
    moved_dst = dict((m[1], m[0]) for m in pl.moves)
    # supersedes entries whose old copy is on the drive at the exact edition, is not a target and is not taken by a hash
    # move: {by: [old paths]}. Such a by is an update of those files (C3), not a new file.
    replacing = {}
    sources = set(moved_dst.values())
    for sup in valid_supersedes(man):
        ent = live.get(sup["old"])
        if sup["old"] not in target and sup["old"] not in sources and ent is not None and ent[0] == sup["h"]:
            replacing.setdefault(sup["by"], []).append(sup["old"])
    new, updated, moved = [], [], []
    for p in sorted(target):
        e = target[p]
        if e["h"] in removed or e["col"] in pl.deferred:
            continue
        ent = live.get(p)
        if ent is not None and ent[0] == e["h"]:
            continue
        if ent is not None:
            d = _fields(p, e["col"], man)
            d.update(size=e["size"], old_size=ent[1], atomic=bool(man["collections"][e["col"]]["atomic"]))
            updated.append(d)
        elif p in moved_dst:
            d = _fields(p, e["col"], man)
            d.update(size=e["size"], src=moved_dst[p], dst=p)
            moved.append(d)
        elif p in replacing and p in wanted:
            olds = sorted(replacing[p])
            d = _fields(p, e["col"], man)
            d.update(size=e["size"], old_size=sum(live[q][1] for q in olds), replaces=olds,
                     atomic=bool(man["collections"][e["col"]]["atomic"]))
            updated.append(d)
        else:
            d = _fields(p, e["col"], man)
            d.update(size=e["size"], wanted=p in wanted, atomic=bool(man["collections"][e["col"]]["atomic"]))
            new.append(d)
    gone = []
    prev = None if prev_paths is None else set(prev_paths)
    for q in sorted(live):
        if q in target or q in sources or prev is None or q not in prev:
            continue
        if live[q][2] in pl.deferred:
            continue
        d = _fields(q, live[q][2], man)
        d["size"] = live[q][1]
        gone.append(d)
    return Changes(new, updated, moved, gone)


def kept_files(lib, man=None):
    """[{path, size, col}] live managed files that the installed manifest does not list: the files a user chose to
    keep when the server dropped them (and, in the launcher, everything a partial update held back). This is the core
    equivalent of launcher/model.py `_kept_files` (which adds System filtering and a display status on top)."""
    from . import library, state
    man = man if man is not None else library._local_manifest(lib)
    if not man:
        return []
    listed = set(e["path"] for e in man["files"])
    st = state.load_state(lib)
    return [{"path": p, "size": e[1], "col": e[2]} for p, e in sorted(live_entries(lib, st).items()) if p not in listed]


class Summary(object):
    """What an apply did (counts and lists), for the Moved summary shown afterwards."""

    def __init__(self, plan):
        self.moved = [{"src": s, "dst": d} for s, d, _old in plan.moves]
        self.updated = [{"path": p, "old_size": o, "size": n} for p, o, n in plan.updated]
        self.refused = list(plan.refused)               # new editions the user declined (a declined replacement may never
        #                                                 have been on the drive): the old one stays
        self.kept = [{"path": p, "size": s} for p, s in plan.kept]
        self.deleted = [{"path": p, "size": s} for p, s in plan.deleted]
        self.replaced = [{"old": o, "new": n} for o, n, _s in plan.replaced]
        # retired for another reason: the content was tombstoned, or the path was in the way of a new file or folder
        # (not a ticked deletion, not an old edition replaced by its successor: those are counted on their own)
        counted = set(d[0] for d in plan.deleted) | set(r[0] for r in plan.replaced)
        self.retired = [p for p, _s in plan.retire if p not in counted]

    def counts(self):
        return dict((k, len(getattr(self, k)))
                    for k in ("moved", "updated", "refused", "kept", "deleted", "retired", "replaced"))
