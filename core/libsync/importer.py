"""Verifying importer: one code path for online downloads, USB packs and friend packs."""
import hashlib
import json
import os
import shutil
import stat

from . import changes as changesmod, commit, library, manifest, notices, paths, plan as planmod, report, selection as selmod, state
from .errors import InsufficientSpace, LibsyncError
from .util import HEX64, atomic_write, read_bytes, sha256_file

DEFAULT_RESERVE = 16 << 20       # keep a little headroom for NTFS overhead
VERIFIED = ".verified.json"      # <pack>/.verified.json: what the downloader hash-verified (see write_verified)


class Store(object):
    """Pack store lookup: <pack>/store/<sha256>. Entries must be regular files of the right size;
    with verify=True the content hash is checked too (damaged files are reported and ignored)."""

    def __init__(self, pack_dir, verify, progress=None):
        self.dir, self.verify, self.memo, self.damaged = os.path.join(pack_dir, "store"), verify, {}, []
        self.progress, self.done, self.total = progress, 0, 0
        if progress and verify:
            try:
                self.total = sum(e.stat().st_size for e in os.scandir(self.dir) if e.is_file(follow_symlinks=False))
            except OSError:
                pass

    def mark_damaged(self, h):
        """A file found damaged while it was staged: ignore it from now on (the next plan treats it as missing)."""
        if self.memo.get(h) is not None:
            self.damaged.append(h[:8])
        self.memo[h] = None

    def find(self, h, size):
        if h in self.memo:
            return self.memo[h]
        path, found = os.path.join(self.dir, h), None
        try:
            s = os.lstat(path)
            if stat.S_ISREG(s.st_mode) and s.st_size == size:
                if not self.verify or sha256_file(path) == h:
                    found = path
                    if self.progress and self.verify:
                        self.done += s.st_size
                        self.progress("verify", self.done, max(self.total, self.done))
                else:
                    self.damaged.append(h[:8])
            elif stat.S_ISREG(s.st_mode):
                self.damaged.append(h[:8])
        except OSError:
            pass
        self.memo[h] = found
        return found


class ImportResult(object):
    def __init__(self, plan, adopted, version, damaged):
        self.added, self.moved, self.retired = len(plan.stage), len(plan.moves), len(plan.retire)
        self.replaced = len(plan.replaced)         # old editions retired for their successor (included in `retired`)
        self.missing, self.skipped_removed = list(plan.missing), plan.skipped_removed
        self.deferred, self.damaged = list(plan.deferred), list(damaged)
        self.adopted_manifest, self.version = adopted, version
        self.report_written = False                # True when this import wrote a section of _Removed/WHAT CHANGED.txt
        self.summary = changesmod.Summary(plan)   # moved / updated / refused / kept / deleted, with lists


class Preview(object):
    def __init__(self, plan, free, reserve, consume=False):
        self.need_bytes, self.missing_bytes = plan.need_bytes_for(consume), plan.missing_bytes
        self.free_bytes, self.reserve = free, reserve
        self.moved, self.deferred = len(plan.moves), list(plan.deferred)
        self.ready = sum(1 for s in plan.stage if s[4] is None)    # files the pack itself can install now

    @property
    def download_bytes(self):
        return self.missing_bytes

    @property
    def shortfall(self):
        return max(0, self.need_bytes + self.reserve - self.free_bytes)

    @property
    def fits(self):
        return self.shortfall == 0

    @property
    def fits_with_download(self):
        return self.need_bytes + self.missing_bytes + self.reserve <= self.free_bytes


def write_verified(pack, man_bytes, files):
    """Record, next to a downloaded pack, the files the downloader fully hash-verified in this run:
    files = {sha256: (size, mtime_ns, st_ino, st_dev)}, bound to the manifest bytes in force (man_bytes). Written
    atomically. No files: any old record is removed. Only a consume=True import reads it (see _trusted)."""
    path = os.path.join(pack, VERIFIED)
    if not files:
        try:
            os.remove(path)
        except OSError:
            pass
        return
    rec = {"format": 1, "manifest": hashlib.sha256(man_bytes).hexdigest(),
           "files": dict((h, list(t)) for h, t in files.items())}
    atomic_write(path, json.dumps(rec, sort_keys=True).encode("utf-8"))


