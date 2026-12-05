"""What a client does with a root-signed launcher release (the format and its checks are in libsync/launcher_release.py).

    load_release(lib, anchors, ...)     the release file: freshly fetched bytes, else the imported System copy
                                        (hash-checked against state.json like bridges.json), verified, serial remembered
    installed_release(app_dir, anchors) the release the running folder was installed from (Launcher.release.json), or None
    changed_files(app_dir, release)     the entries whose file in the running folder is missing, shorter, longer or different
    find_offer(...)                     all of the above: an Offer (what would change and how big) or None
    download_changed(fetcher, offer, dest, accepted=...)   fetch only the changed files, hash checked, into `dest`

Where the bytes come from: the update check calls Fetcher.fetch_small_files for System/launcher-release.json and its
.sig (the same one-plain-request path notices use) and passes the result as `fetched`; otherwise the copy in the library
is read, but only if its hash still matches state.json. A release that is fetched or stored but refused raises
LauncherReleaseRefused with a plain sentence (wrong key, expired, older than one already accepted, replayed...), and
nothing is written except the remembered serial of a release that passed.

Memory (.library/launcher-release-state.json): the highest serial accepted and the sha-256 of that file. An old
release cannot be replayed; a different file under the same serial is refused. Bookkeeping, not trust: it is only
ever compared, every release is verified afresh.

The user is asked first: download_changed refuses unless the caller passes accepted=True, which only the user's
"yes" may produce. The files go through the existing Fetcher (download_one: Tor, range resume, retries, endpoint
switching, sha-256 checked) and are then moved into `dest`; each is checked once more on arrival.
"""
import hashlib
import json
import os

from libsync import keys, paths, state
from libsync import launcher_release as LR
from libsync.errors import BadSignature, InsufficientSpace, LibsyncError
from libsync.launcher_release import LauncherReleaseRefused
from libsync.util import atomic_write, canonical, read_bytes

from .errors import Unavailable

STATE_NAME = "launcher-release-state.json"
INSTALLED = "Launcher.release.json"
INSTALLED_SIG = INSTALLED + ".sig"
RESERVE = 64 << 20          # free space left over on the drive after staging


class NotAsked(LibsyncError):
    """Download_changed was called without the user's yes. A programming error, never shown."""


# -- memory ---------------------------------------------------------------------------------------------------
def load_memory(lib):
    """(serial, sha) remembered, (0, None) when absent or damaged."""
    try:
        d = json.loads(read_bytes(state.meta_path(lib, STATE_NAME), 4096).decode("utf-8"))
        assert d["format"] == 1 and type(d["serial"]) is int and d["serial"] >= 0
        assert d["sha"] is None or (isinstance(d["sha"], str) and len(d["sha"]) == 64)
        return d["serial"], d["sha"]
    except (LibsyncError, OSError, ValueError, KeyError, TypeError, AssertionError, AttributeError):
        return 0, None


def save_memory(lib, serial, sha):
    atomic_write(state.meta_path(lib, STATE_NAME), canonical({"format": 1, "serial": serial, "sha": sha}))


# -- the file -------------------------------------------------------------------------------------------------
def _library_file(lib, rel, limit):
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


def wanted():
    """What to ask Fetcher.fetch_small_files for."""
    return {LR.RELEASE_PATH: LR.MAX_BYTES, LR.SIG_PATH: 1024}


def load_release(lib, anchors, now=None, fetched=None):
    """(Release, data, sig) for the best release file, or None when there is none. Raises LauncherReleaseRefused,
    with a plain sentence, when the file is there and not acceptable. Remembers a verified serial."""
    fetched = fetched or {}
    data = fetched.get(LR.RELEASE_PATH)
    sig = fetched.get(LR.SIG_PATH)
    if data is None:
        data = _library_file(lib, LR.RELEASE_PATH, LR.MAX_BYTES)
        sig = _library_file(lib, LR.SIG_PATH, 1024)
    elif sig is None:
        sig = _library_file(lib, LR.SIG_PATH, 1024)
    if data is None:
        return None
    mem_serial, mem_sha = load_memory(lib)
    got = LR.verify_release(anchors, data, sig, now=now, min_serial=mem_serial)
    sha = hashlib.sha256(data).hexdigest()
    if got.serial == mem_serial and mem_sha and mem_sha != sha:
        raise LauncherReleaseRefused("The program update was not accepted: a second, different update has the same "
                                     "number as the one already accepted. Nothing was changed.")
    if got.serial > mem_serial or (got.serial == mem_serial and not mem_sha):
        try:
            save_memory(lib, got.serial, sha)
        except (OSError, LibsyncError):
            pass
    return got, data, sig


