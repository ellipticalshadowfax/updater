"""Trust chain: offline root key (plus a backup root) delegates to a rotatable signing key.

Delegation = {"format":1,"key":<signing pubkey hex>,"serial":N,"expires":<unix>} signed by the root (or
the backup root). Manifests are signed by the delegated key. Clients embed only the two root public
keys and remember the highest delegation serial they have accepted (state["delegation_serial"]);
lower serials are rejected, which is how a compromised signing key is retired.
"""
import json
import os
import time

from nacl.exceptions import BadSignatureError
from nacl.signing import SigningKey, VerifyKey

from .errors import (BadSignature, ExpiredKey, InvalidPack, KeyRevoked, LibsyncError,
                     TrustFileMissing, UnsupportedFormat)
from .util import HEX64, atomic_write, canonical, read_bytes


def generate_key(path):
    if os.path.exists(path):
        raise LibsyncError("Refusing to overwrite existing key file: %s" % path)
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    sk = SigningKey.generate()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(bytes(sk))
    return sk.verify_key.encode().hex()


def load_signing_key(path):
    data = read_bytes(path, 64)
    try:
        return SigningKey(data)
    except Exception:
        raise LibsyncError("Not a valid key file: %s" % path)


def pub_hex(path):
    return load_signing_key(path).verify_key.encode().hex()


def _is_int(x):
    return type(x) is int


def issue_delegation(root_key_path, signing_pub_hex, serial, expires, out_path):
    if not (isinstance(signing_pub_hex, str) and HEX64.match(signing_pub_hex)):
        raise LibsyncError("Signing public key must be 64 hex characters")
    if not _is_int(serial) or serial < 1:
        raise LibsyncError("Delegation serial must be a whole number >= 1")
    if not _is_int(expires) or expires < 0:
        raise LibsyncError("Delegation expiry must be a unix time")
    data = canonical({"format": 1, "key": signing_pub_hex, "serial": serial, "expires": expires})
    sig = load_signing_key(root_key_path).sign(data).signature
    atomic_write(out_path, data)
    atomic_write(out_path + ".sig", sig)
    return out_path


class TrustAnchors(object):
    """The two root public keys that ship on every disk."""

    def __init__(self, root, backup_root):
        for k in (root, backup_root):
            if not (isinstance(k, str) and HEX64.match(k)):
                raise LibsyncError("Trusted keys must be 64 lowercase hex characters")
        self.root, self.backup_root = root, backup_root

    def save(self, path):
        atomic_write(path, canonical({"format": 1, "root": self.root, "backup_root": self.backup_root}))

    @classmethod
    def load(cls, path):
        try:
            raw = read_bytes(path, 4096)
        except InvalidPack:
            raise TrustFileMissing()
        try:
            obj = json.loads(raw.decode("utf-8"))
            return cls(obj["root"], obj["backup_root"])
        except (ValueError, KeyError, TypeError):
            raise LibsyncError("Trust file is damaged: %s" % path)


def _verify(pub_hex_str, data, sig):
    try:
        VerifyKey(bytes.fromhex(pub_hex_str)).verify(data, sig)
        return True
    except (BadSignatureError, ValueError, TypeError):
        return False


def verify_delegation(anchors, deleg_bytes, deleg_sig, now=None, min_serial=0, check_expiry=True):
    if not (_verify(anchors.root, deleg_bytes, deleg_sig) or _verify(anchors.backup_root, deleg_bytes, deleg_sig)):
        raise BadSignature()
    try:
        d = json.loads(deleg_bytes.decode("utf-8"))
        ok = (isinstance(d, dict) and isinstance(d.get("key"), str) and HEX64.match(d["key"])
              and _is_int(d.get("serial")) and _is_int(d.get("expires")))
    except ValueError:
        ok, d = False, None
    if not ok:
        raise InvalidPack("The update's key certificate is malformed.")
    if d.get("format") != 1:
        raise UnsupportedFormat()
    if d["serial"] < min_serial:
        raise KeyRevoked()
    if check_expiry and (time.time() if now is None else now) >= d["expires"]:
        raise ExpiredKey()
    return d


def verify_root_signature(anchors, data, sig):
    """Check a DETACHED signature over `data` against the two root public keys only.

    Returns "root" or "backup_root" (whichever signed) and raises BadSignature otherwise. A key that is merely
    delegated by a root is NOT accepted here: the delegated signing key lives on the online signing machine, so
    anything it alone can sign (a manifest) must not be able to change what clients trust about the network
    (endpoints, mirrors, client-auth key; notices that carry addresses). No expiry or
    serial rule applies at this level; the caller's file format carries its own."""
    if _verify(anchors.root, data, sig):
        return "root"
    if _verify(anchors.backup_root, data, sig):
        return "backup_root"
    raise BadSignature()


def verify_chain(anchors, man_bytes, man_sig, deleg_bytes, deleg_sig, now=None, min_serial=0,
                 check_expiry=True):
    """Root -> delegation -> manifest. Returns the delegation dict or raises."""
    d = verify_delegation(anchors, deleg_bytes, deleg_sig, now, min_serial, check_expiry)
    if not _verify(d["key"], man_bytes, man_sig):
        raise BadSignature()
    return d
