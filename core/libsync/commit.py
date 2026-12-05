"""Crash-safe commit: stage -> journal -> idempotent replay.

1. Copy every new file into .library/staging/ (the library proper is untouched).
2. Write .library/journal.json atomically. From this instant the import WILL complete: recover()
   rolls it forward. Before it, recover() just discards the staging folder.
3. Replay the journal: retire, move, place, then metadata (state.json last). Every operation is
   idempotent (it checks whether its source still exists), so replay can be interrupted and repeated.
4. Remove the journal, then the staging folder.
Existing user files in a destination are renamed to <name>.yours, never overwritten.
"""
import json
import os
import re
import shutil

from . import faults, paths
from .errors import LibsyncError
from .util import atomic_write, copy_file

STAGING = "staging"
JOURNAL = "journal.json"
_STAGE_NAME = re.compile(r"^(\d+|meta-\d+)$")
META_TARGETS = ("manifest.json", "manifest.json.sig", "delegation.json", "delegation.json.sig", "state.json")


def _meta(lib, *parts):
    return os.path.join(lib, paths.META, *parts)


def _rm_tree(path):
    shutil.rmtree(path, ignore_errors=True)
    if os.path.exists(path):
        raise LibsyncError("Could not clean up a temporary folder: %s" % path)


def _unique_yours(dst):
    cand, n = dst + paths.CONFLICT_SUFFIX, 1
    while os.path.lexists(cand):
        n += 1
        cand = "%s%s%d" % (dst, paths.CONFLICT_SUFFIX, n)
    return cand


def _clear_way(dst, old_size, src=None):
    """If something occupies dst that is not the managed file we expect, keep it as .yours."""
    if not os.path.lexists(dst):
        return
    if src is not None:
        try:
            if os.path.samefile(src, dst):
                return
        except OSError:
            pass
    if old_size is not None and os.path.isfile(dst) and not os.path.islink(dst) and os.path.getsize(dst) == old_size:
        return
    os.replace(dst, _unique_yours(dst))


def _try_link(src, dst):
    try:
        os.link(src, dst)
        return True
    except OSError:
        return False


def build_journal(plan, meta_names):
    ops = []
    for rel, size in getattr(plan, "aside", ()):      # "Check my drive" repair only
        ops.append(["aside", rel, size])
    for rel, size in plan.retire:
        ops.append(["retire", rel, size])
    for src, dst, old in plan.moves:
        ops.append(["move", src, dst, old])
    for i, (rel, _src, _size, old, _srel) in enumerate(plan.stage):
        ops.append(["place", str(i), rel, old])
    for i, final in enumerate(meta_names):
        ops.append(["meta", "meta-%d" % i, final])
    return {"format": 1, "ops": ops}


def _validated_ops(j):
    try:
        ops = j["ops"]
        assert j["format"] == 1 and isinstance(ops, list)
        for op in ops:
            kind = op[0]
            if kind in ("retire", "aside"):
                assert len(op) == 3 and type(op[2]) is int
                paths.validate_rel(op[1])
            elif kind == "move":
                assert len(op) == 4 and (op[3] is None or type(op[3]) is int)
                paths.validate_rel(op[1])
                paths.validate_rel(op[2])
            elif kind == "place":
                assert len(op) == 4 and _STAGE_NAME.match(op[1]) and (op[3] is None or type(op[3]) is int)
                paths.validate_rel(op[2])
            elif kind == "meta":
                assert len(op) == 3 and _STAGE_NAME.match(op[1]) and op[2] in META_TARGETS
            else:
                raise AssertionError(kind)
        return ops
    except LibsyncError:
        raise
    except Exception:
        raise LibsyncError("An earlier update was interrupted and its record is damaged. "
                           "Use 'Check my drive' to repair this library.")


def _replay(lib, ops, progress=None):
    stage = _meta(lib, STAGING)
    for n, op in enumerate(ops):
        faults.tick("op")
        if progress:
            progress("apply", n, len(ops))
        kind = op[0]
        if kind == "aside":
            # a damaged managed file: keep it, under a .yours name, so nothing the user has is ever deleted
            src = paths.to_os(lib, op[1])
            if os.path.lexists(src):
                os.replace(src, _unique_yours(src))
            paths.prune_empty_parents(lib, op[1])
        elif kind == "retire":
            _, rel, size = op
            src = paths.to_os(lib, rel)
            if os.path.isfile(src) and not paths.is_link(src) and os.path.getsize(src) == size:
                dst = paths.to_os(lib, paths.REMOVED + "/" + rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                os.replace(src, dst)
            paths.prune_empty_parents(lib, rel)
        elif kind == "move":
            _, srel, drel, old = op
            src, dst = paths.to_os(lib, srel), paths.to_os(lib, drel)
            if os.path.lexists(src):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                _clear_way(dst, old, src)
                os.replace(src, dst)
            paths.prune_empty_parents(lib, srel)
        elif kind == "place":
            _, name, rel, old = op
            src, dst = os.path.join(stage, name), paths.to_os(lib, rel)
            if os.path.exists(src):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                _clear_way(dst, old)
                os.replace(src, dst)
        else:  # meta
            _, name, final = op
            src = os.path.join(stage, name)
            if os.path.exists(src):
                os.replace(src, _meta(lib, final))
    if progress:
        progress("apply", len(ops), len(ops))
    faults.tick("cleanup")
    os.remove(_meta(lib, JOURNAL))
    _rm_tree(stage)


def recover(lib):
    """Finish an interrupted import (True) or discard a pre-journal leftover (False)."""
    if not os.path.isdir(_meta(lib)):
        return False
    tmp = _meta(lib, JOURNAL + ".tmp")
    if os.path.exists(tmp):
        os.remove(tmp)
    jp = _meta(lib, JOURNAL)
    if os.path.exists(jp):
        try:
            with open(jp, "rb") as f:
                j = json.loads(f.read().decode("utf-8"))
        except (OSError, ValueError):
            j = None
        _replay(lib, _validated_ops(j if j is not None else {}))
        return True
    if os.path.exists(_meta(lib, STAGING)):
        _rm_tree(_meta(lib, STAGING))
    return False


def execute(lib, plan, meta, link=False, progress=None):
    """Meta: list of (final_name, bytes) written last; state.json must be the final entry.
    link=True: pack files are hard-linked into staging instead of copied (the caller discards the
    pack afterwards); a failed link falls back to a copy."""
    stage = _meta(lib, STAGING)
    if os.path.exists(stage):
        _rm_tree(stage)
    os.makedirs(stage)
    total, done = sum(s[2] for s in plan.stage), 0
    for i, (rel, src, size, _old, _srel) in enumerate(plan.stage):
        faults.tick("stage")
        dst = os.path.join(stage, str(i))
        if not (link and _srel is None and _try_link(src, dst)):
            copy_file(src, dst)
        done += size
        if progress:
            progress("stage", done, total)
    for i, (_final, data) in enumerate(meta):
        with open(os.path.join(stage, "meta-%d" % i), "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    journal = build_journal(plan, [m[0] for m in meta])
    faults.tick("journal-tmp")
    atomic_write(_meta(lib, JOURNAL), json.dumps(journal, sort_keys=True).encode("utf-8"))
    faults.tick("journal-written")
    _replay(lib, journal["ops"], progress)
