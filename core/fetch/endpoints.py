"""What a client does with the root-signed endpoints file (the format and its checks are in libsync/endpoints.py).

    load_from_library(lib, anchors, ...)  the imported System/endpoints.json, hash-checked against state.json like
                                          bridges.json, then its detached root signature, then serial and expiry
    resolve(lib, anchors, ...)            the ordered list a fetcher tries, with notes for the launcher to show
    write_client_auth(auth_dir, ...)      a delivered client key goes to ClientAuth/, from a verified file only
    clearnet_allowed(version, override)   the Python 3.8 build rule, in one place

Memory (.library/endpoints-state.json, never holds a client key): the highest serial accepted and the sha-256 of
that file (an old list cannot be replayed; a different file under the same serial is refused), the endpoints it
listed, and up to MAX_FALLBACKS endpoints retired by newer lists, oldest dropped first. A refused or missing file
leaves the remembered list in force, so a bad list never leaves a client with nothing.

Order of use: onion endpoints first, then clearnet-via-tor, then clearnet-direct (stable inside a kind: the current
list, then retained fallbacks newest first, then the address in online.json). The fetcher asks the user before it
ever uses a clearnet kind. online.json never overrides a verified list: if its address is not in the list it is
kept as the last fallback and a conflict note is reported.
"""
import hashlib
import json
import os
import socket
import sys

from libsync import endpoints as ep
from libsync import paths, state
from libsync.endpoints import Endpoint, EndpointsRefused
from libsync.errors import LibsyncError
from libsync.util import atomic_write, canonical, read_bytes

MAX_FALLBACKS = 5
ENDPOINT_TIMEOUT = 30            # seconds for one connection attempt to an endpoint after the first
STATE_NAME = "endpoints-state.json"


def clearnet_allowed(version=None, override=None):
    """May clearnet endpoint kinds be used? Default: yes on Python 3.9 and later, no on 3.8 (the bundled TLS stack
    of the Windows 7/8 build is old and Windows 7's root certificates are stale; both unverified). `override`
    (online.json "clearnet": true/false) decides when it is not None. `version` is injectable for tests."""
    if override is not None:
        return bool(override)
    v = tuple(sys.version_info[:3]) if version is None else tuple(version)
    return v >= (3, 9)


def direct_connect(host, port, timeout=ENDPOINT_TIMEOUT):
    """A plain connection, no Tor. The system resolver looks the name up (the ISP can see that)."""
    return socket.create_connection((host, port), timeout)


# -- memory ---------------------------------------------------------------------------------------------------
class Memory(object):
    def __init__(self, serial=0, sha=None, current=(), fallbacks=()):
        self.serial, self.sha, self.current, self.fallbacks = serial, sha, list(current), list(fallbacks)


def _state_path(lib):
    return state.meta_path(lib, STATE_NAME)


def _dump(e):
    return e.to_dict()


def load_memory(lib):
    """The remembered state, or an empty one when absent or damaged (it is bookkeeping, not trust: every endpoint
    in it is re-validated by the same rules as a file)."""
    try:
        d = json.loads(read_bytes(_state_path(lib), 64 << 10).decode("utf-8"))
        assert d["format"] == 1 and type(d["serial"]) is int and d["serial"] >= 0
        assert d["sha"] is None or (isinstance(d["sha"], str) and len(d["sha"]) == 64)
        cur = [ep.endpoint_from_dict(x) for x in d["current"]][:ep.MAX_ENDPOINTS]
        fb = [ep.endpoint_from_dict(x) for x in d["fallbacks"]][:MAX_FALLBACKS]
        return Memory(d["serial"], d["sha"], cur, fb)
    except (LibsyncError, OSError, ValueError, KeyError, TypeError, AssertionError, AttributeError):
        return Memory()


def save_memory(lib, mem):
    atomic_write(_state_path(lib), canonical({
        "format": 1, "serial": mem.serial, "sha": mem.sha,
        "current": [_dump(e) for e in mem.current], "fallbacks": [_dump(e) for e in mem.fallbacks]}))


# -- the file in the library -----------------------------------------------------------------------------------
def _read_installed(lib, rel, limit):
    """Bytes of an imported file whose hash still matches state.json, None if it was never imported, or
    EndpointsRefused if it changed since."""
    ent = state.load_state(lib)["have"].get(rel)
    if not ent:
        return None
    path = paths.to_os(lib, rel)
    try:
        if os.path.getsize(path) > limit:
            raise EndpointsRefused("The server list was not accepted: the file is far larger than a server list "
                                   "should be. The drive keeps using the servers it already knows.")
        data = read_bytes(path, limit)
    except EndpointsRefused:
        raise
    except (LibsyncError, OSError):
        raise EndpointsRefused("The server list on this drive is missing or changed since it was installed. "
                               "The drive keeps using the servers it already knows.")
    if hashlib.sha256(data).hexdigest() != ent[0]:
        raise EndpointsRefused("The server list on this drive changed since it was installed. "
                               "The drive keeps using the servers it already knows.")
    return data


