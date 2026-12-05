"""A launcher release: the root-signed list of the launcher folder's files.

Carried as an ordinary file of the System collection, with its DETACHED root signature beside it:

    System/launcher-release.json        UTF-8 JSON, at most MAX_BYTES (canonical form written by the publisher tool)
    System/launcher-release.json.sig    64-byte Ed25519 signature over the exact bytes of the json file

    {"format": 1, "version": "5.0", "serial": 3, "expires": 1800000000,
     "files": [{"path": "Launcher.exe", "sha256": "<64 hex>", "size": 123}, ...]}      # paths relative to the launcher
                                                                                       # folder, "/" separators

The signature must be the root's or the backup root's (keys.verify_root_signature). The delegated signing key cannot
sign a release: it lives on the online signing machine, and a stolen one must not be able to put its own program on
every drive. The manifest signature and hash only prove a file arrived intact; they prove nothing about who wrote it.

`version` is the name people see (letters, digits, dot, dash). `serial` is the replay counter: clients remember the
highest serial they have accepted, so an old release cannot be offered again. `expires` is a unix time. A client
compares `files` with its own folder and fetches only what differs (by size, then SHA-256), so a code-only release
costs a few MB although the list names every file, Tor, Python and Tk included. Updating the Tor binaries is out of
scope; they are listed so the folder is described whole, and they change rarely.

What a release may never name (refused at issue and at verify): the drive's own settings and keys (trust.json,
online.json, ClientAuth, Library, *.auth_private, *.key), the update machinery's work files (Launcher.staged,
Launcher.previous, Launcher.update.json, Launcher.release.json*, Restore-Launcher-*), absolute paths, "..", back-slashes,
drive letters, control characters, Windows device names, names that differ only in case, and a path that is both a file
and a folder. Size caps: MAX_BYTES for the list, MAX_FILES entries, MAX_FILE per file, MAX_TOTAL together.

This module is pure (no network, no state); fetch/launcher_update.py holds what a client does with it and
launcher/selfupdate.py the swap. Nothing here ever puts a key into a message, a repr or a log line.
"""
import os
import re

from . import keys
from .errors import BadSignature, LibsyncError
from .util import HEX64, atomic_write, canonical

RELEASE_PATH = "System/launcher-release.json"
SIG_PATH = RELEASE_PATH + ".sig"
FORMAT = 1
MAX_BYTES = 1 << 20
MAX_FILES = 5000
MAX_FILE = 300 << 20
MAX_TOTAL = 1 << 30
MAX_PATH = 200
MAX_DEPTH = 12

_VERSION = re.compile(r"[0-9A-Za-z][0-9A-Za-z._-]{0,31}")
_KEYS = ("format", "version", "serial", "expires", "files")
_FILE_KEYS = ("path", "sha256", "size")
_BAD_SUFFIX = (".auth_private", ".key", ".tmp", ".part")
_RESERVED_TOP = ("trust.json", "online.json", "clientauth", "library", "launcher.staged", "launcher.previous",
                 "launcher.update.json", "launcher.update.json.tmp", "launcher.release.json",
                 "launcher.release.json.sig")
_RESERVED_PREFIX = ("restore-launcher-", "launcher.staged", "launcher.previous")
_DEVICES = frozenset(["con", "prn", "aux", "nul"] + ["com%d" % i for i in range(1, 10)]
                     + ["lpt%d" % i for i in range(1, 10)])


class LauncherReleaseRefused(LibsyncError):
    """The release was not accepted. str(e) is a plain sentence and says that nothing was changed."""


def _refuse(msg):
    raise LauncherReleaseRefused("The program update was not accepted: %s. Nothing was changed." % msg)


class FileEntry(object):
    __slots__ = ("path", "sha256", "size")

    def __init__(self, path, sha256, size):
        self.path, self.sha256, self.size = path, sha256, size

    def __repr__(self):
        return "<FileEntry %s %d>" % (self.path, self.size)

    def __eq__(self, other):
        return isinstance(other, FileEntry) and (self.path, self.sha256, self.size) == (
            other.path, other.sha256, other.size)

    def __ne__(self, other):
        return not self == other

    def __hash__(self):
        return hash((self.path, self.sha256, self.size))

    def to_dict(self):
        return {"path": self.path, "sha256": self.sha256, "size": self.size}


class Release(object):
    def __init__(self, version, serial, expires, files, signer=None):
        self.version, self.serial, self.expires, self.files, self.signer = version, serial, expires, list(files), signer

    @property
    def total_bytes(self):
        return sum(f.size for f in self.files)

    def by_path(self):
        return dict((f.path, f) for f in self.files)


def bad_path(rel):
    """None if `rel` is an acceptable release path, else a short reason (used for messages and by the publisher)."""
    if not isinstance(rel, str) or not rel or len(rel) > MAX_PATH:
        return "a file name is missing or too long"
    if "\\" in rel or rel.startswith("/") or ":" in rel:
        return "a file name is not a plain relative name"
    if any(ord(c) < 32 or ord(c) == 127 for c in rel):
        return "a file name has a control character"
    parts = rel.split("/")
    if len(parts) > MAX_DEPTH:
        return "a file is in too deep a folder"
    for p in parts:
        if p in ("", ".", "..") or p != p.strip() or p.endswith("."):
            return "a file name is not a plain relative name"
        if p.split(".")[0].lower() in _DEVICES:
            return "a file name is a reserved Windows name"
    top = parts[0].lower()
    if top in _RESERVED_TOP or top.startswith(_RESERVED_PREFIX):
        return "it names a file that belongs to this drive, not to the program (%s)" % parts[0][:40]
    if rel.lower().endswith(_BAD_SUFFIX):
        return "it names a key or temporary file"
    return None


