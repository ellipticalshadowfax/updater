"""Updatable bridge list, carried as an ordinary file inside the signed manifest.

The publisher adds a file at BRIDGES_PATH (in any collection whose dest is "System", e.g. a
`system` collection of type books, non-atomic) containing UTF-8 JSON:

    {"format": 1,
     "snowflake": ["snowflake 192.0.2.3:80 2B28... fingerprint=2B28... url=https://... ice=stun:..."],
     "obfs4":     ["obfs4 192.0.2.5:443 FINGERPRINT cert=... iat-mode=0"],
     "webtunnel": ["webtunnel [2001:db8::1]:443 FINGERPRINT url=https://... ver=0.0.1"]}

Each entry is the bridge line exactly as Tor wants it after the word `Bridge` (it starts with the
transport name). PUBLIC bridges only. Because the file is a manifest file it is signature- and
hash-checked by the importer; load_from_library re-checks its hash against state.json before use.
Chicken-and-egg: the first update uses the list shipped on the drive (built-in), later updates the
newest imported list, which replaces the built-in list per transport when non-empty.
"""
import json
import os
import re

from libsync import paths, state
from libsync.errors import LibsyncError
from libsync.util import read_bytes, sha256_file

BRIDGES_PATH = "System/bridges.json"
TRANSPORTS = ("snowflake", "obfs4", "webtunnel")
MAX_LINES = 20
_LINE = re.compile(r"^[\x21-\x7e][\x20-\x7e]{0,899}$")


def parse_bridges(data):
    try:
        obj = json.loads(data.decode("utf-8"))
        assert isinstance(obj, dict) and obj.get("format") == 1
    except Exception:
        raise LibsyncError("The bridge list is unreadable.")
    out = {}
    for t in TRANSPORTS:
        lines = obj.get(t, [])
        if not isinstance(lines, list) or len(lines) > MAX_LINES:
            raise LibsyncError("The bridge list is malformed.")
        for ln in lines:
            if not (isinstance(ln, str) and _LINE.match(ln) and ln.split(" ", 1)[0] == t):
                raise LibsyncError("The bridge list has a bad entry.")
        out[t] = list(lines)
    return out


def load_from_library(lib):
    """Bridges from the last imported list, or {} if absent or not matching the recorded hash."""
    try:
        ent = state.load_state(lib)["have"].get(BRIDGES_PATH)
        if not ent:
            return {}
        path = paths.to_os(lib, BRIDGES_PATH)
        if sha256_file(path) != ent[0]:
            return {}
        return parse_bridges(read_bytes(path, 1 << 20))
    except (LibsyncError, OSError):
        return {}


def merge(builtin, updated):
    out = {}
    for t in TRANSPORTS:
        out[t] = list((updated or {}).get(t) or (builtin or {}).get(t) or [])
    return out
