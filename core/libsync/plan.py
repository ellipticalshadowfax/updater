"""Reconciler: decide what an import must do, without touching the disk.

Inputs: the verified target manifest, local state, a pack-store lookup, and the user's tombstones.
Outputs a Plan of stage copies, zero-cost moves, retirements to _Removed/, and the new `have` map.
"""
from . import paths
from .manifest import TYPES, valid_supersedes
from .state import live_entries


class Plan(object):
    def __init__(self):
        self.stage = []            # (dst_rel, src_abs, size, dst_old_size|None, src_rel|None)
        self.stage_hash = {}       # dst_rel -> expected sha-256 of the staged bytes (commit.execute checks it while copying)
        self.moves = []            # (src_rel, dst_rel, dst_old_size|None)
        self.retire = []           # (rel, size)
        self.missing = []          # target paths nobody can supply right now
        self.fetch = []            # target entries that must come from outside (the download list)
        self.skipped_removed = 0   # target files skipped because the user removed them
        self.deferred = []         # atomic collections postponed until they can be installed whole
        self.new_have = {}
        self.updated = []          # (path, old_size, new_size): a new edition replaces the one on the drive
        self.refused = []          # paths whose new edition the user declined: the old edition stays managed
        self.kept = []             # (path, size): on the drive, no longer in the manifest, kept (default)
        self.deleted = []          # (path, size): dropped by the manifest and ticked for deletion, goes to _Removed/
        self.replaced = []         # (old, by, size): an old edition retired because its replacement is on the drive

    @property
    def need_bytes(self):
        return self.need_bytes_for(False)

    def need_bytes_for(self, consume):
        """Extra drive space the import needs. When the pack is consumed in place, files that come
        from the pack are linked or moved into the library and cost nothing; local duplicates still do."""
        return sum(s[2] for s in self.stage if not (consume and s[4] is None))

    @property
    def missing_bytes(self):
        return sum(size for _h, size in self.fetch_list())

    def fetch_list(self):
        """[(hash, size)] still to obtain, one per hash, highest priority first (books, data, audio, video)."""
        seen, out = set(), []
        for e in sorted(self.fetch, key=lambda e: (e["_rank"], e["prio"], e["path"])):
            if e["h"] not in seen:
                seen.add(e["h"])
                out.append((e["h"], e["size"]))
        return out

    @property
    def vacated(self):
        return set(r for r, _ in self.retire) | set(m[0] for m in self.moves)

    def touched_targets(self):
        return [s[0] for s in self.stage] + [m[1] for m in self.moves]