def _load_verified(pack, man_bytes):
    """{sha256: (size, mtime_ns, ino, dev)} from the pack's record, or {} when it is missing, damaged, or was
    written for another manifest."""
    try:
        rec = json.loads(read_bytes(os.path.join(pack, VERIFIED), 8 << 20).decode("utf-8"))
        if rec["format"] != 1 or rec["manifest"] != hashlib.sha256(man_bytes).hexdigest():
            return {}
        out = {}
        for h, t in rec["files"].items():
            if HEX64.match(h) and isinstance(t, list) and len(t) == 4 and all(type(n) is int and n >= 0 for n in t):
                out[h] = tuple(t)
        return out
    except (LibsyncError, ValueError, KeyError, TypeError, AttributeError, UnicodeDecodeError):
        return {}


def _trusted(pack, man_bytes, plan):
    """{path: record} for the stage entries that come from <pack>/store/<hash> with a record for exactly the hash
    the plan expects. Never a library file or local duplicate (srel set), never a path outside the pack's store."""
    rec = _load_verified(pack, man_bytes)
    out = {}
    if rec:
        sdir = os.path.join(pack, "store")
        for rel, src, size, _old, srel in plan.stage:
            h = plan.stage_hash.get(rel)
            if srel is None and h in rec and src == os.path.join(sdir, h) and rec[h][0] == size:
                out[src] = rec[h]
    return out


def recover(lib):
    """Finish an import that was interrupted (power cut, unplugged drive). Safe to call any time."""
    return commit.recover(lib)


def _free(lib, free_bytes):
    if free_bytes is None:
        return shutil.disk_usage(lib).free
    return free_bytes(lib) if callable(free_bytes) else free_bytes


def _target(lib, st, pack, anchors, now):
    """(verified pack, adopted, the manifest in force). An older pack never rolls us back."""
    v = manifest.load_verified(pack, anchors, now=now, min_serial=st["delegation_serial"])
    adopted = v.man["version"] >= st["version"]
    if adopted:
        man = v.man
    else:
        # An older pack must never roll us back: keep our newer (already trusted) manifest and use the
        # pack only as a source of files. Re-verify it, but its key may have expired since.
        local = manifest.load_verified(state.meta_path(lib), anchors, check_expiry=False)
        man = local.man
    return v, adopted, man


def _prepare(lib, pack, anchors, now, verify, progress=None, keep_old=False, selection=None, accept_updates=None,
             delete_removed=(), store=None):
    if not os.path.isdir(lib):
        raise LibsyncError("The library folder does not exist: %s" % lib)
    commit.recover(lib)
    st = state.load_state(lib)
    v, adopted, man = _target(lib, st, pack, anchors, now)
    store = store or Store(pack, verify, progress)
    sel = selection if selection is not None else selmod.from_state(st)       # None: no selection, everything
    wanted = selmod.wanted_files(man, sel) if sel is not None else None
    plan = planmod.make_plan(lib, man, st, store.find, set(st["removed"]), keep_old=keep_old, wanted=wanted,
                             accept_updates=accept_updates, delete_removed=delete_removed)
    return st, v, adopted, plan, store


class PackPlan(object):
    """What a pack (or just its manifest) means for this library, for callers that fetch the files."""

    def __init__(self, adopted, man, plan):
        self.adopted, self.manifest, self.version = adopted, man, man["version"]
        self.missing = plan.fetch_list()            # [(hash, size)] to obtain, highest priority first
        self.missing_bytes = sum(s for _h, s in self.missing)
        self.deferred = list(plan.deferred)
        self.need_bytes = plan.need_bytes_for(True)  # extra space once the files are in (pack consumed)