def load_from_library(lib, anchors, now=None, mem=None):
    """(EndpointList, sha256 hex of the file) for the imported file, None when there is none. Raises
    EndpointsRefused with a plain sentence for anything wrong (bad signature, expired, replayed, malformed...).
    Does not write anything."""
    mem = mem or load_memory(lib)
    try:
        data = _read_installed(lib, ep.ENDPOINTS_PATH, ep.MAX_BYTES)
        if data is None:
            return None
        sig = _read_installed(lib, ep.SIG_PATH, 1024)
    except LibsyncError as e:
        if isinstance(e, EndpointsRefused):
            raise
        raise EndpointsRefused("The server list on this drive could not be read. "
                               "The drive keeps using the servers it already knows.")
    if sig is None:
        raise EndpointsRefused("The server list on this drive has no signature file. "
                               "The drive keeps using the servers it already knows.")
    got = ep.verify_endpoints(anchors, data, sig, now=now, min_serial=mem.serial)
    sha = hashlib.sha256(data).hexdigest()
    if got.serial == mem.serial and mem.sha and mem.sha != sha:
        raise EndpointsRefused("A second, different server list has the same number as the one already accepted. "
                               "The drive keeps using the servers it already knows.")
    return got, sha


# -- client keys -----------------------------------------------------------------------------------------------
def write_client_auth(auth_dir, endpoint_list):
    """Write the client key of each onion entry that carries one to auth_dir/ep-<first 16 of the address>.auth_private
    (a fixed pattern; the address was validated as 56 base32 characters so no path component can occur), mode 600.
    Only call this with a list that verify_endpoints accepted. Returns the number of files written; an unchanged
    file is left alone. Never logs or returns a key."""
    n = 0
    for e in endpoint_list.endpoints:
        if not (e.kind == ep.ONION and e.auth):
            continue
        name = ep.auth_filename(e.host)
        path = os.path.join(auth_dir, name)
        line = (e.auth + "\n").encode("ascii")
        try:
            if read_bytes(path, 1024) == line:
                continue
        except LibsyncError:
            pass
        os.makedirs(auth_dir, exist_ok=True)
        atomic_write(path, line)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        n += 1
    return n


# -- the ordered list ------------------------------------------------------------------------------------------
class Resolved(object):
    def __init__(self, endpoints, notes, serial, keys_written=0):
        self.endpoints, self.notes, self.serial, self.keys_written = endpoints, notes, serial, keys_written

    @property
    def primary(self):
        return self.endpoints[0] if self.endpoints else None


def _merge_fallbacks(old_current, old_fallbacks, new_current):
    """Oldest first; the endpoints the new list no longer names join the fallbacks; the cap drops the oldest."""
    gone = [e for e in old_fallbacks + old_current if e not in new_current]
    out = []
    for e in gone:
        if e in out:
            out.remove(e)
        out.append(e)
    return out[-MAX_FALLBACKS:]


def _by_kind(items):
    order = dict((k, i) for i, k in enumerate(ep.KINDS))
    return sorted(items, key=lambda e: order[e.kind])


def resolve(lib, anchors, online_onion=None, auth_dir=None, now=None):
    """The endpoints to try, in order, plus plain-language notes: [(code, text)] with code one of "refused",
    "conflict". Accepts a new verified list (writing memory and any delivered client key) before anything is tried."""
    notes = []
    mem = load_memory(lib)
    got = None
    try:
        got = load_from_library(lib, anchors, now=now, mem=mem)
    except EndpointsRefused as e:
        notes.append(("refused", str(e)))
    except LibsyncError:
        pass                                           # damaged records: Check my drive deals with those
    keys_written = 0
    if got is not None:
        lst, sha = got
        if lst.serial > mem.serial:
            mem = Memory(lst.serial, sha, [Endpoint(e.kind, e.host, e.port) for e in lst.endpoints],
                         _merge_fallbacks(mem.current, mem.fallbacks, lst.endpoints))
            save_memory(lib, mem)
        if auth_dir:
            keys_written = write_client_auth(auth_dir, lst)
    current, fallbacks = list(mem.current), list(reversed(mem.fallbacks))      # newest retired first
    items = current + [e for e in fallbacks if e not in current]
    if online_onion:
        here = Endpoint(ep.ONION, online_onion)
        if current and here not in current:
            notes.append(("conflict", "The address in this drive's own settings is not in the signed server list. "
                          "The signed list is used first; the drive's own address stays as a last resort."))
        if here not in items:
            items.append(here)
    return Resolved(_by_kind(items), notes, mem.serial, keys_written)
