"""Publisher side: turn a spec + source tree into a signed pack (== the server_root layout)."""
import fnmatch
import hashlib
import itertools
import json
import os

from . import FORMAT, blocks, fastcopy, keys, paths, supersedes as supersedes_mod
from .errors import InvalidSpec, KeyMismatch
from .manifest import check_collection, parse_manifest, valid_links, valid_notes, valid_supersedes
from .util import atomic_write, canonical, read_bytes, sha256_file

PRIORITY_FILE = "_priority.json"
DEFAULT_PRIO = 100
COLLECTION_KEYS = ("title", "type", "lang", "dest", "atomic", "version", "default")   # what reaches the manifest
SIDECAR_RULES = ("calibre-folder", "same-stem")
_HAS_SYNC = fastcopy.HAS_SYNC        # one os.sync() before the manifest instead of an fsync per small stored file


def _spec_collections(spec):
    if not isinstance(spec, dict):
        raise InvalidSpec("Spec must be a JSON object")
    if type(spec.get("version")) is not int or spec["version"] < 1:
        raise InvalidSpec("Spec 'version' must be a whole number >= 1")
    cols = spec.get("collections")
    if not isinstance(cols, dict) or not cols:
        raise InvalidSpec("Spec needs at least one collection")
    out = {}
    for cid, c in sorted(cols.items()):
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


