"""Manifest format v1: parsing, strict validation, and verified loading of a pack folder."""
import json
import os
import re
from collections import namedtuple

from . import FORMAT
from .errors import InvalidManifest, UnsupportedFormat
from .keys import verify_chain
from .paths import validate_paths, validate_rel
from .util import HEX64, JSON_LIMIT, read_bytes

TYPES = ("books", "data", "audio", "video")          # default fill priority, highest first
PACK_FILES = ("manifest.json", "manifest.json.sig", "delegation.json", "delegation.json.sig")
COLLECTION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

MAX_SUPERSEDES = 20000
MAX_NOTE_CHARS = 2000

Verified = namedtuple("Verified", "man man_bytes man_sig deleg deleg_bytes deleg_sig")


def _int(x, minimum=0):
    return type(x) is int and x >= minimum


def check_collection(cid, c, err=InvalidManifest, strict=False):
    """Strict (publisher side): optional fields must be well formed too; the parser never passes it."""
    if not (isinstance(cid, str) and COLLECTION_ID.match(cid)):
        raise err("Bad collection id: %r" % (cid,))
    if not isinstance(c, dict):
        raise err("Collection %s is malformed" % cid)
    t = c.get("title")
    if not (isinstance(t, dict) and t and all(isinstance(k, str) and isinstance(v, str) for k, v in t.items())):
        raise err("Collection %s has a bad title" % cid)
    if c.get("type") not in TYPES:
        raise err("Collection %s has a bad type" % cid)
    if not (isinstance(c.get("lang"), str) and c["lang"]):
        raise err("Collection %s has a bad language" % cid)
    if not isinstance(c.get("dest"), str):
        raise err("Collection %s has a bad destination" % cid)
    if type(c.get("atomic")) is not bool:
        raise err("Collection %s has a bad 'atomic' flag" % cid)
    if not _int(c.get("version")):
        raise err("Collection %s has a bad version" % cid)
    if strict and "default" in c and type(c["default"]) is not bool:
        raise err("Collection %s: 'default' must be true or false" % cid)


def collection_default(c):
    """Optional collection field `default`: True only when the publisher wrote the boolean true. Absent or any
    other value means optional (not ticked by default). Old clients ignore the field."""
    return isinstance(c, dict) and c.get("default") is True


def valid_links(files, strict=None):
    """Optional file field `with`: the manifest path of the main file a sidecar belongs to. Returns {sidecar path:
    main path} for the links that hold: the target is listed, is in the same collection, is not itself a sidecar
    (which also rules out self links and cycles). strict=None ignores bad links; strict=<error class> raises it."""
    by = dict((e["path"], e) for e in files if isinstance(e, dict) and isinstance(e.get("path"), str))
    out = {}
    for p, e in by.items():
        if "with" not in e:
            continue
        t = e["with"]
        why = None
        if not isinstance(t, str) or t not in by:
            why = "points to a file that is not listed"
        elif t == p or "with" in by[t]:
            why = "points to itself or to another sidecar"
        elif by[t].get("col") != e.get("col"):
            why = "points to a file of another collection"
        if why is None:
            out[p] = t
        elif strict is not None:
            raise strict("The sidecar link of %s %s" % (p, why))
    return out


def valid_supersedes(man, strict=None):
    """Optional top-level `supersedes`: [{old, h, by}], each naming an old file (exact edition `h`) that the listed file
    `by` replaces. Returns the entries that hold: old is a valid path, is not listed in files (also compared
    case-insensitively, the drive may be NTFS), is unique across entries; h is 64 lowercase hex; by is listed in files.
    Unknown keys inside an entry are ignored. strict=None skips bad entries; strict=<error class> raises it with a
    sentence that names the path."""
    raw = man.get("supersedes")
    if raw is None:
        return []
    if not isinstance(raw, list):
        if strict is not None:
            raise strict("The replacement list (supersedes) is malformed")
        return []
    if len(raw) > MAX_SUPERSEDES:
        if strict is not None:
            raise strict("The replacement list has more than %d entries" % MAX_SUPERSEDES)
        return []
    files = man.get("files")
    listed = set(e["path"] for e in files if isinstance(e, dict) and isinstance(e.get("path"), str)) \
        if isinstance(files, list) else set()
    folded = set(p.casefold() for p in listed)
    seen, seen_fold, out = set(), set(), []
    for e in raw:
        old = e.get("old") if isinstance(e, dict) else None
        name = old if isinstance(old, str) else "(an entry)"
        why = None
        if not isinstance(e, dict):
            why = "is malformed"
        elif not isinstance(old, str):
            why = "has a bad old path"
        else:
            try:
                validate_rel(old)
            except Exception:
                why = "is not a valid path"
            else:
                if old in listed:
                    why = "is still listed in the update"
                elif old.casefold() in folded:
                    why = "differs only by letter case from a listed file"
                elif old in seen or old.casefold() in seen_fold:
                    why = "is replaced twice"
                elif not (isinstance(e.get("h"), str) and len(e["h"]) == 64 and HEX64.match(e["h"])):
                    why = "has a bad hash"
                elif not (isinstance(e.get("by"), str) and e["by"] in listed):
                    why = "is replaced by a file that is not listed"
        if why is None:
            seen.add(old)
            seen_fold.add(old.casefold())
            out.append({"old": old, "h": e["h"], "by": e["by"]})
        elif strict is not None:
            raise strict("The replacement entry for %s %s" % (name, why))
    return out


