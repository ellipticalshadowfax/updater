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


def _victims(lib, st, rels, extra_hashes=(), whole=None):
    """(hashes, paths): everything a removal takes: every managed path holding any of the same contents."""
    have = st["have"]
    hashes = set(have[r][0] for r in rels) | set(extra_hashes)
    victims = sorted(p for p, e in have.items() if e[0] in hashes)
    man = _local_manifest(lib)
    for p in victims:
        if man and man["collections"].get(have[p][2], {}).get("atomic") and have[p][2] != whole:
            raise AtomicCollectionError("This belongs to a collection that can only be removed as a whole.")
    return hashes, victims


def _freeable(lib, p):
    full = paths.to_os(lib, p)
    return os.path.getsize(full) if os.path.isfile(full) and not paths.is_link(full) else 0


def _remove(lib, st, rels, extra_hashes=(), whole=None):
    have = st["have"]
    hashes, victims = _victims(lib, st, rels, extra_hashes, whole)
    freed = 0
    for p in victims:
        full = paths.to_os(lib, p)
        if os.path.isfile(full) and not paths.is_link(full):
            freed += os.path.getsize(full)
            os.remove(full)
        paths.prune_empty_parents(lib, p)
        del have[p]
    st["removed"] = sorted(set(st["removed"]) | hashes)
    state.save_state(lib, st)
    return freed


def remove_files(lib, rels):
    """Delete managed files and tombstone their hashes (hash only; no path is recorded).
    Real delete: space is freed immediately. All copies of the same content go together."""
    commit.recover(lib)
    st = state.load_state(lib)
    for r in rels:
        paths.validate_rel(r)
        if r not in st["have"]:
            raise LibsyncError("That file is not managed by the updater, so it was left alone: %s" % r)
    return _remove(lib, st, rels)


def estimate_freed(lib, rels=(), collections=()):
    """Bytes a remove of these files and/or whole collections would really free, counting every other
    copy of the same contents (they all go). Changes nothing; same rules and errors as the remove."""
    commit.recover(lib)
    st = state.load_state(lib)
    man = _local_manifest(lib)
    for r in rels:
        paths.validate_rel(r)
        if r not in st["have"]:
            raise LibsyncError("That file is not managed by the updater, so it was left alone: %s" % r)
    victims = set()
    if rels:
        victims |= set(_victims(lib, st, rels)[1])
    for cid in collections:
        if not man or cid not in man["collections"]:
            raise LibsyncError("Unknown collection: %s" % cid)
        hashes = set(e["h"] for e in man["files"] if e["col"] == cid)
        crels = [p for p, e in st["have"].items() if e[2] == cid]
        victims |= set(_victims(lib, st, crels, hashes, whole=cid)[1])
    return sum(_freeable(lib, p) for p in victims)


def remove_collection(lib, cid):
    commit.recover(lib)
    st = state.load_state(lib)
    man = _local_manifest(lib)
    if not man or cid not in man["collections"]:
        raise LibsyncError("Unknown collection: %s" % cid)
    hashes = set(e["h"] for e in man["files"] if e["col"] == cid)
    rels = [p for p, e in st["have"].items() if e[2] == cid]
    return _remove(lib, st, rels, hashes, whole=cid)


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


def restore_collection(lib, cid):
    commit.recover(lib)
    man = _local_manifest(lib)
    if not man or cid not in man["collections"]:
        raise LibsyncError("Unknown collection: %s" % cid)
    _restore(lib, [e["h"] for e in man["files"] if e["col"] == cid])


def library_status(lib):
    """{collection: {title,type,lang,atomic,total_bytes,have_bytes,removed_bytes,files:[{path,size,status}]}}
    with status 'have' | 'removed' | 'not_downloaded'."""
    commit.recover(lib)
    man = _local_manifest(lib)
    if not man:
        return {}
    st = state.load_state(lib)
    removed, live = set(st["removed"]), state.live_entries(lib, st)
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
