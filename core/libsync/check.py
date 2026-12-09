"""'Check my drive': hash every managed file against the library's records, and optionally repair.

Never run automatically (hashing ~230 GB takes hours). verify_library only reads. repair_library makes the
records honest through the same crash-safe journal as an import: a damaged file is kept next to its place
as <name>.yours (never deleted) and dropped from the records, and a missing file is just dropped, so the
next update or pack re-supplies both. Unmanaged files (and Calibre's metadata.db) are never touched.
"""
import json
import math
import os
import random
import stat
import time

from . import commit, manifest, paths, state, util
from .errors import LibsyncError

CHUNK = 1 << 20
MODES = ("quick", "sample", "full")
RECORD = "check-state.json"      # in .library/: files a hashing check verified (resume); never state.json
CHECKPOINT_SECONDS = 60          # a resumable full check saves its record at least this often ...
CHECKPOINT_FILES = 2000          # ... or after this many newly hashed files, whichever comes first (power cut: little is lost)
_clock = time.monotonic


class CheckReport(object):
    """Damaged: [{path, col, size, found, reason}] reason: 'changed' | 'wrong_size' | 'not_a_file'
    missing: [{path, col, size}]   hashed/hashed_files/hashed_bytes: content actually read this run
    skipped_verified: files a resume run trusted from its record   mode: quick | sample | full   extra: unmanaged files (informational)   yours: earlier .yours files"""

    def __init__(self):
        self.checked_files = self.checked_bytes = self.ok = 0
        self.damaged, self.missing, self.extra, self.yours = [], [], [], []
        self.mode = "full"
        self.hashed_files = self.hashed_bytes = self.skipped_verified = 0
        self.hashed = []                      # paths whose content was hashed in this run
        self._stamp = {}                      # path -> (size, mtime_ns) when it was hashed

    @property
    def proven(self):
        """True only when every checked file's bytes were hashed (now or in a recorded earlier run)."""
        return self.mode == "full"

    @property
    def clean(self):
        return not self.damaged and not self.missing

    @property
    def damaged_bytes(self):
        """Space the kept-aside copies keep using (they are not deleted)."""
        return sum(d["found"] for d in self.damaged)

    @property
    def resupply_bytes(self):
        """What the next update or pack must bring back."""
        return sum(d["size"] for d in self.damaged) + sum(m["size"] for m in self.missing)