def _priorities(root):
    p = os.path.join(root, PRIORITY_FILE)
    if not os.path.exists(p):
        return {}
    try:
        prio = json.loads(read_bytes(p).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise InvalidSpec("Bad %s" % PRIORITY_FILE)
    if not (isinstance(prio, dict) and all(isinstance(k, str) and type(v) is int for k, v in prio.items())):
        raise InvalidSpec("%s must map relative paths to whole numbers" % PRIORITY_FILE)
    return prio


def _excluder(spec):
    """Build-only spec keys (never reach the manifest): "exclude" = file name patterns (fnmatch, case-insensitive,
    matched on the base name), "exclude_dirs" = folder names skipped wherever they occur, "exclude_paths" = exact manifest
    paths (collection dest + "/" + relative path) left out, for files that cannot be published as they are named."""
    pats = spec.get("exclude", [])
    dirs = spec.get("exclude_dirs", [])
    for lst in (pats, dirs):
        if not (isinstance(lst, list) and all(isinstance(x, str) and x for x in lst)):
            raise InvalidSpec("'exclude' and 'exclude_dirs' must be lists of non-empty strings")
    paths_ = spec.get("exclude_paths", [])
    if not (isinstance(paths_, list) and all(isinstance(x, str) and x for x in paths_)):
        raise InvalidSpec("'exclude_paths' must be a list of non-empty strings")
    pats = [x.lower() for x in pats]
    dirs = set(x.lower() for x in dirs)
    return ((lambda fn: any(fnmatch.fnmatchcase(fn.lower(), x) for x in pats)), (lambda dn: dn.lower() in dirs),
            set(paths_))


def _include_patterns(cid, c):
    """Build-only collection key "include": file name patterns (fnmatch, case-insensitive, base name). Lets several
    collections share one source folder and one dest (an EPUB / PDF / index split): each takes only the files it names."""
    inc = c.get("include")
    if inc is None:
        return None
    if not (isinstance(inc, list) and inc and all(isinstance(x, str) and x for x in inc)):
        raise InvalidSpec("Collection %s: 'include' must be a non-empty list of patterns" % cid)
    inc = [x.lower() for x in inc]
    return lambda fn: any(fnmatch.fnmatchcase(fn.lower(), x) for x in inc)


def _sidecar_config(cfg, where):
    """Build-only key "sidecars": {"exts": [".jpg", ...], "rules": ["calibre-folder", "same-stem"]}, in the spec and
    optionally per collection (a collection's own key wins; null switches it off). Returns (exts, rules) or None."""
    if cfg is None:
        return None
    if not (isinstance(cfg, dict) and set(cfg) <= {"exts", "rules"}):
        raise InvalidSpec("%s: 'sidecars' must be an object with 'exts' and 'rules'" % where)
    exts, rules = cfg.get("exts"), cfg.get("rules")
    if not (isinstance(exts, list) and exts and all(isinstance(x, str) and x.startswith(".") and len(x) > 1 for x in exts)):
        raise InvalidSpec("%s: sidecar 'exts' must be a non-empty list like [\".jpg\"]" % where)
    if not (isinstance(rules, list) and rules and all(r in SIDECAR_RULES for r in rules)):
        raise InvalidSpec("%s: sidecar 'rules' must be a non-empty list from %s" % (where, ", ".join(SIDECAR_RULES)))
    return frozenset(x.lower() for x in exts), list(rules)


def _split_name(rel):
    d, _, fn = rel.rpartition("/")
    stem, dot, ext = fn.rpartition(".")
    if not dot or not stem:
        return d, fn, ""
    return d, stem, "." + ext.lower()


def link_sidecars(entries, exts, rules):
    """Set entry["with"] on sidecars. entries: one collection's file entries (dicts with "path", the manifest path). A sidecar is a file whose extension is in exts; a main file is any other
    file. Rules run in the order given and only on still unlinked sidecars:
      calibre-folder: a folder holding metadata.opf: its sidecars (metadata.opf, cover.jpg, ...) link to the folder's first
                      main file (by name), so cover and .opf follow the book; pdf+epub in one folder both stay mains.
      same-stem:      a sidecar next to a main file with the same name up to the last extension (book.pdf, book.jpg).
    Anything else stays unlinked. Returns (linked, unlinked) counts of sidecar-extension files."""
    by_dir, sidecars = {}, []
    for e in entries:
        d, stem, ext = _split_name(e["path"])
        if ext in exts:
            sidecars.append((e, d, stem))
        else:
            by_dir.setdefault(d, []).append((e["path"], stem))
    for lst in by_dir.values():
        lst.sort()
    first_by_stem = {}                      # folder -> {stem: the first main file (by path) with that stem}
    for d, lst in by_dir.items():
        idx = first_by_stem[d] = {}
        for p, s in lst:
            idx.setdefault(s, p)
    has_opf = set(d for e, d, _stem in sidecars if e["path"].rpartition("/")[2].lower() == "metadata.opf")
    linked = 0
    for e, d, stem in sidecars:
        target = None
        for rule in rules:
            mains = by_dir.get(d, [])
            if rule == "calibre-folder" and d in has_opf and mains:
                target = mains[0][0]
            elif rule == "same-stem":
                target = first_by_stem.get(d, {}).get(stem)
            if target:
                break
        if target:
            e["with"] = target
            linked += 1
    return linked, len(sidecars) - linked


def _collection_root(source_dir, cid, c):
    """A collection's source folder: <source>/<id>, or <source>/<src> when the spec names one (so a drive can be
    described in place, with no copy into a per-collection tree)."""
    src = c.get("src")
    if src is None:
        return os.path.join(source_dir, cid)
    if not (isinstance(src, str) and src and not os.path.isabs(src) and ".." not in src.replace("\\", "/").split("/")):
        raise InvalidSpec("Collection %s has a bad 'src'" % cid)
    return os.path.join(source_dir, src)


def build_pack(spec, source_dir, signing_key_path, delegation_path, out_dir, block_size=blocks.BLOCK_SIZE,
               store=True, progress=None, workers=1, known_hashes=None, stats=None,
               supersedes=None, notes=None, prev_pack=None):
    """Block_size: files larger than this get optional block hashes (manifest fields bs, bh; lists in
    blocks/<h>); None publishes the old format without them.

    store=False builds a MANIFEST-ONLY pack: everything is hashed and signed, but no file is copied into
    store/ (an empty folder is made). Used to describe a drive that already holds its files (see `adopt`);
    the result cannot install anything by itself. progress(path, size) is called per file as its hashing starts;
    workers > 1 hashes that many files at once (useful for network shares).
    known_hashes {manifest path: sha256} supplies whole-file hashes computed elsewhere (for example on the machine that
    holds the master copy, where reading is fast). Those entries get no block fields (bs, bh), which are optional;
    clients then check the whole file as before. The caller vouches that the hash is of the file being published.

    supersedes [(old path, new path)] with prev_pack (the previous pack's folder) writes the manifest field of that name:
    each old file's hash comes from the previous manifest. notes {language: text} writes the field `notes`. Bad input is
    an InvalidSpec that names the path.

    stats (a dict, optional) is filled with "sidecars_linked" and "sidecars_unlinked" (files with a sidecar extension).
    Spec keys that stay out of the manifest: "src", "include" and "sidecars" (see link_sidecars; no such key links nothing)."""
    cols = _spec_collections(spec)
    default_side = _sidecar_config(spec.get("sidecars"), "Spec")
    skip_file, skip_dir, skip_paths = _excluder(spec)
    srcs = dict((cid, _collection_root(source_dir, cid, spec["collections"][cid])) for cid in cols)
    sk = keys.load_signing_key(signing_key_path)
    deleg_bytes = read_bytes(delegation_path, 4096)
    deleg_sig = read_bytes(delegation_path + ".sig", 1024)
    try:
        deleg_key = json.loads(deleg_bytes.decode("utf-8"))["key"]
    except (ValueError, KeyError, TypeError):
        raise InvalidSpec("Delegation file is malformed")
    if deleg_key != sk.verify_key.encode().hex():
        raise KeyMismatch("The signing key does not match the delegation certificate.")

    files, sources, lists, pending, totals = [], {}, {}, [], [0, 0]
    for cid, c in cols.items():
        root = srcs[cid]
        if not os.path.isdir(root):
            raise InvalidSpec("No source folder for collection %s" % cid)
        prio = _priorities(root)
        inc = _include_patterns(cid, spec["collections"][cid])
        first = len(pending)
        def _walk_error(e):
            raise InvalidSpec("Cannot read a folder in the source tree (%s): the listing would be incomplete" % e)
        for dp, dns, fns in os.walk(root, onerror=_walk_error):
            dns[:] = sorted(d for d in dns if not skip_dir(d))
            for dn in dns:
                if paths.is_link(os.path.join(dp, dn)):
                    raise InvalidSpec("Links are not allowed in the source tree: %s" % dn)
            for fn in sorted(fns):
                if skip_file(fn) or (inc is not None and not inc(fn)):
                    continue
                full = os.path.join(dp, fn)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                if rel == PRIORITY_FILE or (c["dest"] + "/" + rel) in skip_paths:
                    continue
                if paths.is_link(full) or not os.path.isfile(full):
                    raise InvalidSpec("Only regular files are allowed in the source tree: %s" % rel)
                entry = {"size": os.path.getsize(full), "col": cid, "path": c["dest"] + "/" + rel,
                         "prio": prio.get(rel, DEFAULT_PRIO)}
                pending.append((entry, full))
        side = _sidecar_config(spec["collections"][cid]["sidecars"], "Collection %s" % cid) \
            if "sidecars" in spec["collections"][cid] else default_side
        if side:
            n = link_sidecars([e for e, _f in pending[first:]], side[0], side[1])
            totals[0] += n[0]
            totals[1] += n[1]
    paths.validate_paths([e["path"] for e, _full in pending])     # before the slow part: fail fast

    store_dir = os.path.join(out_dir, "store")
    tmp_ids = itertools.count()
    if store and pending:
        os.makedirs(store_dir, exist_ok=True)

    def stored(entry, full, known, bs):
        """Read the file once: hash it (and take its block list) while writing it to a temp name in store/, then
        rename to store/<hash>. A hash that is already stored keeps the stored file."""
        tmp = os.path.join(store_dir, ".%d-%d.tmp" % (os.getpid(), next(tmp_ids)))
        try:
            h, lst = fastcopy.copy_hashing(full, tmp, sync_each=not _HAS_SYNC, hash_it=known is None, bs=bs)
            h = known if known is not None else h
            dst = os.path.join(store_dir, h)
            if os.path.exists(dst):
                os.unlink(tmp)
            else:
                os.replace(tmp, dst)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return h, lst

    def hash_one(item):
        entry, full = item
        if progress:
            progress(entry["path"], entry["size"])
        known = known_hashes[entry["path"]] if known_hashes and entry["path"] in known_hashes else None
        bs = block_size if known is None and block_size and entry["size"] > block_size else None
        if store:
            return stored(entry, full, known, bs)
        if known is not None:
            return known, None
        if bs:
            return blocks.hash_and_tags(full, bs)
        return sha256_file(full), None

    if workers > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(hash_one, pending))
    else:
        results = [hash_one(it) for it in pending]
    for (entry, full), (h, lst) in zip(pending, results):
        if lst is not None:
            entry["bs"], entry["bh"] = block_size, hashlib.sha256(lst).hexdigest()
            lists[h] = lst
        entry["h"] = h
        files.append(entry)
        sources[h] = full
    files.sort(key=lambda f: f["path"])

    body = {"format": FORMAT, "version": spec["version"], "collections": cols, "files": files}
    if supersedes:
        if not prev_pack:
            raise InvalidSpec("Replacements (supersedes) need the previous pack folder (prev_pack) to read the old hashes from")
        body["supersedes"] = supersedes_mod.build_entries(supersedes, supersedes_mod.read_prev_manifest(prev_pack), files)
        valid_supersedes(body, strict=InvalidSpec)
    if notes:
        body["notes"] = dict(notes)
        valid_notes(body, strict=InvalidSpec)
    manifest = canonical(body)
    valid_links(files, strict=InvalidSpec)         # a sidecar link must hold; refused here, ignored by readers
    if stats is not None:
        stats["sidecars_linked"], stats["sidecars_unlinked"] = totals
    parse_manifest(manifest)                      # never publish something importers would refuse
    sig = sk.sign(manifest).signature

    if store:
        fastcopy.sync_all(_HAS_SYNC)               # the stored data is on disk before the manifest is written
    os.makedirs(store_dir, exist_ok=True)
    for h, lst in sorted(lists.items()):
        atomic_write(os.path.join(out_dir, "blocks", h), lst)
    atomic_write(os.path.join(out_dir, "delegation.json"), deleg_bytes)
    atomic_write(os.path.join(out_dir, "delegation.json.sig"), deleg_sig)
    atomic_write(os.path.join(out_dir, "manifest.json"), manifest)
    atomic_write(os.path.join(out_dir, "manifest.json.sig"), sig)
    return json.loads(manifest.decode("utf-8"))
