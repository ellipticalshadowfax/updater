"""Library-browser operations: user removal (tombstones), restore, and status."""
import os

from . import commit, manifest, paths, state
from .errors import AtomicCollectionError, LibsyncError
from .util import read_bytes


def _local_manifest(lib):
    p = state.meta_path(lib, "manifest.json")
    if not os.path.exists(p):
        return None
    return manifest.parse_manifest(read_bytes(p))     # already verified when it was installed


class _Plan(object):
    """One read of the records, shared by everything a single call needs: the state, the parsed list of files, the
    contents -> managed paths index, and the list's files grouped by collection (each built once, on first use)."""

    def __init__(self, lib, st, man):
        self.lib, self.st, self.man = lib, st, man
        self._by_hash = self._col_hashes = self._col_rels = None

    @property
    def by_hash(self):
        if self._by_hash is None:
            self._by_hash = {}
            for p, e in self.st["have"].items():
                self._by_hash.setdefault(e[0], []).append(p)
        return self._by_hash

    def _group(self):
        self._col_hashes, self._col_rels = {}, {}
        for e in (self.man["files"] if self.man else ()):
            self._col_hashes.setdefault(e["col"], set()).add(e["h"])
        for p, e in self.st["have"].items():
            self._col_rels.setdefault(e[2], []).append(p)

    def collection(self, cid):
        """(hashes, managed paths) of a whole collection."""
        if not self.man or cid not in self.man["collections"]:
            raise LibsyncError("Unknown collection: %s" % cid)
        if self._col_hashes is None:
            self._group()
        rels = self._col_rels.get(cid, [])
        return self._col_hashes.get(cid, set()) | set(self.st["have"][r][0] for r in rels), rels

    def victims(self, hashes, whole=None):
        """Every managed path holding any of these contents (sorted); an atomic collection other than `whole`
        among them is refused."""
        have, by_hash = self.st["have"], self.by_hash
        out = set()
        for h in hashes:
            out.update(by_hash.get(h, ()))
        cols = self.man["collections"] if self.man else {}
        for p in out:
            if cols.get(have[p][2], {}).get("atomic") and have[p][2] != whole:
                raise AtomicCollectionError("This belongs to a collection that can only be removed as a whole.")
        return sorted(out)


def _open(lib):
    commit.recover(lib)
    return _Plan(lib, state.load_state(lib), _local_manifest(lib))


def _check_rels(plan, rels):
    for r in rels:
        paths.validate_rel(r)
        if r not in plan.st["have"]:
            raise LibsyncError("That file is not managed by the updater, so it was left alone: %s" % r)


def _collect(plan, rels=(), collections=()):
    """(hashes, victim paths) of removing these files and/or whole collections; raises what the remove would."""
    _check_rels(plan, rels)
    hashes, victims = set(), set()
    if rels:
        hs = set(plan.st["have"][r][0] for r in rels)
        hashes |= hs
        victims.update(plan.victims(hs))
    for cid in collections:
        hs, _rels = plan.collection(cid)
        hashes |= hs
        victims.update(plan.victims(hs, whole=cid))
    return hashes, sorted(victims)


def _victims(lib, st, rels, extra_hashes=(), whole=None):
    """(hashes, paths): everything a removal takes: every managed path holding any of the same contents."""
    plan = _Plan(lib, st, _local_manifest(lib))
    hashes = set(st["have"][r][0] for r in rels) | set(extra_hashes)
    return hashes, plan.victims(hashes, whole)


def _freeable(lib, p):
    full = paths.to_os(lib, p)
    return os.path.getsize(full) if os.path.isfile(full) and not paths.is_link(full) else 0


def _delete(plan, hashes, victims, progress=None):
    lib, st = plan.lib, plan.st
    freed = 0
    total = len(victims)
    for i, p in enumerate(victims):
        if progress is not None and i % 50 == 0:
            progress("remove", i, total)
        full = paths.to_os(lib, p)
        if os.path.isfile(full) and not paths.is_link(full):
            freed += os.path.getsize(full)
            os.remove(full)
        paths.prune_empty_parents(lib, p)
        del st["have"][p]
    st["removed"] = sorted(set(st["removed"]) | hashes)
    if progress is not None:
        progress("remove", total, total)
    state.save_state(lib, st)
    return freed