def plan_pack(lib, pack, anchors, now=None, selection=None, accept_updates=None, delete_removed=()):
    """Verify a pack folder (a manifest-only folder is enough) and say which files must still be
    fetched. Changes nothing. adopted=False: our own manifest is newer and stays in force.
    selection: a selection.Selection to plan for (the chooser's preview); None uses the one recorded in the library's
    state, and with none recorded every file counts as wanted. accept_updates / delete_removed: see `import_pack`."""
    _st, v, adopted, plan, _store = _prepare(lib, pack, anchors, now, verify=False, selection=selection,
                                             accept_updates=accept_updates, delete_removed=delete_removed)
    return PackPlan(adopted, v.man if adopted else manifest.load_verified(
        state.meta_path(lib), anchors, check_expiry=False).man, plan)


def _can_link(lib, plan):
    """True if pack files can be hard-linked into the library's staging area (same volume, NTFS/ext4)."""
    for s in plan.stage:
        if s[4] is None:
            probe = os.path.join(lib, paths.META, "linkprobe")
            try:
                os.makedirs(os.path.dirname(probe), exist_ok=True)
                if os.path.lexists(probe):
                    os.remove(probe)
                os.link(s[1], probe)
                os.remove(probe)
                return True
            except OSError:
                return False
    return True


def preview_pack(lib, pack, anchors, now=None, free_bytes=None, reserve=DEFAULT_RESERVE, consume=False,
                 selection=None, accept_updates=None, delete_removed=()):
    """What an import would add and whether it fits. Changes nothing. A pack without a store/
    folder (or just a manifest from the server) previews the download size as missing_bytes."""
    _st, _v, _a, plan, _store = _prepare(lib, pack, anchors, now, verify=False, selection=selection,
                                         accept_updates=accept_updates, delete_removed=delete_removed)
    planmod.preflight(lib, plan)
    return Preview(plan, _free(lib, free_bytes), reserve, consume and _can_link(lib, plan))


