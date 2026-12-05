"""Per-library state in .library/state.json.

{"format":1, "version":<manifest version>, "delegation_serial":N,
 "have": {path: [hash, size, collection]}, "removed": [hash, ...]}   # removed = user tombstones, hashes only
Optional fields that ride along untouched: "notices_seen" (notices.py), "wanted" and "wanted_known" (selection.py).
"""
import json
import os
import stat

from .errors import LibsyncError
from .paths import META, to_os, validate_rel
from .util import HEX64, atomic_write, canonical, read_bytes


def meta_path(lib, *parts):
    return os.path.join(lib, META, *parts)


def empty_state():
    return {"format": 1, "version": 0, "delegation_serial": 0, "have": {}, "removed": []}


def load_state(lib):
    path = meta_path(lib, "state.json")
    if not os.path.exists(path):
        return empty_state()
    damaged = LibsyncError("This library's records are damaged. Run 'Check my drive'.")
    try:
        st = json.loads(read_bytes(path).decode("utf-8"))
        assert st["format"] == 1 and type(st["version"]) is int and type(st["delegation_serial"]) is int
        assert isinstance(st["have"], dict) and isinstance(st["removed"], list)
        for p, ent in st["have"].items():
            validate_rel(p)
            assert len(ent) == 3 and HEX64.match(ent[0]) and type(ent[1]) is int and isinstance(ent[2], str)
        assert all(isinstance(h, str) and HEX64.match(h) for h in st["removed"])
    except LibsyncError:
        raise
    except Exception:
        raise damaged
    return st


def state_bytes(st):
    out = dict(st)
    out["removed"] = sorted(set(st["removed"]))
    for k in ("wanted", "wanted_known"):                 # the selection (selection.py), kept tidy when present
        if isinstance(st.get(k), list):
            out[k] = sorted(set(x for x in st[k] if isinstance(x, str)))
    return canonical(out)


def save_state(lib, st):
    atomic_write(meta_path(lib, "state.json"), state_bytes(st))


def exists_with_size(lib, rel, size):
    try:
        s = os.lstat(to_os(lib, rel))
    except OSError:
        return False
    return stat.S_ISREG(s.st_mode) and s.st_size == size


def live_entries(lib, st):
    """Managed files that are still on disk with the recorded size: {path: [hash, size, col]}."""
    return dict((p, e) for p, e in st["have"].items() if exists_with_size(lib, p, e[1]))


def present(lib, st):
    out = {}
    for p in sorted(live_entries(lib, st)):
        out.setdefault(st["have"][p][0], p)
    return out
