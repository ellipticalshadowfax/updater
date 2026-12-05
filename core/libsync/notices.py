"""Built-in notices: a short plain-text message from the publisher, shown when the user checks for updates.

Carried as an ordinary file of the System collection, so the signed manifest already hashes it:

    System/notices.json        UTF-8 JSON, at most MAX_BYTES
    System/notices.json.sig    optional: 64-byte Ed25519 signature of the OFFLINE ROOT (or backup root) over the exact
                               bytes of notices.json. Needed whenever the file contains an address.

    {"format": 1,
     "notices": [{"id": "bridges-2026-12", "date": "2026-12-01", "expires": "2027-01-31",      # expires optional
                  "title": {"en": "New bridges", "es": "Puentes nuevos"},
                  "text":  {"en": "...", "es": "..."}}]}                                        # one language is enough

Rules:
  * Plain text only. Markup (< or >), control and direction characters are refused; nothing is ever opened, run or
    rendered, and showing a notice sends nothing.
  * The client finds addresses itself, with find_address() below, which the publisher command uses too. A file with
    an address and no valid root or backup-root signature is refused WHOLE (never shown). The delegated signing key
    cannot sign it: that key lives on the online signing machine, and a stolen one must not be able to push
    persuasive text that sends users somewhere else. A publisher cannot declare a notice address-free.
  * Every field has a size cap; anything unreadable, oversized or malformed is refused whole (the client then shows
    nothing and the update goes on). One notice per id, at most MAX_NOTICES per file.
  * `format` is the version of this layout. A later kind of notice gets a new number; older clients then ignore the
    file.

Which ids were shown is remembered in the library's state.json, in the one optional field "notices_seen" (a list of
ids, newest last, at most MAX_SEEN). Older code ignores the field; code here treats anything odd in it as "nothing
seen". It is never kept anywhere else, never sent anywhere, and a notice never changes a setting.

This module is pure apart from seen_ids/mark_seen. What a client does with a notice (fetching, choosing, showing) is
in fetch/notices.py. There is no second signature routine: keys.verify_root_signature does the check.
"""
import datetime
import json
import os
import re
import time
import unicodedata
from collections import namedtuple

from . import commit, keys, state
from .errors import BadSignature, LibsyncError
from .util import atomic_write, canonical

NOTICES_PATH = "System/notices.json"
SIG_PATH = NOTICES_PATH + ".sig"
FORMAT = 1
MAX_BYTES = 64 << 10
MAX_NOTICES = 5
MAX_ID, MAX_TITLE, MAX_TEXT = 64, 100, 2000
MAX_SEEN = 100
SEEN_KEY = "notices_seen"
LANGS = ("en", "es")

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,%d}" % (MAX_ID - 1))
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_KEYS = ("id", "date", "expires", "title", "text")
_ADDRESS = re.compile(r"://|\.onion|www\.|[\w-]+\.[^\W\d_]{2,}", re.IGNORECASE)
_DOTS = dict((ord(c), ".") for c in "\u3002\uff61\u2024\ufe52")      # look-alike full stops NFKC leaves alone
_BAD_CATEGORIES = ("Cc", "Cf", "Cs", "Co", "Zl", "Zp")

Verified = namedtuple("Verified", "notices signer")        # signer: "root" | "backup_root" | None (no address, none needed)


class NoticesRefused(LibsyncError):
    """The notices file was not accepted. str(e) is a plain sentence; clients show nothing and carry on."""


def _refuse(msg):
    raise NoticesRefused("The notice was not accepted: %s." % msg)


# -- addresses --------------------------------------------------------------------------------------------------
def find_address(text):
    """The first address-looking piece of `text`, or None. ONE pattern, used by the client and the publisher
    command. Deliberately conservative (false positives cost only a root signature): anything with "://", ".onion"
    or "www.", or a dotted name whose last part is two or more letters ("example.com", "file.txt"). Version numbers
    ("1.2.3"), sentence-ending full stops and ordinary words do not match. Not caught, by design of the pattern:
    addresses written to dodge it ("example dot com") and bare IP numbers; the plain-text rule is the second line
    of defence."""
    if not isinstance(text, str):
        return None
    t = unicodedata.normalize("NFKC", text).translate(_DOTS)
    m = _ADDRESS.search(t)
    if m is None:
        return None
    a, b = m.start(), m.end()
    while a > 0 and not t[a - 1].isspace():
        a -= 1
    while b < len(t) and not t[b].isspace():
        b += 1
    return t[a:b].strip(".,;:!?)(\"'") or m.group(0)


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            for s in _strings(k):
                yield s
            for s in _strings(v):
                yield s
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            for s in _strings(v):
                yield s


