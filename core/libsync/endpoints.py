"""The endpoints file: where clients reach the update server, as data, signed by the offline root.

Carried as an ordinary file of the System collection, with its DETACHED root signature beside it:

    System/endpoints.json        UTF-8 JSON, at most MAX_BYTES (canonical form written by the publisher tool)
    System/endpoints.json.sig    64-byte Ed25519 signature over the exact bytes of endpoints.json

    {"format": 1, "serial": 7, "expires": 1800000000,
     "endpoints": [
        {"kind": "onion", "host": "<56 chars a-z2-7>.onion", "port": 80,
         "auth": "<same 56 chars>:descriptor:x25519:<52 chars A-Z2-7>"},        # auth optional: a new client key
        {"kind": "clearnet-via-tor", "host": "mirror.example.org", "port": 443},
        {"kind": "clearnet-direct",  "host": "mirror.example.org", "port": 443}]}

The signature must be the root's or the backup root's (keys.verify_root_signature). The delegated signing key
cannot sign this file: it lives on the online signing machine, and a stolen one must not be able to redirect
every client. The manifest signature and hash only prove the file arrived intact in a release; they prove nothing
about who wrote it.

Kinds: `onion` (Tor hidden service, plain HTTP inside Tor), `clearnet-via-tor` (HTTPS to an ordinary host, through
Tor), `clearnet-direct` (HTTPS, no Tor). HTTPS is required for both clearnet kinds; plain HTTP is refused.
Serial and expiry work like a delegation's: clients remember the highest serial, so an old list cannot be replayed.

This module is pure (no network, no state); fetch/endpoints.py holds what a client does with it. Nothing here ever
puts a client-auth key into a message, a repr or a log line.
"""
import json
import re

from . import keys
from .errors import BadSignature, LibsyncError
from .util import atomic_write, canonical

ENDPOINTS_PATH = "System/endpoints.json"
SIG_PATH = ENDPOINTS_PATH + ".sig"
FORMAT = 1
MAX_BYTES = 16 << 10
MAX_ENDPOINTS = 12
ONION, VIA_TOR, DIRECT = "onion", "clearnet-via-tor", "clearnet-direct"
KINDS = (ONION, VIA_TOR, DIRECT)               # also the order of use
CLEARNET = (VIA_TOR, DIRECT)
ONION_PORTS = (80,)
CLEARNET_PORTS = (443, 8443)
DEFAULT_PORT = {ONION: 80, VIA_TOR: 443, DIRECT: 443}

_ONION = re.compile(r"[a-z2-7]{56}\.onion")
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST = re.compile(r"%s(?:\.%s)+" % (_LABEL, _LABEL))
_AUTH = re.compile(r"([a-z2-7]{56}):descriptor:x25519:([A-Z2-7]{51}[AQ])")   # 32 bytes = 51 chars + 1 bit
_KEYS = ("kind", "host", "port", "auth")


class EndpointsRefused(LibsyncError):
    """The endpoints file was not accepted. str(e) is a plain sentence; it never contains a key."""


def _refuse(msg):
    raise EndpointsRefused("The server list was not accepted: %s. The drive keeps using the servers it already knows." % msg)


class Endpoint(object):
    """One place to ask. `auth` (an onion's client-auth line) is secret: it is kept out of repr, str and dicts
    unless asked for with include_auth=True."""
    __slots__ = ("kind", "host", "port", "auth")

    def __init__(self, kind, host, port=None, auth=None):
        self.kind, self.host, self.auth = kind, host, auth
        self.port = DEFAULT_PORT[kind] if port is None else port

    @property
    def key(self):
        return (self.kind, self.host, self.port)

    @property
    def is_clearnet(self):
        return self.kind in CLEARNET

    def __eq__(self, other):
        return isinstance(other, Endpoint) and self.key == other.key

    def __ne__(self, other):
        return not self == other

    def __hash__(self):
        return hash(self.key)

    def __repr__(self):
        return "<Endpoint %s %s:%d%s>" % (self.kind, self.host, self.port, " +key" if self.auth else "")

    def to_dict(self, include_auth=False):
        d = {"kind": self.kind, "host": self.host, "port": self.port}
        if include_auth and self.auth:
            d["auth"] = self.auth
        return d


class EndpointList(object):
    def __init__(self, serial, expires, endpoints, signer=None):
        self.serial, self.expires, self.endpoints, self.signer = serial, expires, list(endpoints), signer


def valid_onion(host):
    return isinstance(host, str) and bool(_ONION.fullmatch(host))


def valid_hostname(host):
    """A plain lower-case DNS name: letters, digits, hyphens and dots; no userinfo, port, path, space, control
    character, IP number or .onion."""
    return (isinstance(host, str) and len(host) <= 253 and bool(_HOST.fullmatch(host))
            and not host.endswith(".onion") and not host.rsplit(".", 1)[1].isdigit())


def auth_filename(onion):
    """The only name a delivered client key is ever written under: fixed pattern, no path components."""
    return "ep-%s.auth_private" % onion[:16]


