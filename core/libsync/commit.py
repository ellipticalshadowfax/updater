"""Crash-safe commit: stage -> journal -> idempotent replay.

1. Copy every new file into .library/staging/ (the library proper is untouched), hashing each against the manifest
   while it streams, then make the whole batch durable at once (os.sync(); per-file fsync where it does not exist).
2. Write .library/journal.json atomically. From this instant the import WILL complete: recover()
   rolls it forward. Before it, recover() just discards the staging folder.
3. Replay the journal: retire, move, place, then metadata (state.json last). Every operation is
   idempotent (it checks whether its source still exists), so replay can be interrupted and repeated.
4. Remove the journal, then the staging folder.
Existing user files in a destination are renamed to <name>.yours, never overwritten.
"""
import hashlib
import json
import os
import re
import shutil
import stat
import time

from . import faults, paths
from .errors import InvalidPack, LibsyncError
from .util import _fsync_dir, atomic_write, copy_file, sha256_file

STAGING = "staging"
JOURNAL = "journal.json"
_STAGE_NAME = re.compile(r"^(\d+|meta-\d+)$")
PROGRESS_INTERVAL = 0.25          # seconds between progress callbacks while staging (per phase)
_BATCH_SYNC = hasattr(os, "sync")  # POSIX: one os.sync() for all staged files instead of an fsync each
_clock = time.monotonic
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


class BadStagedFile(InvalidPack):
    """A file's bytes do not match the manifest's hash (found while staging, before anything live changed).
    .rel: manifest path, .h: the expected hash, .from_pack: True when the bytes came from the pack's store."""

    def __init__(self, rel, h, from_pack):
        self.rel, self.h, self.from_pack = rel, h, from_pack
        InvalidPack.__init__(self, "A file in the update is damaged. Nothing was changed." if from_pack else
                             "A file on this drive is damaged, so it cannot be copied. Run 'Check my drive'. "
                             "Nothing was changed.")


class _Throttle(object):
    """Pass progress through at most every `interval` seconds per phase; the first call of a phase and the one
    that reaches its total always go through, so a GUI is not flooded by the per-chunk reports."""

    def __init__(self, progress, interval=PROGRESS_INTERVAL):
        self.progress, self.interval, self.last = progress, interval, {}

    def __call__(self, phase, done, total):
        now = _clock()
        prev = self.last.get(phase)
        if prev is None or (done >= total and prev[1:] != (done, total)) or now - prev[0] >= self.interval:
            self.last[phase] = (now, done, total)
            self.progress(phase, done, total)


def same_file_stat(path, size, rec):
    """True if `path` is a regular file whose size, mtime_ns, inode and device still equal rec = (size, mtime_ns,
    ino, dev), as the downloader noted them when it hash-verified the file. Any doubt means False."""
    try:
        s = os.lstat(path)
    except OSError:
        return False
    return (stat.S_ISREG(s.st_mode) and s.st_size == size and
            (s.st_size, s.st_mtime_ns, s.st_ino, s.st_dev) == tuple(rec) and (s.st_ino or s.st_dev) != 0)


def _stage_one(src, dst, size, link, expected, rel, from_pack, on_chunk, trusted=None):
    """Place one pack/library file in staging. Hard link (link=True) or copy; the content hash is checked against
    `expected` (copy: while streaming, one read; link: by reading the linked file, as the old verify pass did).
    trusted: the downloader's (size, mtime_ns, ino, dev) for this file; a linked file that still matches it (checked
    on the staged link itself, which shares the inode) is not read again. A copy is always hashed.
    A mismatch deletes the staged file and raises BadStagedFile. Returns True if it was linked."""
    linked = link and from_pack and _try_link(src, dst)
    try:
        if linked:
            if expected is not None:
                if trusted is not None and same_file_stat(dst, size, trusted):
                    if on_chunk:
                        on_chunk(size)
                elif sha256_file(dst, on_chunk) != expected:
                    raise BadStagedFile(rel, expected, from_pack)
            return True
        digest = hashlib.sha256() if expected is not None else None
        copy_file(src, dst, sync=not _BATCH_SYNC, digest=digest, on_chunk=on_chunk)
        if digest is not None and digest.hexdigest() != expected:
            raise BadStagedFile(rel, expected, from_pack)
        return False
    except BadStagedFile:
        try:
            os.remove(dst)
        except OSError:
            pass
        raise


def _make_durable(stage):
    """Everything staged (and the meta files) reaches the disk before the journal is written."""
    if _BATCH_SYNC:
        os.sync()
    else:                                  # no os.sync (Windows): the files were fsynced one by one; do the folder entry
        _fsync_dir(stage)


def execute(lib, plan, meta, link=False, progress=None, trusted=None):
    """Meta: list of (final_name, bytes) written last; state.json must be the final entry.
    link=True: pack files are hard-linked into staging instead of copied (the caller discards the
    pack afterwards); a failed link falls back to a copy.
    Each staged file is hashed against plan.stage_hash (while it is copied: one read; a linked file is read once to
    check it) and a mismatch raises BadStagedFile before the journal exists, so the library is untouched.
    trusted: {pack file path: (size, mtime_ns, ino, dev)} of files the downloader verified in this run (importer.py
    builds it); such a linked file is not read again while its stat still matches, anything else is hashed as above.
    Order: stage all -> make durable (one os.sync() where available, else per-file fsync) -> journal -> replay."""
    stage = _meta(lib, STAGING)
    if os.path.exists(stage):
        _rm_tree(stage)
    os.makedirs(stage)
    hashes = getattr(plan, "stage_hash", None) or {}
    report = _Throttle(progress) if progress else None
    items = [(i,) + tuple(s) for i, s in enumerate(plan.stage)]       # (i, rel, src, size, old, srel)
    total, done = sum(it[3] for it in items), 0
    first = [it for it in items if link and it[5] is None]            # linkable: linked and verified first
    rest = [it for it in items if not (link and it[5] is None)]
    if first:
        vtotal, vdone = sum(it[3] for it in first), [0]

        def on_verify(n):
            vdone[0] += n
            if report:
                report("verify", min(vdone[0], vtotal), vtotal)
        for i, rel, src, size, _old, srel in first:
            faults.tick("stage")
            _stage_one(src, os.path.join(stage, str(i)), size, True, hashes.get(rel), rel, True, on_verify,
                       trusted.get(src) if trusted else None)
            done += size
        if report:
            report("verify", vtotal, vtotal)
            report("stage", done, total)
    base = [done]

    def on_copy(n):
        base[0] += n
        if report:
            report("stage", min(base[0], total), total)
    for i, rel, src, size, _old, srel in rest:
        faults.tick("stage")
        _stage_one(src, os.path.join(stage, str(i)), size, False, hashes.get(rel), rel, srel is None, on_copy)
    if report:
        report("stage", total, total)
    for i, (_final, data) in enumerate(meta):
        with open(os.path.join(stage, "meta-%d" % i), "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    _make_durable(stage)
    faults.tick("synced")
    journal = build_journal(plan, [m[0] for m in meta])
    faults.tick("journal-tmp")
    atomic_write(_meta(lib, JOURNAL), json.dumps(journal, sort_keys=True).encode("utf-8"))
    faults.tick("journal-written")
    _replay(lib, journal["ops"], progress)