def make_plan(lib, man, st, find, removed, keep_old=False, wanted=None, accept_updates=None, delete_removed=()):
    """Wanted: None (every file of the manifest, the old behaviour) or a set of manifest paths (selection.wanted_files).
    A file outside it that is not on the drive is simply absent from the plan (not fetched, not tombstoned); one that
    is on the drive stays exactly as it is, whatever edition it is (the selection never deletes).
    Content the drive already holds at another path still moves into place (a layout change costs no bytes).

    Changes. accept_updates: None keeps the old behaviour (a new edition of a wanted file replaces the old
    one); a set of paths accepts exactly those, even for a file that is not ticked, and every other new edition is
    refused: the old edition stays on the drive, recorded and managed. In an atomic collection updates are all or
    nothing: refusing one keeps the whole collection as it is. delete_removed: paths on the drive that the manifest no
    longer lists and that go to _Removed/; every other one is kept, recorded in `have` (and listed in plan.kept).
    keep_old is accepted for old callers and no longer changes anything (kept is now the default)."""
    old = st["have"]
    live = live_entries(lib, st)
    by_hash = {}
    for p in sorted(live):
        by_hash.setdefault(live[p][0], []).append(p)
    files = man["files"]
    target = dict((e["path"], e) for e in files)
    plan = Plan()

    def in_place(e):
        ent = live.get(e["path"])
        return ent is not None and ent[0] == e["h"]

    def obtainable(e):
        return in_place(e) or find(e["h"], e["size"]) is not None or bool(by_hash.get(e["h"]))

    order = dict((t, i) for i, t in enumerate(TYPES))

    def rank(e):
        r = dict(e)
        r["_rank"] = order[man["collections"][e["col"]]["type"]]
        return r

    delete_removed = set(delete_removed)
    # supersedes entries whose old copy is on the drive at the exact edition: {by: [entry]}; they decide whether `by`
    # counts as an update (accept_updates) and which old copies retire once `by` is on the drive.
    replacing = {}
    for sup in valid_supersedes(man):
        ent = live.get(sup["old"])
        if sup["old"] not in target and ent is not None and ent[0] == sup["h"]:
            replacing.setdefault(sup["by"], []).append(sup)
    frozen = set()                                          # atomic collections with a refused update
    if accept_updates is not None:
        for e in files:
            ent = live.get(e["path"])
            if (man["collections"][e["col"]]["atomic"] and ent is not None and ent[0] != e["h"]
                    and e["h"] not in removed and e["path"] not in accept_updates):
                frozen.add(e["col"])

    by_col = {}                                             # files grouped by collection, once
    for e in files:
        by_col.setdefault(e["col"], []).append(e)
    deferred = set()
    for cid, c in man["collections"].items():
        if cid in frozen:
            continue
        if c["atomic"]:
            members = by_col.get(cid, ())
            if wanted is not None and not any(e["path"] in wanted for e in members):
                continue
            need = [e for e in members if e["h"] not in removed and not in_place(e)]
            if any(not obtainable(e) for e in need):
                deferred.add(cid)
                plan.fetch += [rank(e) for e in need if not obtainable(e)]   # fetched whole or not at all
    plan.deferred = sorted(deferred)

    claimed = set()
    for p in sorted(target):
        e = target[p]
        if e["col"] in deferred or e["col"] in frozen:
            if p in live:
                plan.new_have[p] = list(live[p])
                if e["col"] in frozen and live[p][0] != e["h"] and e["h"] not in removed:
                    plan.refused.append(p)
            continue
        if e["h"] in removed:
            plan.skipped_removed += 1
            if p in live:                                   # an older edition still sits here
                plan.retire.append((p, live[p][1]))
            continue
        ent = [e["h"], e["size"], e["col"]]
        if in_place(e):
            plan.new_have[p] = ent
            continue
        is_update = p in live and live[p][0] != e["h"]
        if is_update and accept_updates is not None and p not in accept_updates:
            plan.new_have[p] = list(live[p])                # declined: the old edition stays
            plan.refused.append(p)
            continue
        if p in replacing and p not in live and accept_updates is not None and p not in accept_updates:
            plan.refused.append(p)                          # declined replacement: not fetched, the old copy stays
            continue
        olds = [q for q in by_hash.get(e["h"], []) if q != p]
        mover = next((q for q in olds if q not in target and q not in claimed
                      and old[q][2] not in deferred), None)
        explicit = accept_updates is not None and p in accept_updates and (is_update or p in replacing)
        if wanted is not None and p not in wanted and mover is None and not explicit:
            if p in live:                                   # not ticked: whatever is here stays as it is
                plan.new_have[p] = list(live[p])
            continue
        if mover is not None:                               # layout change: rename, no bytes
            claimed.add(mover)
            plan.moves.append((mover, p, live[p][1] if p in live else None))
            plan.new_have[p] = ent
            if is_update:
                plan.updated.append((p, live[p][1], e["size"]))
            continue
        src, src_rel = find(e["h"], e["size"]), None
        if src is None and olds:
            src_rel = olds[0]
            src = paths.to_os(lib, src_rel)
        if src is None:
            plan.missing.append(p)
            plan.fetch.append(rank(e))
            if p in live:                                   # keep the old edition managed until the new arrives
                plan.new_have[p] = list(live[p])
            if is_update:
                plan.updated.append((p, live[p][1], e["size"]))
            continue
        plan.stage.append((p, src, e["size"], live[p][1] if p in live else None, src_rel))
        plan.stage_hash[p] = e["h"]
        plan.new_have[p] = ent
        if is_update:
            plan.updated.append((p, live[p][1], e["size"]))

    # An old edition retires once its replacement is on the drive at the manifest hash (staged, moved or already in
    # place). A replacement still to be fetched, declined, unwanted, tombstoned or deferred is not in new_have with
    # that hash, so the old copy stays and a later plan applies the entry.
    retired = set()
    for by in sorted(replacing):
        have = plan.new_have.get(by)
        if have is None or have[0] != target[by]["h"]:
            continue
        for sup in replacing[by]:
            if sup["old"] not in claimed:                  # a hash move already took this file
                retired.add(sup["old"])
                plan.retire.append((sup["old"], live[sup["old"]][1]))
                plan.replaced.append((sup["old"], by, live[sup["old"]][1]))

    # Files the manifest no longer lists are kept unless the user ticked them for deletion; one that sits
    # where a new file or folder must go is the only exception (it still goes to _Removed/, nothing is lost).
    tset, tdirs = set(), set()                              # touched paths (lowercase) and all their parent folders
    for t in plan.touched_targets():
        t = t.lower()
        tset.add(t)
        i = t.rfind("/")
        while i > 0 and t[:i] not in tdirs:
            tdirs.add(t[:i])
            i = t.rfind("/", 0, i)

    def in_the_way(q):
        q = q.lower()
        if q in tset or q in tdirs:                         # the same path, or a folder a new file must go into
            return True
        i = q.rfind("/")
        while i > 0:                                        # a touched path is a folder along q's way
            if q[:i] in tset:
                return True
            i = q.rfind("/", 0, i)
        return False

    for q in sorted(live):
        if q in retired:
            continue                                        # already retired as a replaced file, even if ticked too
        if live[q][2] in deferred or live[q][2] in frozen:
            plan.new_have[q] = list(live[q])
        elif q not in target and q not in claimed:
            if q in delete_removed:
                plan.retire.append((q, live[q][1]))
                plan.deleted.append((q, live[q][1]))
            elif in_the_way(q):
                plan.retire.append((q, live[q][1]))
            else:
                plan.new_have[q] = list(live[q])
                plan.kept.append((q, live[q][1]))
    plan.retire.sort()
    plan.deleted.sort()
    plan.replaced.sort()
    plan.kept.sort()
    plan.updated.sort()
    plan.refused.sort()
    return plan


def preflight(lib, plan):
    """Raise before anything is written if a destination is unsafe or cannot exist on Windows."""
    vacated = plan.vacated
    for rel in plan.touched_targets():
        paths.check_fits(lib, rel)
        paths.check_target(lib, rel, vacated)
    for m in plan.moves:
        paths.check_target(lib, m[0])
    for s in plan.stage:
        if s[4]:
            paths.check_target(lib, s[4])
    return plan