def valid_notes(man, strict=None):
    """Optional top-level `notes`: {language: text}. Returns the pairs that hold: a non-empty language key and a
    non-empty string of at most MAX_NOTE_CHARS characters. strict=None skips bad ones; strict=<error class> raises."""
    raw = man.get("notes")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        if strict is not None:
            raise strict("The update notes are malformed")
        return {}
    out = {}
    for lang, text in raw.items():
        if not (isinstance(lang, str) and lang):
            why = "has an empty language name"
        elif not isinstance(text, str) or not text:
            why = "is not text"
        elif len(text) > MAX_NOTE_CHARS:
            why = "is longer than %d characters" % MAX_NOTE_CHARS
        else:
            out[lang] = text
            continue
        if strict is not None:
            raise strict("The update note for %r %s" % (lang, why))
    return out


def parse_manifest(data):
    try:
        man = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise InvalidManifest("The update's file list is unreadable.")
    if not isinstance(man, dict):
        raise InvalidManifest("The update's file list is malformed.")
    fmt = man.get("format")
    if type(fmt) is int and fmt > FORMAT:
        raise UnsupportedFormat()
    if fmt != FORMAT:
        raise InvalidManifest("The update's file list has an unknown format.")
    if not _int(man.get("version"), 1):
        raise InvalidManifest("The update has a bad version number.")
    cols, files = man.get("collections"), man.get("files")
    if not isinstance(cols, dict) or not isinstance(files, list):
        raise InvalidManifest("The update's file list is malformed.")
    for cid, c in cols.items():
        check_collection(cid, c)
    seen = set()
    for e in files:
        if not isinstance(e, dict):
            raise InvalidManifest("A file entry is malformed.")
        if not (isinstance(e.get("h"), str) and HEX64.match(e["h"])):
            raise InvalidManifest("A file entry has a bad hash.")
        if not _int(e.get("size")):
            raise InvalidManifest("A file entry has a bad size.")
        if not _int(e.get("prio"), -(10 ** 9)):
            raise InvalidManifest("A file entry has a bad priority.")
        if e.get("col") not in cols:
            raise InvalidManifest("A file belongs to an unknown collection.")
        if not isinstance(e.get("path"), str):
            raise InvalidManifest("A file entry has a bad path.")
        if e["path"] in seen:
            raise InvalidManifest("The same path is listed twice: %s" % e["path"])
        seen.add(e["path"])
    validate_paths([e["path"] for e in files])
    for cid, c in cols.items():
        validate_rel(c["dest"])
    for e in files:
        if not e["path"].startswith(cols[e["col"]]["dest"] + "/"):
            raise InvalidManifest("A file is outside its collection folder: %s" % e["path"])
    # optional fields are advisory: a bad value is dropped, never an error (old-style manifests parse as before)
    for c in cols.values():
        if "default" in c and type(c["default"]) is not bool:
            del c["default"]
    ok = valid_links(files)
    for e in files:
        if "with" in e and e["path"] not in ok:
            del e["with"]
    for key, good in (("supersedes", valid_supersedes(man)), ("notes", valid_notes(man))):
        if good:
            if key in man:
                man[key] = good
        else:
            man.pop(key, None)
    return man


def load_verified(pack_dir, anchors, now=None, min_serial=0, check_expiry=True):
    """Read manifest + delegation from a pack folder, verify the whole chain, then parse (in that order)."""
    def rd(name, limit):
        return read_bytes(os.path.join(pack_dir, name), limit)
    mb, ms = rd("manifest.json", JSON_LIMIT), rd("manifest.json.sig", 1024)
    db, ds = rd("delegation.json", 4096), rd("delegation.json.sig", 1024)
    deleg = verify_chain(anchors, mb, ms, db, ds, now=now, min_serial=min_serial, check_expiry=check_expiry)
    return Verified(parse_manifest(mb), mb, ms, deleg, db, ds)