# -- the running folder ---------------------------------------------------------------------------------------
def installed_release(app_dir, anchors):
    """The Release the running folder was installed from, or None (a folder that never self-updated, or whose
    record is missing or does not verify). Expiry is not applied: an old record still says what is installed."""
    try:
        data = read_bytes(os.path.join(app_dir, INSTALLED), LR.MAX_BYTES)
        sig = read_bytes(os.path.join(app_dir, INSTALLED_SIG), 1024)
        signer = keys.verify_root_signature(anchors, data, sig)
        got = LR.parse_release(data, check_expiry=False)
        got.signer = signer
        return got
    except (LibsyncError, OSError, BadSignature):
        return None


def _same(path, entry):
    try:
        if os.path.getsize(path) != entry.size:
            return False
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest() == entry.sha256
    except OSError:
        return False


def changed_files(app_dir, release, progress=None):
    """[FileEntry] of the release whose file in the running folder differs or is missing. Size first, hash second."""
    out = []
    for i, f in enumerate(release.files):
        if progress:
            progress("compare", i, len(release.files))
        if not _same(paths.to_os(app_dir, f.path), f):
            out.append(f)
    return out


class Offer(object):
    """A verified release and what applying it would change. Plain facts for the screen that asks the user."""

    def __init__(self, release, data, sig, changed, current_version=None):
        self.release, self.data, self.sig, self.changed = release, data, sig, list(changed)
        self.current_version = current_version

    @property
    def version(self):
        return self.release.version

    @property
    def serial(self):
        return self.release.serial

    @property
    def download_bytes(self):
        return sum(f.size for f in self.changed)

    def __repr__(self):
        return "<Offer %s serial %d, %d file(s), %d bytes>" % (self.version, self.serial, len(self.changed),
                                                               self.download_bytes)


def find_offer(lib, anchors, app_dir, now=None, fetched=None, skip_serial=0, progress=None):
    """An Offer when a verified release is newer than what the running folder holds and something differs; None when
    there is no release, nothing newer, or nothing to change. `skip_serial`: a release that was tried and rolled back
    (serial <= it) is not offered again. Raises LauncherReleaseRefused for a release file that is refused."""
    got = load_release(lib, anchors, now=now, fetched=fetched)
    if got is None:
        return None
    rel, data, sig = got
    cur = installed_release(app_dir, anchors)
    if cur is not None and rel.serial <= cur.serial:
        return None
    if rel.serial <= skip_serial:
        return None
    changed = changed_files(app_dir, rel, progress=progress)
    if not changed:
        return None
    return Offer(rel, data, sig, changed, cur.version if cur else None)


# -- the download ---------------------------------------------------------------------------------------------
def download_changed(fetcher, offer, dest, accepted=False, free_bytes=None, reserve=RESERVE):
    """Fetch every changed file of the offer into dest/<path> through `fetcher` (a core fetch.Fetcher). Needs the
    user's yes (accepted=True). Space is checked first (InsufficientSpace before the first byte). A file the server
    does not hold, or one that arrives with the wrong hash, stops the whole job with a plain message and leaves
    `dest` for the caller to clear. Returns the number of files placed."""
    if accepted is not True:
        raise NotAsked("The user has not been asked.")
    total = offer.download_bytes
    if free_bytes is not None and total + reserve > free_bytes:
        raise InsufficientSpace(total, free_bytes, reserve)
    fetcher._total = total
    n, placed = 0, {}
    import shutil
    for f in offer.changed:
        target = paths.to_os(dest, f.path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if os.path.exists(target):
            os.remove(target)
        if f.sha256 in placed:                           # the same content under a second name: copy, do not refetch
            shutil.copyfile(placed[f.sha256], target)
            n += 1
            continue
        try:
            fetcher.download_one(f.sha256, f.size)
        except Unavailable:
            raise LauncherReleaseRefused("The program update could not be downloaded: the update server does not "
                                         "have all of its files yet. Nothing was changed. Try again later.")
        src = os.path.join(fetcher.store, f.sha256)
        if not _same(src, f):
            raise LauncherReleaseRefused("The program update could not be downloaded: a file arrived damaged. "
                                         "Nothing was changed.")
        try:
            os.rename(src, target)
        except OSError:
            shutil.copyfile(src, target)
        placed[f.sha256] = target
        n += 1
    return n
