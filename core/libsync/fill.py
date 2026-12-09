"""Donor side: turn an (untrusted) request into a pack from this drive's verified library."""
import json
import os
import shutil

from . import commit, fastcopy, manifest, state
from .errors import InsufficientSpace, InvalidRequest
from .manifest import TYPES
from .util import HEX16, atomic_write, canonical

MAX_REQUEST = 5 << 20
DEFAULT_RESERVE = 16 << 20
_HAS_SYNC = fastcopy.HAS_SYNC


def parse_request(path):
    try:
        if os.path.getsize(path) > MAX_REQUEST:
            raise InvalidRequest("That request file is too large to be genuine.")
        with open(path, "rb") as f:
            req = json.loads(f.read().decode("utf-8"))
    except InvalidRequest:
        raise
    except (OSError, ValueError, UnicodeDecodeError):
        raise InvalidRequest("That request file could not be read.")
    if not isinstance(req, dict) or type(req.get("format")) is not int or req["format"] != 1:
        raise InvalidRequest("That request is not in a format this program understands.")
    have = req.get("have")
    have = set(x for x in have if isinstance(x, str) and HEX16.match(x)) if isinstance(have, list) else set()
    w = req.get("want") if isinstance(req.get("want"), dict) else {}
    want = dict((k, [s for s in w.get(k, []) if isinstance(s, str)] if isinstance(w.get(k), list) else [])
                for k in ("types", "langs", "collections"))
    mb = req.get("max_bytes")
    budget = mb if type(mb) is int and mb > 0 else 0
    return have, want, budget


def select_collections(man, want):
    cols = man["collections"]
    ids = []
    for c in want["collections"]:
        if c in cols and c not in ids:
            ids.append(c)
    if want["types"] or want["langs"] or not want["collections"]:
        for t in TYPES:
            if want["types"] and t not in want["types"]:
                continue
            for cid in sorted(cols):
                c = cols[cid]
                if c["type"] == t and cid not in ids and (not want["langs"] or c["lang"] in want["langs"]):
                    ids.append(cid)
    return ids


def _select(lib, request_path, anchors, now):
    have, want, budget = parse_request(request_path)
    commit.recover(lib)
    v = manifest.load_verified(state.meta_path(lib), anchors, now=now)
    mine = state.present(lib, state.load_state(lib))
    man, chosen, report = v.man, {}, {}
    by_col = {}
    for e in man["files"]:
        by_col.setdefault(e["col"], []).append(e)
    for cid in select_collections(man, want):
        ents = sorted(by_col.get(cid, []), key=lambda e: (e["prio"], e["path"]))
        need = [e for e in ents if e["h"][:16] not in have]
        if not need:
            report[cid] = {"status": "complete", "sent": 0, "needed": 0, "reasons": []}
            continue
        avail = [e for e in need if e["h"] in mine]
        reasons = ["donor_lacks"] if len(avail) < len(need) else []
        if man["collections"][cid]["atomic"]:
            cost = sum(dict((e["h"], e["size"]) for e in avail if e["h"] not in chosen).values())
            if reasons or cost > budget:
                avail = []
                if not reasons:
                    reasons.append("no_space")
        sent = 0
        for e in avail:
            cost = 0 if e["h"] in chosen else e["size"]
            if cost > budget:
                if "no_space" not in reasons:
                    reasons.append("no_space")
                continue                       # smaller files further down may still fit
            budget -= cost
            chosen[e["h"]] = mine[e["h"]]
            sent += 1
        status = "complete" if sent == len(need) else ("unfilled" if sent == 0 else "partial")
        report[cid] = {"status": status, "sent": sent, "needed": len(need),
                       "reasons": [] if status == "complete" else reasons}
    return v, chosen, report, mine


class FillPreview(object):
    def __init__(self, files, send_bytes, report, free, reserve):
        self.files, self.send_bytes, self.report = files, send_bytes, report
        self.free_bytes, self.reserve = free, reserve

    @property
    def shortfall(self):
        return max(0, self.send_bytes + self.reserve - self.free_bytes)

    @property
    def fits(self):
        return self.shortfall == 0


def _free_at(path, free_bytes):
    if free_bytes is not None:
        return free_bytes(path) if callable(free_bytes) else free_bytes
    p = os.path.abspath(path)
    while not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return shutil.disk_usage(p).free


def _sizes(lib, chosen):
    """{hash: size on disk}: each chosen file is stat-ed once."""
    return dict((h, os.path.getsize(os.path.join(lib, *rel.split("/")))) for h, rel in chosen.items())


def _size_of(lib, chosen):
    return sum(_sizes(lib, chosen).values())


def preview_fill(lib, request_path, anchors, now=None, out_dir=None, free_bytes=None, reserve=DEFAULT_RESERVE):
    """How big the fill pack would be, what it would contain, and whether it fits where it will be
    written (out_dir, or the library's drive). Writes nothing."""
    _v, chosen, report, _mine = _select(lib, request_path, anchors, now)
    return FillPreview(len(chosen), _size_of(lib, chosen), report, _free_at(out_dir or lib, free_bytes), reserve)


def fill_pack(lib, request_path, out_dir, anchors, now=None, free_bytes=None, reserve=DEFAULT_RESERVE,
              progress=None):
    """Progress("copy", done_bytes, total_bytes) per file; raising from it cancels, and the half-built pack
    has no manifest, so it can never be imported. Raises InsufficientSpace before writing anything."""
    v, chosen, report, _mine = _select(lib, request_path, anchors, now)
    sizes = _sizes(lib, chosen)
    total = sum(sizes.values())
    free = _free_at(out_dir, free_bytes)
    if total + reserve > free:
        raise InsufficientSpace(total, free, reserve)
    done = 0
    store_dir = os.path.join(out_dir, "store")
    os.makedirs(store_dir, exist_ok=True)
    for h, rel in sorted(chosen.items()):
        src = os.path.join(lib, *rel.split("/"))
        dst = os.path.join(store_dir, h)
        fastcopy.copy_hashing(src, dst + ".tmp", sync_each=not _HAS_SYNC, hash_it=False)
        os.replace(dst + ".tmp", dst)
        done += sizes[h]
        if progress:
            progress("copy", done, total)
    fastcopy.sync_all(_HAS_SYNC)                   # the stored data is on disk before the manifest is written
    for name, data in (("delegation.json", v.deleg_bytes), ("delegation.json.sig", v.deleg_sig),
                       ("manifest.json", v.man_bytes), ("manifest.json.sig", v.man_sig),
                       ("fill_report.json", canonical(report))):
        atomic_write(os.path.join(out_dir, name), data)
    return report