def _file(e):
    if not isinstance(e, dict) or set(e) != set(_FILE_KEYS):
        _refuse("an entry is not written correctly")
    path, h, size = e["path"], e["sha256"], e["size"]
    why = bad_path(path)
    if why:
        _refuse(why)
    if not (isinstance(h, str) and HEX64.match(h)):
        _refuse("a file's checksum is not written correctly")
    if type(size) is not int or not 0 <= size <= MAX_FILE:
        _refuse("a file's size is missing or too large")
    return FileEntry(path, h, size)


def parse_release(data, now=None, min_serial=0, check_expiry=True):
    """Bytes -> Release, or LauncherReleaseRefused. Does NOT check any signature (see verify_release)."""
    import json
    import time
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_BYTES:
        _refuse("the list of files is far larger than it should be")
    try:
        obj = json.loads(bytes(data).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        _refuse("the list of files cannot be read")
    if not isinstance(obj, dict) or any(k not in _KEYS for k in obj):
        _refuse("the list of files is not written correctly")
    if type(obj.get("format")) is not int or obj["format"] != FORMAT:
        _refuse("it is written for a different version of the program")
    version, serial, expires, files = obj.get("version"), obj.get("serial"), obj.get("expires"), obj.get("files")
    if not (isinstance(version, str) and _VERSION.fullmatch(version)):
        _refuse("its version name is missing or odd")
    if type(serial) is not int or serial < 1 or type(expires) is not int or expires < 0:
        _refuse("its number or end date is missing")
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_FILES:
        _refuse("it lists no files or too many")
    out = [_file(e) for e in files]
    seen, dirs = set(), set()
    for f in out:
        low = f.path.lower()
        if low in seen:
            _refuse("the same file is listed twice")
        seen.add(low)
        parts = low.split("/")
        for i in range(1, len(parts)):
            dirs.add("/".join(parts[:i]))
    if dirs & seen:
        _refuse("a name is both a file and a folder")
    if sum(f.size for f in out) > MAX_TOTAL:
        _refuse("the files are far larger than a program update should be")
    if check_expiry and (time.time() if now is None else now) >= expires:
        _refuse("it has expired. Check the date on this computer, or get a newer update")
    if serial < min_serial:
        _refuse("it is older than an update this drive has already accepted")
    return Release(version, serial, expires, out)


def verify_release(anchors, data, sig, now=None, min_serial=0):
    """The whole check: size, then the root (or backup root) signature, then content, expiry and serial rules.
    Returns a Release with .signer "root" or "backup_root". Raises LauncherReleaseRefused."""
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_BYTES:
        _refuse("the list of files is far larger than it should be")
    try:
        signer = keys.verify_root_signature(anchors, bytes(data), bytes(sig or b""))
    except BadSignature:
        _refuse("it is not signed by the publisher's main key")
    got = parse_release(data, now=now, min_serial=min_serial)
    got.signer = signer
    return got


def scan_folder(folder):
    """[FileEntry] for every file under `folder`, sorted by path. Raises LauncherReleaseRefused on a file that may not
    be in a release (see module doc), on a link, or on an empty folder. Reads each file once."""
    import hashlib
    if not os.path.isdir(folder):
        raise LauncherReleaseRefused("That is not a folder: %s" % folder)
    out = []
    for dp, dns, fns in os.walk(folder):
        for n in dns + fns:
            if os.path.islink(os.path.join(dp, n)):
                raise LauncherReleaseRefused("The folder holds a link (%s); a release lists plain files only." % n)
        for fn in fns:
            path = os.path.join(dp, fn)
            rel = os.path.relpath(path, folder).replace(os.sep, "/")
            why = bad_path(rel)
            if why:
                raise LauncherReleaseRefused("Nothing was written: %s (%s)." % (why, rel))
            h, size = hashlib.sha256(), 0
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
                    size += len(chunk)
            out.append(FileEntry(rel, h.hexdigest(), size))
    out.sort(key=lambda f: f.path)
    if not out:
        raise LauncherReleaseRefused("The folder holds no files.")
    return out


def build_release(files, version, serial, expires):
    """Canonical file bytes, validated by the same rules clients apply (never publish what clients would refuse)."""
    data = canonical({"format": FORMAT, "version": version, "serial": serial, "expires": expires,
                      "files": [f.to_dict() for f in files]})
    parse_release(data, now=0, check_expiry=False)
    return data


def issue_release(root_key_path, folder, version, serial, expires, out_dir, anchors, identifiers=(), scan=None):
    """Publisher: list `folder`, build, root-sign and write out_dir/launcher-release.json and .sig, then verify them
    the way a client does. The key must be one of the two trusted root keys (a signing key is refused here too).
    identifiers + scan(data, identifiers) -> bool: the leak scan, injected by the caller (release.scan_bytes); it runs
    over the list (names and checksums). The folder itself is checked with packaging/check_build.py, which reads
    inside the files."""
    files = scan_folder(folder)
    data = build_release(files, version, serial, expires)
    if scan is not None and identifiers and scan(data, identifiers):
        raise LibsyncError("Nothing was written: the release list contains a name that identifies the publisher.")
    sig = keys.load_signing_key(root_key_path).sign(data).signature
    try:
        keys.verify_root_signature(anchors, data, sig)
    except BadSignature:
        raise LibsyncError("That key is not one of the trusted root keys, so no client would accept the release. "
                           "Use the root key or the backup root key.")
    atomic_write(os.path.join(out_dir, "launcher-release.json"), data)
    atomic_write(os.path.join(out_dir, "launcher-release.json.sig"), sig)
    return verify_release(anchors, data, sig, now=expires - 1)
