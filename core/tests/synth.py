"""A big synthetic library for scale tests and benchmarks: no signing, no pack; just the three things the library
and launcher read (.library/manifest.json, .library/state.json and the files). Tests only."""
import hashlib
import json
import os

from libsync import paths
from libsync.util import canonical

TYPES = ("video", "audio", "data", "books")


def build(lib, n_files=10000, n_cols=100, size=5, per_folder=50, atomic_every=0, dup_every=0):
    """Write a library of n_files tiny files in n_cols collections (types cycle video, audio, data, books).
    atomic_every=k: every k-th collection is atomic. dup_every=k: every k-th file has the same contents as the file
    before it (another path, same hash). Returns {"cols": [cid...], "paths": {cid: [path...]}}."""
    cols, files, have, out = {}, [], {}, {}
    for c in range(n_cols):
        cid = "col-%03d" % c
        cols[cid] = {"title": {"en": "Collection %d" % c, "es": "Coleccion %d" % c}, "type": TYPES[c % 4],
                     "lang": "en", "dest": "Col%03d" % c, "atomic": bool(atomic_every and c % atomic_every == 0),
                     "version": 1}
        out[cid] = []
    last = None
    for i in range(n_files):
        cid = "col-%03d" % (i % n_cols)
        k = i // n_cols
        rel = "Col%03d/dir%03d/f%05d.bin" % (i % n_cols, k // per_folder, i)
        if dup_every and i % dup_every == 0 and last is not None:
            data = last
        else:
            data = ("synthetic %d" % i).encode("ascii") * size
        last = data
        h = hashlib.sha256(data).hexdigest()
        files.append({"path": rel, "h": h, "size": len(data), "prio": 0, "col": cid})
        have[rel] = [h, len(data), cid]
        full = paths.to_os(lib, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)
        out[cid].append(rel)
    meta = os.path.join(lib, paths.META)
    os.makedirs(meta, exist_ok=True)
    with open(os.path.join(meta, "manifest.json"), "wb") as f:
        f.write(canonical({"format": 1, "version": 1, "collections": cols, "files": files}))
    with open(os.path.join(meta, "state.json"), "wb") as f:
        f.write(canonical({"format": 1, "version": 1, "delegation_serial": 0, "have": have, "removed": []}))
    return {"cols": sorted(cols), "paths": out}