def _entry(e):
    if not isinstance(e, dict):
        _refuse("an entry is not written correctly")
    for k in e:
        if k not in _KEYS:
            _refuse("an entry has a setting this program does not know (%s)" % str(k)[:20].replace("\n", " "))
    kind = e.get("kind")
    if kind not in KINDS:
        _refuse("an entry has a kind this program does not know")
    host, port, auth = e.get("host"), e.get("port"), e.get("auth")
    if kind == ONION:
        if not valid_onion(host):
            _refuse("an onion address is not exactly 56 letters and digits followed by .onion")
        if port is not None and (type(port) is not int or port not in ONION_PORTS):
            _refuse("an onion entry uses a port that is not allowed")
    else:
        if isinstance(host, str) and host.lower().startswith(("http:", "https:")):
            _refuse("a mirror is written as a web address; plain HTTP is never used, list only the host name")
        if not valid_hostname(host):
            _refuse("a mirror name is not a plain host name")
        if port is not None and type(port) is not int:
            _refuse("a mirror port is not a number")
        if port == 80 or port == 8080:
            _refuse("a mirror uses plain HTTP, which is never used for mirrors")
        if port is not None and port not in CLEARNET_PORTS:
            _refuse("a mirror uses a port that is not allowed")
    if auth is not None:
        m = _AUTH.fullmatch(auth) if (isinstance(auth, str) and kind == ONION) else None
        if not m or m.group(1) + ".onion" != host:
            _refuse("a client key for an onion address is not in the expected form")
    return Endpoint(kind, host, port, auth)


endpoint_from_dict = _entry          # public: one entry, validated by the same rules as a whole file


def parse_endpoints(data, now=None, min_serial=0, check_expiry=True):
    """Bytes -> EndpointList, or EndpointsRefused. Does NOT check any signature (see verify_endpoints)."""
    import time
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_BYTES:
        _refuse("the file is far larger than a server list should be")
    try:
        obj = json.loads(bytes(data).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        _refuse("the file cannot be read")
    if not isinstance(obj, dict):
        _refuse("the file is not written correctly")
    for k in obj:
        if k not in ("format", "serial", "expires", "endpoints"):
            _refuse("the file has a setting this program does not know")
    if obj.get("format") != FORMAT or type(obj.get("format")) is not int:
        _refuse("it is written for a different version of the program")
    serial, expires, ents = obj.get("serial"), obj.get("expires"), obj.get("endpoints")
    if type(serial) is not int or serial < 1 or type(expires) is not int or expires < 0:
        _refuse("its number or end date is missing")
    if not isinstance(ents, list) or not 1 <= len(ents) <= MAX_ENDPOINTS:
        _refuse("it lists no servers or too many")
    out = [_entry(e) for e in ents]
    if len(set(e.key for e in out)) != len(out):
        _refuse("the same server is listed twice")
    if check_expiry and (time.time() if now is None else now) >= expires:
        _refuse("it has expired. Check the date on this computer, or get a newer list")
    if serial < min_serial:
        _refuse("it is older than a list this drive has already accepted")
    return EndpointList(serial, expires, out)


def verify_endpoints(anchors, data, sig, now=None, min_serial=0):
    """The whole check: size, then the root (or backup root) signature, then the content, expiry and serial rules.
    Returns an EndpointList with .signer "root" or "backup_root". Raises EndpointsRefused."""
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_BYTES:
        _refuse("the file is far larger than a server list should be")
    try:
        signer = keys.verify_root_signature(anchors, bytes(data), bytes(sig or b""))
    except BadSignature:
        _refuse("it is not signed by the publisher's main key")
    got = parse_endpoints(data, now=now, min_serial=min_serial)
    got.signer = signer
    return got


def build_endpoints(draft, serial, expires):
    """Canonical file bytes from a draft {"endpoints": [...]} (validated by the same rules clients apply)."""
    if not isinstance(draft, dict) or not isinstance(draft.get("endpoints"), list):
        raise EndpointsRefused("The draft needs an \"endpoints\" list.")
    data = canonical({"format": FORMAT, "serial": serial, "expires": expires, "endpoints": [
        dict((k, v) for k, v in e.items()) if isinstance(e, dict) else e for e in draft["endpoints"]]})
    parse_endpoints(data, now=0, check_expiry=False)             # never publish what clients would refuse
    return data


def issue_endpoints(root_key_path, draft, serial, expires, out_dir, anchors, identifiers=(), scan=None):
    """Publisher: build, root-sign and write out_dir/endpoints.json and endpoints.json.sig, then verify them the way
    a client does. The key must be one of the two trusted root keys (a signing key is refused here too).
    identifiers + scan(data, identifiers) -> bool: the leak scan, injected by the caller (release.scan_bytes)."""
    import os
    data = build_endpoints(draft, serial, expires)
    if scan is not None and identifiers and scan(data, identifiers):
        raise LibsyncError("Nothing was written: the server list contains a name that identifies the publisher.")
    sig = keys.load_signing_key(root_key_path).sign(data).signature
    try:
        keys.verify_root_signature(anchors, data, sig)
    except BadSignature:
        raise LibsyncError("That key is not one of the trusted root keys, so no client would accept the list. "
                           "Use the root key or the backup root key.")
    atomic_write(os.path.join(out_dir, "endpoints.json"), data)
    atomic_write(os.path.join(out_dir, "endpoints.json.sig"), sig)
    return verify_endpoints(anchors, data, sig, now=expires - 1)
