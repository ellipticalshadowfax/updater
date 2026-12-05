"""What a client does with a notice (the format and its checks are in libsync/notices.py).

    choose(lib, anchors, now, lang, fetched)   the one notice to show, or None
    last_check / write_last_check              when the user last asked the server (local file, local clock)
    manifest_installed_at                      when the list of files now on the drive was installed

Where the bytes come from: the update check calls Fetcher.fetch_small_files for System/notices.json (and its .sig)
when the signed manifest names a hash the drive does not hold yet, and passes the result as `fetched`; otherwise, and
after any import or with no network at all, the copy in the library is read, but only if its hash still matches
state.json (the same rule as bridges.json). Anything unreadable, oversized, malformed or unsigned-with-an-address
yields None, silently: no log, no error, the update goes on. Showing a notice sends nothing and writes nothing; the
launcher records the id (libsync.notices.mark_seen) only when the user presses "Got it".

Choosing: of the notices in the file, those whose expiry day has not passed and whose id is not in the drive's seen
list; the newest date wins (later in the file on a tie). A fetched file that verifies replaces the stored one even
when it has nothing to show (the publisher withdrew it); a fetched file that does not verify is ignored and the
stored one is considered instead.
"""
import hashlib
import json
import os

from libsync import notices as N
from libsync import paths, state
from libsync.errors import LibsyncError
from libsync.util import atomic_write, canonical, read_bytes

LAST_CHECK = "last-check.json"


class Shown(object):
    """What the launcher displays: plain strings."""

    def __init__(self, notice, lang):
        self.id, self.date, self.expires = notice.id, notice.date, notice.expires
        self.title, self.text = notice.text_for(lang)

    def __repr__(self):
        return "<Shown %s %s>" % (self.id, self.date)


def _library_file(lib, rel, limit):
    """Bytes of an imported file whose hash still matches state.json, else None (absent, changed, too large)."""
    try:
        ent = state.load_state(lib)["have"].get(rel)
        if not ent:
            return None
        path = paths.to_os(lib, rel)
        if os.path.getsize(path) > limit:
            return None
        data = read_bytes(path, limit)
        return data if hashlib.sha256(data).hexdigest() == ent[0] else None
    except (LibsyncError, OSError):
        return None


def _verified(data, sig, anchors):
    if data is None:
        return None
    try:
        return N.verify_notices(anchors, data, sig).notices
    except (LibsyncError, ValueError, TypeError):
        return None


def _best(notices, seen, now):
    live = [(n.date, i, n) for i, n in enumerate(notices) if n.id not in seen and not N.is_expired(n, now)]
    return max(live, key=lambda t: t[:2])[2] if live else None


def choose(lib, anchors, now=None, lang="en", fetched=None):
    """The notice to show (a Shown) or None. `fetched` is {path: bytes} from Fetcher.fetch_small_files, or None."""
    try:
        fetched = fetched or {}
        seen = N.seen_ids(lib)
        stored = (_library_file(lib, N.NOTICES_PATH, N.MAX_BYTES), _library_file(lib, N.SIG_PATH, 1024))
        candidates = []
        if fetched:
            candidates.append((fetched.get(N.NOTICES_PATH, stored[0]), fetched.get(N.SIG_PATH, stored[1])))
        candidates.append(stored)
        for data, sig in candidates:
            got = _verified(data, sig, anchors)
            if got is not None:
                n = _best(got, seen, now)
                return Shown(n, lang) if n is not None else None
    except Exception:                       # a notice must never stop anything: unreadable means nothing to show
        return None
    return None


# -- local facts for the update screen --------------------------------------------------------------------------
def last_check(lib):
    """Unix time of the last successful update check, from .library/last-check.json; None if unknown or odd."""
    try:
        d = json.loads(read_bytes(state.meta_path(lib, LAST_CHECK), 4096).decode("utf-8"))
        at = d["at"]
        assert d["format"] == 1 and type(at) is int and at >= 0
        return at
    except (LibsyncError, OSError, ValueError, KeyError, TypeError, AssertionError):
        return None


def write_last_check(lib, now):
    """Best effort; a drive that cannot be written to simply has no 'last checked' line."""
    try:
        atomic_write(state.meta_path(lib, LAST_CHECK), canonical({"format": 1, "at": int(now)}))
        return True
    except (OSError, LibsyncError):
        return False


def manifest_installed_at(lib):
    """When the list of files on this drive was installed (modification time of .library/manifest.json), or None.
    The list itself carries no date, so this is the age of the drive's copy, not of the server's."""
    try:
        return int(os.stat(state.meta_path(lib, "manifest.json")).st_mtime)
    except OSError:
        return None