def _remove(lib, st, rels, extra_hashes=(), whole=None):
    hashes, victims = _victims(lib, st, rels, extra_hashes, whole)
    return _delete(_Plan(lib, st, None), hashes, victims)


def remove_batch(lib, rels=(), collections=(), progress=None):
    """Remove managed files and/or whole collections in one go: the records are read once and written once, all
    the checks (unmanaged file, unknown collection, atomic set) run before anything is deleted, and the same
    rules as remove_files / remove_collection apply. progress(phase, done, total) is called with phase "remove" and
    files done / files to delete. Returns the bytes freed."""
    plan = _open(lib)
    hashes, victims = _collect(plan, rels, collections)
    return _delete(plan, hashes, victims, progress)


def remove_files(lib, rels):
    """Delete managed files and tombstone their hashes (hash only; no path is recorded).
    Real delete: space is freed immediately. All copies of the same content go together."""
    return remove_batch(lib, rels=rels)


def remove_collections(lib, cids):
    """Remove several whole collections with one read and one write of the records."""
    return remove_batch(lib, collections=cids)


def remove_collection(lib, cid):
    return remove_batch(lib, collections=[cid])


def estimate_freed(lib, rels=(), collections=()):
    """Bytes a remove of these files and/or whole collections would really free, counting every other
    copy of the same contents (they all go). Changes nothing; same rules and errors as the remove."""
    plan = _open(lib)
    return sum(_freeable(lib, p) for p in _collect(plan, rels, collections)[1])


def _restore(lib, hashes):
    st = state.load_state(lib)
    st["removed"] = sorted(set(st["removed"]) - set(hashes))
    state.save_state(lib, st)


def restore_files(lib, rels):
    """Clear tombstones; the files come back with the next update or pack."""
    commit.recover(lib)
    man = _local_manifest(lib)
    by_path = dict((e["path"], e["h"]) for e in man["files"]) if man else {}
    for r in rels:
        if r not in by_path:
            raise LibsyncError("Unknown file: %s" % r)
    _restore(lib, [by_path[r] for r in rels])


def restore_collections(lib, cids):
    """Clear the tombstones of several whole collections: the list of files is read once, the state written once."""
    commit.recover(lib)
    man = _local_manifest(lib)
    cids = list(cids)
    for cid in cids:
        if not man or cid not in man["collections"]:
            raise LibsyncError("Unknown collection: %s" % cid)
    want = set(cids)
    _restore(lib, [e["h"] for e in man["files"] if e["col"] in want] if want else [])


def restore_collection(lib, cid):
    restore_collections(lib, [cid])


def snapshot(lib):
    """(manifest, state, live) read once: live = state.live_entries (one lstat per managed file). (None, None, None)
    when the library has no list of files yet."""
    commit.recover(lib)
    man = _local_manifest(lib)
    if not man:
        return None, None, None
    st = state.load_state(lib)
    return man, st, state.live_entries(lib, st)


def status_from(man, st, live):
    """library_status() from a snapshot()."""
    removed = set(st["removed"])
    out = {}
    for cid, c in sorted(man["collections"].items()):
        out[cid] = {"title": c["title"], "type": c["type"], "lang": c["lang"], "atomic": c["atomic"],
                    "total_bytes": 0, "have_bytes": 0, "removed_bytes": 0, "files": []}
    for e in sorted(man["files"], key=lambda e: e["path"]):
        o = out[e["col"]]
        if e["h"] in removed:
            status, key = "removed", "removed_bytes"
        elif e["path"] in live and live[e["path"]][0] == e["h"]:
            status, key = "have", "have_bytes"
        else:
            status, key = "not_downloaded", None
        o["total_bytes"] += e["size"]
        if key:
            o[key] += e["size"]
        o["files"].append({"path": e["path"], "size": e["size"], "status": status})
    return out


def library_status(lib):
    """{collection: {title,type,lang,atomic,total_bytes,have_bytes,removed_bytes,files:[{path,size,status}]}}
    with status 'have' | 'removed' | 'not_downloaded'."""
    man, st, live = snapshot(lib)
    return status_from(man, st, live) if man else {}
