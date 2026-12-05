"""Amend: add collections and files to an existing signed manifest and sign it again.

The publisher's escape hatch for notices and test files when the full source tree is not at hand (it replaces the
ad hoc re-sign script that made release 4). The input pack's manifest is verified first, the delegation is kept
as it is, the version goes up by one, and the result is signed with the delegated signing key.

The output folder holds the four pack files plus store/ and blocks/ for the ADDED files only. It is a delta:
files the old manifest lists are neither copied nor changed, so it is meant for a push that keeps the old store
(`push.sh`), and for `adopt --refresh` or a client update, not as a stand-alone pack for a fresh drive.
Nothing is ever removed or changed; to change an existing file, build from source.

The `add` description is a dict (JSON in the CLI):
    {"collections": {<id>: {"title": {...}, "type": ..., "lang": ..., "dest": ..., "atomic": bool, "version": int}},
     "files": [{"col": <id>, "path": "<collection dest>/<rel>", "from": "<file under --source>", "prio": 100}]}
Either key may be missing. "prio" defaults to 100. A collection that gets new files and already existed has its
version raised by one.
"""
import hashlib
import json
import os

from . import FORMAT, blocks, keys, paths
from .errors import InvalidSpec, KeyMismatch
from .manifest import check_collection, load_verified, parse_manifest, valid_notes, valid_supersedes
from .util import atomic_write, canonical, copy_file, sha256_file

COLLECTION_KEYS = ("title", "type", "lang", "dest", "atomic", "version", "default")
DEFAULT_PRIO = 100


def _plan_collections(old_cols, add):
    new = add.get("collections", {})
    if not isinstance(new, dict):
        raise InvalidSpec("'collections' must be an object")
    out = {}
    for cid, c in sorted(new.items()):
        if cid in old_cols:
            raise InvalidSpec("Collection %s already exists; amend only adds" % cid)
        if not isinstance(c, dict):
            raise InvalidSpec("Collection %s is malformed" % cid)
        full = dict(c)
        full.setdefault("atomic", False)
        full.setdefault("version", 1)
        full = dict((k, full[k]) for k in COLLECTION_KEYS if k in full)
        check_collection(cid, full, InvalidSpec, strict=True)
        paths.validate_rel(full["dest"])
        out[cid] = full
    return out


def _plan_files(cols, add, source_dir):
    items = add.get("files", [])
    if not isinstance(items, list):
        raise InvalidSpec("'files' must be a list")
    out = []
    for it in items:
        if not (isinstance(it, dict) and isinstance(it.get("col"), str) and isinstance(it.get("path"), str)
                and isinstance(it.get("from"), str) and it["from"]):
            raise InvalidSpec("Each file needs 'col', 'path' and 'from' as text")
        prio = it.get("prio", DEFAULT_PRIO)
        if type(prio) is not int:
            raise InvalidSpec("'prio' must be a whole number: %s" % it["path"])
        frm = it["from"]
        if os.path.isabs(frm) or ".." in frm.replace("\\", "/").split("/"):
            raise InvalidSpec("'from' must be a path inside the source folder: %s" % frm)
        full = os.path.join(source_dir, frm)
        if paths.is_link(full) or not os.path.isfile(full):
            raise InvalidSpec("Not a regular file under the source folder: %s" % frm)
        out.append((it["col"], it["path"], prio, full))
    return out


def amend_pack(pack_dir, add, source_dir, signing_key_path, out_dir, anchors, now=None, block_size=blocks.BLOCK_SIZE):
    """Returns the new manifest as a dict. Writes nothing unless everything checks out."""
    if not isinstance(add, dict):
        raise InvalidSpec("The additions must be a JSON object")
    if os.path.exists(out_dir) and os.listdir(out_dir):
        raise InvalidSpec("The output folder is not empty: %s. Use a new, empty folder." % out_dir)
    v = load_verified(pack_dir, anchors, now=now)
    sk = keys.load_signing_key(signing_key_path)
    if v.deleg["key"] != sk.verify_key.encode().hex():
        raise KeyMismatch("The signing key does not match the delegation certificate.")

    man = json.loads(v.man_bytes.decode("utf-8"))
    cols = dict(man["collections"])
    new_cols = _plan_collections(cols, add)
    cols.update(new_cols)
    plan = _plan_files(cols, add, source_dir)
    existing = set(e["path"] for e in man["files"])
    touched = set()
    entries, lists, sources = [], {}, {}
    for cid, path, prio, full in plan:
        if cid not in cols:
            raise InvalidSpec("File %s belongs to an unknown collection: %s" % (path, cid))
        if path in existing or any(e["path"] == path for e in entries):
            raise InvalidSpec("The path is already in the manifest (amend only adds): %s" % path)
        size = os.path.getsize(full)
        e = {"size": size, "col": cid, "path": path, "prio": prio}
        if block_size and size > block_size:
            h, lst = blocks.hash_and_tags(full, block_size)
            e["bs"], e["bh"] = block_size, hashlib.sha256(lst).hexdigest()
            lists[h] = lst
        else:
            h = sha256_file(full)
        e["h"] = h
        entries.append(e)
        sources[h] = full
        if cid not in new_cols:
            touched.add(cid)
    for cid in touched:
        cols[cid] = dict(cols[cid], version=cols[cid]["version"] + 1)

    files = sorted(man["files"] + entries, key=lambda f: f["path"])
    body = {"format": FORMAT, "version": man["version"] + 1, "collections": cols, "files": files}
    for key in ("supersedes", "notes"):               # carried over unchanged (v.man holds only the valid parts)
        if key in v.man:
            body[key] = v.man[key]
    valid_supersedes(body, strict=InvalidSpec)        # amend only adds, but refuse if a by vanished or an old came back
    valid_notes(body, strict=InvalidSpec)
    data = canonical(body)
    parse_manifest(data)                      # never publish something clients would refuse (also checks paths)
    sig = sk.sign(data).signature

    for h, src in sorted(sources.items()):
        dst = os.path.join(out_dir, "store", h)
        if not os.path.exists(dst):
            copy_file(src, dst, atomic=True)
    os.makedirs(os.path.join(out_dir, "store"), exist_ok=True)
    for h, lst in sorted(lists.items()):
        atomic_write(os.path.join(out_dir, "blocks", h), lst)
    atomic_write(os.path.join(out_dir, "delegation.json"), v.deleg_bytes)
    atomic_write(os.path.join(out_dir, "delegation.json.sig"), v.deleg_sig)
    atomic_write(os.path.join(out_dir, "manifest.json"), data)
    atomic_write(os.path.join(out_dir, "manifest.json.sig"), sig)
    return json.loads(data.decode("utf-8"))