def _load(data):
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_BYTES:
        _refuse("the file is far larger than a notice should be")
    try:
        return json.loads(bytes(data).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        _refuse("the file cannot be read")


def address_in(data):
    """The first address found anywhere in the file (after JSON decoding, so \\u002e does not hide a dot), or None."""
    for s in _strings(_load(data)):
        a = find_address(s)
        if a:
            return a
    return None


def needs_root_signature(data):
    return address_in(data) is not None


# -- format -----------------------------------------------------------------------------------------------------
def valid_id(x):
    return isinstance(x, str) and bool(_ID.fullmatch(x))


def _day(s, what):
    if not (isinstance(s, str) and _DATE.fullmatch(s)):
        _refuse("a %s is not written as year-month-day" % what)
    try:
        return datetime.date(int(s[:4]), int(s[5:7]), int(s[8:]))
    except ValueError:
        _refuse("a %s is not a real date" % what)


def _plain(s, limit, what, multiline):
    if not isinstance(s, str) or not s.strip():
        _refuse("a %s is empty or not text" % what)
    if len(s) > limit:
        _refuse("a %s is too long" % what)
    if "<" in s or ">" in s:
        _refuse("a %s contains markup, and notices are plain text only" % what)
    for ch in s:
        if ch == "\n" and multiline:
            continue
        if unicodedata.category(ch) in _BAD_CATEGORIES:
            _refuse("a %s contains a control or hidden character" % what)
    return s


def _by_language(d, limit, what, multiline):
    if not isinstance(d, dict) or not d:
        _refuse("a %s is missing" % what)
    out = {}
    for lang, s in d.items():
        if lang not in LANGS:
            _refuse("a %s is in a language this program does not know" % what)
        out[lang] = _plain(s, limit, what, multiline)
    return out


class Notice(object):
    __slots__ = ("id", "date", "expires", "title", "text")

    def __init__(self, nid, date, expires, title, text):
        self.id, self.date, self.expires, self.title, self.text = nid, date, expires, title, text

    @staticmethod
    def _pick(d, lang):
        if lang in d:
            return d[lang]
        for other in LANGS:                                   # the other language when the wanted one is missing
            if other in d:
                return d[other]
        return ""

    def text_for(self, lang):
        """(title, text) in `lang`, each falling back to the other language when it has none."""
        return self._pick(self.title, lang), self._pick(self.text, lang)

    def to_dict(self):
        d = {"id": self.id, "date": self.date, "title": dict(self.title), "text": dict(self.text)}
        if self.expires:
            d["expires"] = self.expires
        return d

    def __repr__(self):
        return "<Notice %s %s>" % (self.id, self.date)


def _notice(o):
    if not isinstance(o, dict):
        _refuse("an entry is not written correctly")
    for k in o:
        if k not in _KEYS:
            _refuse("an entry has a setting this program does not know")
    if not valid_id(o.get("id")):
        _refuse("an id is missing or not made of letters, digits, - and _ (at most %d)" % MAX_ID)
    _day(o.get("date"), "date")
    expires = o.get("expires")
    if expires is not None:
        _day(expires, "end date")
    return Notice(o["id"], o["date"], expires, _by_language(o.get("title"), MAX_TITLE, "title", False),
                  _by_language(o.get("text"), MAX_TEXT, "text", True))


def parse_notices(data):
    """Bytes -> [Notice], or NoticesRefused. Checks size, shape, caps and plain text; NOT the signature."""
    obj = _load(data)
    if not isinstance(obj, dict):
        _refuse("the file is not written correctly")
    for k in obj:
        if k not in ("format", "notices"):
            _refuse("the file has a setting this program does not know")
    if type(obj.get("format")) is not int or obj["format"] != FORMAT:
        _refuse("it is written for a different version of the program")
    items = obj.get("notices")
    if not isinstance(items, list) or len(items) > MAX_NOTICES:
        _refuse("it holds no list of notices or too many")
    out = [_notice(o) for o in items]
    if len(set(n.id for n in out)) != len(out):
        _refuse("two notices have the same id")
    return out


def verify_notices(anchors, data, sig=None):
    """The whole client check: size, shape and caps, then, if the file holds an address anywhere, the detached
    root (or backup-root) signature. Returns Verified(notices, signer) or raises NoticesRefused. Expiry and seen ids
    are not part of this: see fetch/notices.py."""
    notices = parse_notices(data)
    if not needs_root_signature(data):
        return Verified(notices, None)
    try:
        signer = keys.verify_root_signature(anchors, bytes(data), bytes(sig or b""))
    except BadSignature:
        _refuse("it names an address, and an address needs the publisher's main key, which did not sign it")
    return Verified(notices, signer)


def today(now):
    return datetime.datetime.fromtimestamp(time.time() if now is None else now, datetime.timezone.utc).date()


def is_expired(notice, now=None):
    """A notice is shown through the whole day named in `expires` (UTC) and not after it."""
    return bool(notice.expires) and today(now) > _day(notice.expires, "end date")


# -- publisher --------------------------------------------------------------------------------------------------
def build_notices(items):
    """Canonical file bytes from a list of notice dicts, validated by the rules clients apply."""
    data = canonical({"format": FORMAT, "notices": list(items)})
    parse_notices(data)
    return data


def issue_notices(out_dir, add=None, remove=None, anchors=None, root_key_path=None, identifiers=(), scan=None):
    """Create or edit out_dir/notices.json: `add` (a notice dict) replaces the notice with the same id or is added,
    `remove` (an id) drops one. If the result holds an address, it is signed with the root key and written with
    notices.json.sig, and verified the way a client does (a key that is not a trusted root is refused); otherwise any
    old .sig is removed. Nothing is written when anything is refused. scan(data, identifiers) -> bool is the injected
    leak scan (release.scan_bytes). Returns Verified."""
    path = os.path.join(out_dir, "notices.json")
    sig_path = path + ".sig"
    items = []
    if os.path.exists(path):
        try:
            with open(path, "rb") as f:
                items = [n.to_dict() for n in parse_notices(f.read(MAX_BYTES + 1))]
        except OSError:
            raise LibsyncError("The existing notices file cannot be read: %s" % path)
    if remove is not None:
        if remove not in [i["id"] for i in items]:
            raise LibsyncError("There is no notice with the id %s in that file." % remove)
        items = [i for i in items if i["id"] != remove]
    if add is not None:
        _notice(add)
        items = [i for i in items if i["id"] != add["id"]] + [add]
    data = build_notices(items)
    if scan is not None and identifiers and scan(data, identifiers):
        raise LibsyncError("Nothing was written: the notice contains a name that identifies the publisher "
                           "or a name you asked to keep out.")
    sig = None
    found = address_in(data)
    if found:
        if not (root_key_path and anchors):
            raise LibsyncError("Nothing was written: the notice contains an address (%s), so it must be signed with "
                               "the offline root key. Run again with --root-key and --trust." % found[:60])
        sig = keys.load_signing_key(root_key_path).sign(data).signature
        try:
            keys.verify_root_signature(anchors, data, sig)
        except BadSignature:
            raise LibsyncError("Nothing was written: that key is not one of the trusted root keys, so no client "
                               "would accept the notice. Use the root key or the backup root key.")
    got = verify_notices(anchors, data, sig) if anchors else Verified(parse_notices(data), None)
    atomic_write(path, data)
    if sig is not None:
        atomic_write(sig_path, sig)
    elif os.path.exists(sig_path):
        os.remove(sig_path)
    return got


# -- what the library remembers ---------------------------------------------------------------------------------
def _clean(ids):
    if not isinstance(ids, list):
        return []
    out = []
    for i in ids:
        if valid_id(i) and i not in out:
            out.append(i)
    return out[-MAX_SEEN:]


def seen_ids(lib):
    """Ids already shown, from state.json; [] when absent, damaged or odd (never raises)."""
    try:
        return _clean(state.load_state(lib).get(SEEN_KEY))
    except (LibsyncError, OSError):
        return []


def mark_seen(lib, nid):
    """Remember that notice `nid` was shown. Best effort: returns False (writing nothing) if the state cannot be
    read or written. A pending interrupted import is finished first, as every library change does."""
    if not valid_id(nid):
        return False
    try:
        commit.recover(lib)
        st = state.load_state(lib)
        ids = _clean(st.get(SEEN_KEY))
        if nid in ids and st.get(SEEN_KEY) == ids:
            return True
        if nid not in ids:
            ids.append(nid)
        st[SEEN_KEY] = ids[-MAX_SEEN:]
        state.save_state(lib, st)
        return True
    except (LibsyncError, OSError):
        return False