def _hash_file(full, expected_size, done, total, progress):
    import hashlib
    h = hashlib.sha256()
    with open(full, "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress("check", min(done, total), total)
    return h.hexdigest(), done


def _walk_extra(lib, have):
    extra, yours = [], []
    for dp, dns, fns in os.walk(lib):
        rel_dir = os.path.relpath(dp, lib).replace(os.sep, "/")
        if rel_dir == ".":
            dns[:] = [d for d in dns if d != paths.META and d != paths.REMOVED]
            rel_dir = ""
        for n in fns:
            rel = (rel_dir + "/" + n) if rel_dir else n
            if rel in have:
                continue
            (yours if n.lower().endswith(paths.CONFLICT_SUFFIX) else extra).append(rel)
    return sorted(extra), sorted(yours)


def _load_record(lib):
    """Check-state.json: {"format":1,"files":{path: [size, mtime_ns, sha256]}} for files a hashing check
    verified. Anything unreadable counts as no record."""
    try:
        with open(state.meta_path(lib, RECORD), "rb") as f:
            d = json.loads(f.read().decode("utf-8"))
        files = d["files"]
        if d.get("format") == 1 and isinstance(files, dict):
            return files
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return {}


def _save_record(lib, files):
    util.atomic_write(state.meta_path(lib, RECORD),
                      json.dumps({"format": 1, "files": files}, sort_keys=True).encode("utf-8"))


def verify_library(lib, anchors, progress=None, mode="full", sample=0.05, resume=False, rng=None):
    """Check every managed file. progress("check", done, total); raising from it cancels, and nothing in the
    library has been changed (only .library/check-state.json may be written, and only with resume=True).
    Raises if the library's own manifest is not genuine.

    mode "quick": names and sizes only (lstat), no file is read. "sample": quick, plus the content of a random
    `sample` share (0..1) of the files is hashed (chosen by rng, default random.SystemRandom). "full": every
    file is hashed. Quick and sample cannot prove the bytes of the files they did not hash.
    resume (full only): a file whose size, mtime and expected hash match the record of an earlier run is not
    hashed again; every file that verifies is recorded, a damaged or missing one loses its record, and what was
    verified is kept if the run is cancelled."""
    if mode not in MODES:
        raise LibsyncError("Unknown check mode: %s" % mode)
    if not os.path.isdir(lib):
        raise LibsyncError("The library folder does not exist: %s" % lib)
    commit.recover(lib)
    if os.path.exists(state.meta_path(lib, "manifest.json")):
        manifest.load_verified(state.meta_path(lib), anchors, check_expiry=False)
    st = state.load_state(lib)
    have = st["have"]
    rep = CheckReport()
    rep.mode = mode
    names = sorted(have)
    if mode == "full":
        hashing = set(names)
    elif mode == "sample":
        if not 0 <= sample <= 1:
            raise LibsyncError("The sample share must be between 0 and 100 percent.")
        k = min(len(names), max(1, int(math.ceil(len(names) * sample)))) if names else 0
        hashing = set((rng or random.SystemRandom()).sample(names, k))
    else:
        hashing = set()
    use_record = resume and mode == "full"
    rec = _load_record(lib) if use_record else {}
    old_rec = dict(rec)
    total = sum(have[r][1] for r in hashing) if hashing else len(names)
    done = 0
    if progress:
        progress("check", 0, total)

    def tick(n):
        if progress:
            progress("check", min(n, total), total)
    mark = [_clock(), 0]                                    # last checkpoint time, files hashed since

    def checkpoint():
        mark[1] += 1
        if use_record and (mark[1] >= CHECKPOINT_FILES or _clock() - mark[0] >= CHECKPOINT_SECONDS):
            _save_record(lib, rec)                          # atomic: a power cut keeps the last complete record
            mark[0], mark[1] = _clock(), 0
    try:
        for rel in names:
            h, size, col = have[rel]
            full = paths.to_os(lib, rel)
            cost = size if hashing else 1
            counts = rel in hashing or not hashing
            try:
                s = os.lstat(full)
            except OSError:
                rep.missing.append({"path": rel, "col": col, "size": size})
                rec.pop(rel, None)
                done += cost if counts else 0
                continue
            rep.checked_files += 1
            if not stat.S_ISREG(s.st_mode) or (os.name == "nt" and s.st_file_attributes & 0x400):    # link or not a file
                rep.damaged.append({"path": rel, "col": col, "size": size, "found": 0, "reason": "not_a_file"})
                rep._stamp[rel] = (s.st_size, s.st_mtime_ns)
                rec.pop(rel, None)
                done += cost if counts else 0
                continue
            rep.checked_bytes += s.st_size
            if s.st_size != size:
                rep.damaged.append({"path": rel, "col": col, "size": size, "found": s.st_size, "reason": "wrong_size"})
                rep._stamp[rel] = (s.st_size, s.st_mtime_ns)
                rec.pop(rel, None)
                done += cost if counts else 0
                tick(done)
                continue
            if rel not in hashing:
                rep.ok += 1
                if not hashing:
                    done += 1
                continue
            r = rec.get(rel)
            if use_record and r == [s.st_size, s.st_mtime_ns, h]:
                rep.ok += 1
                rep.skipped_verified += 1
                done += size
                tick(done)
                continue
            digest, _ = _hash_file(full, size, done, total, progress)
            done += size
            rep.hashed_files += 1
            rep.hashed_bytes += s.st_size
            rep.hashed.append(rel)
            tick(done)
            if digest == h:
                rep.ok += 1
                if use_record:
                    rec[rel] = [s.st_size, s.st_mtime_ns, h]
                    checkpoint()
            else:
                rep.damaged.append({"path": rel, "col": col, "size": size, "found": s.st_size, "reason": "changed"})
                rep._stamp[rel] = (s.st_size, s.st_mtime_ns)
                rec.pop(rel, None)
        if not hashing:
            tick(total)
    finally:
        if use_record:
            rec = dict((k, v) for k, v in rec.items() if k in have)
            if rec != old_rec:
                _save_record(lib, rec)
    rep.extra, rep.yours = _walk_extra(lib, have)
    return rep


class RepairResult(object):
    def __init__(self, set_aside, dropped, skipped):
        self.set_aside, self.dropped, self.skipped = set_aside, dropped, skipped


class _Plan(object):
    retire, moves, stage = (), (), ()

    def __init__(self, aside):
        self.aside = aside


def repair_library(lib, report):
    """Apply a report from verify_library. Damaged files are set aside as .yours and dropped from the
    records; missing ones are dropped from the records. A file that changed again since it was checked is
    skipped (check again). Crash-safe: an interruption is finished by the next recover()."""
    commit.recover(lib)
    st = state.load_state(lib)
    have = dict(st["have"])
    aside, drop, skipped = [], [], []
    for d in report.damaged:
        rel = d["path"]
        if rel not in have:
            continue
        full = paths.to_os(lib, rel)
        try:
            s = os.lstat(full)
            now = (s.st_size, s.st_mtime_ns)
        except OSError:
            now = None
        if now is None or now != report._stamp.get(rel):
            skipped.append(rel)
            continue
        aside.append((rel, s.st_size))
        drop.append(rel)
    for m in report.missing:
        rel = m["path"]
        if rel in have and not os.path.lexists(paths.to_os(lib, rel)):
            drop.append(rel)
        elif rel in have:
            skipped.append(rel)
    if not drop:
        return RepairResult(0, 0, sorted(skipped))
    for rel in drop:
        del have[rel]
    new_state = dict(st)
    new_state["have"] = have
    commit.execute(lib, _Plan(aside), [("state.json", state.state_bytes(new_state))])
    return RepairResult(len(aside), len(drop), sorted(skipped))
