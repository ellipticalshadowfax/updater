"""Request files: what a drive wants and already has. No identifiers, paths or timestamps."""
from . import commit, state
from .errors import LibsyncError
from .util import atomic_write, canonical


def make_request(lib, types=(), langs=(), collections=(), max_bytes=0):
    if type(max_bytes) is not int or max_bytes < 0:
        raise LibsyncError("max_bytes must be a whole number of bytes")
    commit.recover(lib)
    st = state.load_state(lib)
    have = set(h[:16] for h in state.present(lib, st)) | set(h[:16] for h in st["removed"])
    return {"format": 1, "manifest_version": st["version"],
            "want": {"types": list(types), "langs": list(langs), "collections": list(collections)},
            "max_bytes": max_bytes, "have": sorted(have)}


def write_request(lib, out_path, **kw):
    atomic_write(out_path, canonical(make_request(lib, **kw)))