def import_pack(lib, pack, anchors, now=None, free_bytes=None, reserve=DEFAULT_RESERVE, consume=False,
                progress=None, keep_old=False, selection=None, accept_updates=None, delete_removed=(), lang="en"):
    """Consume=True: the pack is a throwaway (an online download): its files are hard-linked into the
    library instead of copied, so no second copy is needed. The caller deletes the pack afterwards.
    Never use it on a USB or friend pack that the user keeps.

    keep_old: accepted for old callers; no longer needed, because a file the manifest drops is now kept unless it is
    listed in delete_removed.

    accept_updates: None replaces the old edition of every wanted file whose content changed (the old behaviour);
    a set of manifest paths replaces exactly those (also files that are not ticked) and keeps the old edition of every
    other changed file, recorded and managed. In an atomic collection a refused update keeps the whole collection.
    delete_removed: paths on the drive that the manifest no longer lists and that move to _Removed/ (recoverable
    by hand); default none: every such file stays, recorded as kept. Moves (same content, new path) are always applied.
    lang: "en" or "es", the language of the report this import leaves in _Removed/WHAT CHANGED.txt (see report.py;
    best effort, written only when something was replaced, moved or kept, and never fails the import).
    The ImportResult carries `.summary` (changes.Summary) with the lists.

    selection: a selection.Selection to import for and record in state.json together with the import (the chooser's
    apply); None uses the one already recorded, and with none recorded every file counts as wanted.

    progress(phase, done, total) is called as work proceeds: "verify" and "stage" count bytes, "apply"
    counts operations. Raising from it cancels: before the journal is written the library is untouched;
    afterwards recover() (run by every entry point) finishes the import.

    consume=True and a <pack>/.verified.json written by the online downloader for this very manifest: a file whose
    size, mtime_ns and inode still equal what the downloader noted after hashing it is not read a second time
    (see commit.execute); every other file is verified as below. A USB/friend pack is never consume=True.

    Reads each pack file once: planning and the free-space check use sizes only (a pack that cannot fit fails before
    anything is read), and the content hash is checked while the file is copied into staging (commit.execute). A pack
    file whose bytes are damaged is dropped from the plan (reported in `damaged`, counted as missing) and the plan is
    made again, still before anything in the library has changed."""
    store = Store(pack, False)
    while True:
        st, v, adopted, plan, store = _prepare(lib, pack, anchors, now, verify=False, keep_old=keep_old,
                                              selection=selection, accept_updates=accept_updates,
                                              delete_removed=delete_removed, store=store)
        planmod.preflight(lib, plan)
        free = _free(lib, free_bytes)
        link = consume and _can_link(lib, plan)
        need = plan.need_bytes_for(link)
        if need + reserve > free:                       # sizes only: fail before reading or copying anything
            raise InsufficientSpace(need, free, reserve)
        new_state = _new_state(st, v, adopted, plan, selection)
        meta = []
        if adopted:
            meta += [("manifest.json", v.man_bytes), ("manifest.json.sig", v.man_sig),
                     ("delegation.json", v.deleg_bytes), ("delegation.json.sig", v.deleg_sig)]
        meta.append(("state.json", state.state_bytes(new_state)))
        trusted = _trusted(pack, v.man_bytes, plan) if link else None
        listed = report.listed_paths(lib)              # before the commit replaces the manifest in force
        try:
            commit.execute(lib, plan, meta, link=link, progress=progress, trusted=trusted)
        except commit.BadStagedFile as e:
            if not e.from_pack or store.memo.get(e.h, 0) is None:
                raise                                   # a damaged file already on the drive: Check my drive
            store.mark_damaged(e.h)                     # nothing live was touched; plan again without it
            continue
        break
    result = ImportResult(plan, adopted, new_state["version"], store.damaged)
    result.report_written = bool(report.write_report(lib, report.News(result.summary, listed),
                                                     v.man if adopted else {}, lang, now))  # best effort
    return result


def _new_state(st, v, adopted, plan, selection):
    new_state = {
        "format": 1,
        "version": max(st["version"], v.man["version"]) if adopted else st["version"],
        "delegation_serial": max(st["delegation_serial"], v.deleg["serial"]) if adopted else st["delegation_serial"],
        "have": plan.new_have,
        "removed": list(st["removed"]),
    }
    if notices.SEEN_KEY in st:   # ids of shown notices ride along, untouched
        new_state[notices.SEEN_KEY] = st[notices.SEEN_KEY]
    selmod.carry(st, new_state)                         # the selection rides along; an explicit one replaces it
    if selection is not None:
        selmod.put_in_state(new_state, selection)
    return new_state


def changes(lib, pack, anchors, now=None, selection=None, find_store=True):
    """The four change groups an update to this pack (a manifest-only folder is enough) would bring: a
    changes.Changes with .new, .updated, .moved, .removed (see changes.py for the fields). Changes nothing; verifies
    the pack like plan_pack. With an older pack the manifest in force is our own, so nothing is listed as removed.
    Show the lists, then call import_pack(accept_updates=..., delete_removed=...) with the user's choices."""
    if not os.path.isdir(lib):
        raise LibsyncError("The library folder does not exist: %s" % lib)
    commit.recover(lib)
    st = state.load_state(lib)
    _v, adopted, man = _target(lib, st, pack, anchors, now)
    sel = selection if selection is not None else selmod.from_state(st)
    prev = None
    if os.path.exists(state.meta_path(lib, "manifest.json")):
        prev = [e["path"] for e in library._local_manifest(lib)["files"]] if adopted else None
    find = Store(pack, False).find if find_store else None
    return changesmod.classify(lib, man, st, find=find, selection=sel, prev_paths=prev)
