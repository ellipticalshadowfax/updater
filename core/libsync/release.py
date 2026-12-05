"""One-command publisher release: build, verify with client code, check key expiry, scan for leaks, push.

The push step is injected (the CLI hands in server/scripts/push.sh); this module never talks to a
network and never writes the publisher's host name, user name or address anywhere. The signing key
stays on the signing machine: only the four pack files, store/ and (optional block lists) blocks/ are ever handed to the push step.
"""
import json
import os
import socket
import getpass

from . import blocks, build, endpoints, manifest, notices
from .errors import LibsyncError
from .util import read_bytes, sha256_file

CHUNK = 1 << 20
MIN_IDENT = 3
DAY = 86400


class ReleaseResult(object):
    def __init__(self):
        self.version = 0
        self.serial = 0
        self.days_left = 0
        self.warnings = []
        self.pushed = False
        self.files = 0


def delegation_days_left(pack_or_deleg_dir, now=None):
    """Whole days until a delegation (a file, or a folder holding delegation.json) expires; negative if expired."""
    import time
    p = pack_or_deleg_dir
    if os.path.isdir(p):
        p = os.path.join(p, "delegation.json")
    d = json.loads(read_bytes(p, 4096).decode("utf-8"))
    now = time.time() if now is None else now
    return int((d["expires"] - now) // DAY)


def default_identifiers(user=None, host=None):
    """Names that would identify the publisher: this account name and this machine's name."""
    if user is None:
        try:
            user = getpass.getuser()
        except Exception:
            user = ""
    if host is None:
        try:
            host = socket.gethostname()
        except Exception:
            host = ""
    out = []
    for x in (user, host, host.split(".")[0] if host else ""):
        x = (x or "").strip()
        if len(x) >= MIN_IDENT and x not in out:
            out.append(x)
    return out


def _needles(identifiers):
    out = []
    for i in identifiers:
        i = i.strip()
        if len(i) < MIN_IDENT:
            raise LibsyncError("Identifier to scan for is too short (at least %d characters): %r" % (MIN_IDENT, i))
        out.append(i.lower().encode("utf-8"))
    return out


def _file_has(path, needles):
    keep = max(len(n) for n in needles) - 1
    tail = b""
    with open(path, "rb") as f:
        while True:
            chunk = f.read(CHUNK)
            if not chunk:
                return False
            buf = (tail + chunk).lower()
            if any(n in buf for n in needles):
                return True
            tail = buf[-keep:] if keep else b""


def scan_pack(pack_dir, identifiers, content=True):
    """Return relative paths in a pack that contain any identifier (case-insensitive).

    File names are always checked. File contents of the small pack files are always checked;
    contents of store/ files only when content=True (they are the book data itself)."""
    needles = _needles(identifiers)
    if not needles:
        return []
    found = []
    for dp, dns, fns in os.walk(pack_dir):
        dns.sort()
        for fn in sorted(fns):
            full = os.path.join(dp, fn)
            rel = os.path.relpath(full, pack_dir).replace(os.sep, "/")
            hit = any(n in rel.lower().encode("utf-8") for n in needles)
            if not hit and (content or not rel.startswith("store/")):
                hit = _file_has(full, needles)
            if hit:
                found.append(rel)
    return found


def scan_bytes(data, identifiers):
    """True if any identifier (case-insensitive) occurs in data. Used on small files that are checked before they
    are signed, such as the endpoints file."""
    needles = _needles(identifiers)
    low = bytes(data).lower()
    return any(n in low for n in needles)


def _check_endpoints(pack_dir, man, anchors, now, identifiers):
    """If the pack carries System/endpoints.json: it must come with its root signature (verified the way a
    client does, so a delegated-key signature alone fails here) and must hold no publisher name."""
    by_path = dict((e["path"], e) for e in man["files"])
    has, has_sig = endpoints.ENDPOINTS_PATH in by_path, endpoints.SIG_PATH in by_path
    if not (has or has_sig):
        return False
    if not (has and has_sig):
        raise LibsyncError("The pack has only one of %s and %s; a server list needs both."
                           % (endpoints.ENDPOINTS_PATH, endpoints.SIG_PATH))
    data = read_bytes(os.path.join(pack_dir, "store", by_path[endpoints.ENDPOINTS_PATH]["h"]), endpoints.MAX_BYTES + 1)
    sig = read_bytes(os.path.join(pack_dir, "store", by_path[endpoints.SIG_PATH]["h"]), 1024)
    endpoints.verify_endpoints(anchors, data, sig, now=now)
    if identifiers and scan_bytes(data, identifiers):
        raise LibsyncError("Nothing was pushed: the server list contains a name that identifies the publisher.")
    return True


def _check_notices(pack_dir, man, anchors, identifiers):
    """If the pack carries System/notices.json: it must pass the client's own checks (plain text, caps, and a root or
    backup-root signature whenever it holds an address, so a delegated-key signature alone fails here) and hold no
    publisher name. A signature file without a notice file is a mistake."""
    by_path = dict((e["path"], e) for e in man["files"])
    has, has_sig = notices.NOTICES_PATH in by_path, notices.SIG_PATH in by_path
    if not (has or has_sig):
        return False
    if not has:
        raise LibsyncError("The pack has %s but no %s." % (notices.SIG_PATH, notices.NOTICES_PATH))
    data = read_bytes(os.path.join(pack_dir, "store", by_path[notices.NOTICES_PATH]["h"]), notices.MAX_BYTES + 1)
    sig = read_bytes(os.path.join(pack_dir, "store", by_path[notices.SIG_PATH]["h"]), 1024) if has_sig else None
    try:
        notices.verify_notices(anchors, data, sig)
    except notices.NoticesRefused as e:
        raise LibsyncError("Nothing was pushed. %s Fix %s (an address needs the offline root key; see the runbook, "
                           "Sending a notice to users)." % (e, notices.NOTICES_PATH))
    if identifiers and scan_bytes(data, identifiers):
        raise LibsyncError("Nothing was pushed: the notice contains a name that identifies the publisher.")
    return True


def _check_store(pack_dir, man):
    store = os.path.join(pack_dir, "store")
    want = set(e["h"] for e in man["files"])
    have = set(os.listdir(store)) if os.path.isdir(store) else set()
    if want - have:
        raise LibsyncError("The built pack is missing %d file(s) its manifest lists." % len(want - have))
    if have - want:
        raise LibsyncError("The built pack holds %d file(s) its manifest does not list." % len(have - want))
    for h in sorted(want):
        if sha256_file(os.path.join(store, h)) != h:
            raise LibsyncError("A file in the built pack does not match its hash: store/%s" % h)


def _check_blocks(pack_dir, man):
    """Block lists, checked with the client's own rules: exactly the lists the manifest names are present,
    each has the right length and hash, and each matches the tags recomputed from its store file."""
    want = {}
    for e in man["files"]:
        if "bs" not in e and "bh" not in e:
            continue
        f = blocks.fields(e)
        if f is None:
            raise LibsyncError("A file entry has block-hash fields that make no sense: %s" % e["path"])
        want[e["h"]] = (e, f)
    d = os.path.join(pack_dir, "blocks")
    have = set(os.listdir(d)) if os.path.isdir(d) else set()
    if set(want) - have:
        raise LibsyncError("The built pack is missing %d block list(s) its manifest names." % len(set(want) - have))
    if have - set(want):
        raise LibsyncError("The built pack holds %d block list(s) its manifest does not name." % len(have - set(want)))
    for h, (e, (bs, bh)) in sorted(want.items()):
        lst = read_bytes(os.path.join(d, h), blocks.block_count(e["size"], bs) * blocks.TAG_SIZE + 1)
        if not blocks.check_list(lst, e["size"], bs, bh):
            raise LibsyncError("A block list in the built pack has the wrong length or hash: blocks/%s" % h)
        if blocks.hash_and_tags(os.path.join(pack_dir, "store", h), bs)[1] != lst:
            raise LibsyncError("A block list does not match its file: blocks/%s" % h)
    return len(want)


def release(spec, source, signing_key, delegation, anchors, out_dir, now=None, warn_days=30,
            min_serial=0, forbid=(), scan_defaults=True, push=None, supersedes=None, notes=None, prev_pack=None):
    """Build into out_dir, verify like a client would, check expiry and leaks, then call push(out_dir)."""
    if os.path.exists(out_dir) and os.listdir(out_dir):
        raise LibsyncError("The output folder is not empty: %s. Use a new, empty folder." % out_dir)
    # Fail early on the delegation: same checks a client makes (signature chain, serial, expiry).
    build.build_pack(spec, source, signing_key, delegation, out_dir, supersedes=supersedes, notes=notes,
                     prev_pack=prev_pack)
    v = manifest.load_verified(out_dir, anchors, now=now, min_serial=min_serial)
    _check_store(out_dir, v.man)
    _check_blocks(out_dir, v.man)
    ids = (list(default_identifiers()) if scan_defaults else []) + list(forbid)
    _check_endpoints(out_dir, v.man, anchors, now, ids)
    _check_notices(out_dir, v.man, anchors, ids)

    res = ReleaseResult()
    res.version, res.serial, res.files = v.man["version"], v.deleg["serial"], len(v.man["files"])
    res.days_left = delegation_days_left(delegation, now)
    if res.days_left < warn_days:
        res.warnings.append("The delegation expires in %d day(s). Renew it soon (runbook: Renewing the "
                            "delegation); clients refuse updates once it has expired." % res.days_left)

    bad = []
    if scan_defaults:
        bad += scan_pack(out_dir, default_identifiers(), content=False)
    if forbid:
        bad += [b for b in scan_pack(out_dir, list(forbid), content=True) if b not in bad]
    if bad:
        raise LibsyncError("Nothing was pushed: these files contain a name that identifies the publisher: "
                           + ", ".join(bad))
    if push is not None:
        push(out_dir)
        res.pushed = True
    return res
