"""Self-update, the drive side: stage a verified launcher release, swap it in at the next start, roll back if it fails.

Why this shape:
  * Only a root-signed release is ever staged (core/libsync/launcher_release.py), and only after the user said yes.
  * Windows cannot overwrite or delete a running program, but it CAN rename one, and a loaded DLL as well (not a folder
    that holds one). So the swap is done per FILE with renames only, and only for the files that changed:
    old file -> Launcher.previous/<same path>, staged file -> its place. Nothing is overwritten or deleted.
    (Renaming a running program's files on Windows is the one thing this module relies on that has not been
    run there yet.)
  * The whole job is one small journal, Launcher.update.json, rewritten atomically at each phase. Every start
    calls start_step() first; it can finish, undo or leave alone whatever the journal says, from ANY point a power
    cut, a pulled stick or a crash may have stopped it. Each rename step is a faults.tick(), so the tests stop the job
    at every one of them.

Layout, all inside the launcher folder (the drive's top folder; trust.json, online.json, ClientAuth/, Library/ are
never touched, a release cannot name them):

    Launcher.staged/            the downloaded changed files, by their release path, plus the release record
    Launcher.previous/          the files that were replaced, by the same paths
    Launcher.update.json        the journal (phase: staged -> swapping -> trial -> done; or rolledback / failed)
    Launcher.release.json[.sig] the release this folder was installed from (what "current version" means)
    Restore-Launcher-<ver>.bat  written before the first rename; puts the previous version back by hand if the new
                                one will not even start the program that would roll back

Phases:
  staged     all files downloaded and hashed; nothing on the drive has changed yet.
  swapping   renames under way. A start that finds this undoes them (a cut in the middle) and tries once more.
  trial      swap complete. Each start marks itself "booting"; the launcher calls confirm_start() once its window is
             up. A start that finds "booting" still set means the last start never got there: roll back. Two confirmed
             starts in a row end the trial. Only then is Launcher.previous deleted ("done" is written first).
  rolledback / failed   nothing is changed any more; the journal keeps the reason and the release serial so the
             same release is not offered again (rolled_back_serial()).

Nothing here talks to the network; stage_update takes a core Fetcher and the user's recorded yes.
"""
import json
import os
import shutil
import subprocess
import sys

from . import _libsync  # noqa: F401
from libsync import faults, keys
from libsync import launcher_release as LR
from libsync.errors import LibsyncError
from libsync.launcher_release import LauncherReleaseRefused
from libsync.util import atomic_write, canonical, read_bytes
from fetch import launcher_update as LU
from fetch.launcher_update import NotAsked

STAGED, PREVIOUS = "Launcher.staged", "Launcher.previous"
JOURNAL = "Launcher.update.json"
RECORD, RECORD_SIG = LU.INSTALLED, LU.INSTALLED_SIG
FORMAT = 1
MAX_SWAP_ATTEMPTS = 2           # a swap cut off by a crash is undone and tried again once
CONFIRMS_NEEDED = 2             # clean starts before Launcher.previous may go
PENDING = ("staged", "swapping", "trial", "done")

_rename = os.rename             # tests swap this to make a step fail (antivirus, a locked file)


class UpdateBusy(LibsyncError):
    pass


class Outcome(object):
    """What start_step did, for the screen. kind: None (nothing to say), "applied" (new files in place: restart now),
    "rolled_back" (old files are back; restart if `restart`), "not_applied" (nothing was changed)."""

    def __init__(self, kind=None, restart=False, version=None, reason=None):
        self.kind, self.restart, self.version, self.reason = kind, restart, version, reason

    def text(self, lang="en"):
        return outcome_text(self, lang)

    def __repr__(self):
        return "<Outcome %s restart=%s>" % (self.kind, self.restart)


_TEXT = {
    "applied": {
        "en": ("The program was updated to version %(v)s. It is starting again.",),
        "es": ("El programa se actualizó a la versión %(v)s. Se está iniciando de nuevo.",)},
    "rolled_back": {
        "en": ("The new version of the program did not work on this computer, so the old version was put back. "
               "Your files were not touched. %(why)s",),
        "es": ("La versión nueva del programa no funcionó en este equipo, así que se volvió a poner la anterior. "
               "Sus archivos no se tocaron. %(why)s",)},
    "not_applied": {
        "en": ("The program update could not be put in place, so it was not applied. Nothing was changed. %(why)s",),
        "es": ("No se pudo instalar la actualización del programa, así que no se aplicó. No se cambió nada. %(why)s",)},
}


def outcome_text(outcome, lang="en"):
    """A plain sentence for an Outcome, or None. English and Spanish."""
    if outcome is None or outcome.kind not in _TEXT:
        return None
    lang = lang if lang in ("en", "es") else "en"
    return (_TEXT[outcome.kind][lang][0] % {"v": outcome.version or "", "why": outcome.reason or ""}).strip()


# -- the journal ------------------------------------------------------------------------------------------------
def _p(app, *parts):
    return os.path.join(app, *parts)


def read_journal(app):
    """The journal dict, or None when there is none or it cannot be read (it is bookkeeping: unreadable means
    nothing pending)."""
    try:
        d = json.loads(read_bytes(_p(app, JOURNAL), 1 << 20).decode("utf-8"))
        assert d["format"] == FORMAT and d["phase"] in PENDING + ("rolledback", "failed")
        assert isinstance(d["ops"], list)
        return d
    except (LibsyncError, OSError, ValueError, KeyError, TypeError, AssertionError, AttributeError):
        return None


def write_journal(app, j):
    j = dict(j)
    j["format"] = FORMAT
    atomic_write(_p(app, JOURNAL), canonical(j))


def pending(app):
    """True while an update is staged, being swapped, or on trial."""
    j = read_journal(app)
    return bool(j) and j["phase"] in PENDING


def rolled_back_serial(app):
    """The serial of a release that was tried and failed here (0 if none): pass it to find_offer as skip_serial."""
    j = read_journal(app)
    return j.get("serial", 0) if j and j["phase"] in ("rolledback", "failed") else 0


def waiting_restart(app):
    """True while a downloaded update is staged and waits for the next start to be put in place."""
    j = read_journal(app)
    return bool(j) and j["phase"] == "staged"


def unseen_outcome(app):
    """An Outcome for a finished-but-never-reported failure (a rolled-back or not-applied update), or an empty Outcome.
    A roll-back at start-up restarts the program at once (relaunch), so the screen of the restarted program is the
    one that can say it; mark_told() keeps it from being said twice."""
    j = read_journal(app)
    if not j or j.get("told") or j["phase"] not in ("rolledback", "failed"):
        return Outcome()
    kind = "rolled_back" if j["phase"] == "rolledback" else "not_applied"
    return Outcome(kind, False, j.get("version"), j.get("reason") or "")


def mark_told(app):
    """Record that the user has been told how a failed update ended (the journal itself stays: it remembers which
    release not to offer again)."""
    j = read_journal(app)
    if j and j["phase"] in ("rolledback", "failed") and not j.get("told"):
        write_journal(app, dict(j, told=True))


def _rmtree(path):
    shutil.rmtree(path, ignore_errors=True)


def _rm(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _sorted_ops(paths_):
    """Launcher program last (its two renames sit next to each other: the one moment a double-click could find no
    program), the release record after everything else."""
    def key(p):
        if p in (RECORD, RECORD_SIG):
            return (2, p)
        top = "/" not in p and p.lower().endswith((".exe", ".bat", ".cmd"))
        return (1 if top else 0, p)
    return sorted(paths_, key=key)


# -- staging (the user said yes) ---------------------------------------------------------------------------------
def offer_text(offer, lang="en"):
    """(title, body) for the question put to the user BEFORE anything is downloaded. Plain words; no keys."""
    mb = "%.1f MB" % (offer.download_bytes / 1e6)
    n = len(offer.changed)
    if lang == "es":
        return ("Hay una versión nueva del programa",
                "Hay una versión nueva del programa (%s). Se descargarán %d archivo(s), unos %s. "
                "Se instalará la próxima vez que abra el programa y la versión actual se conservará por si hace falta "
                "volver atrás. Sus archivos no se tocan. ¿Descargarla ahora?" % (offer.version, n, mb))
    return ("A newer version of the program is available",
            "A newer version of the program (%s) is available. It will download %d file(s), about %s, and be put in "
            "place the next time you open the program. The current version is kept so it can be put back if "
            "needed. Your files are not touched. Download it now?" % (offer.version, n, mb))


def clear_staging(app):
    _rmtree(_p(app, STAGED))


def stage_update(app, offer, fetcher, accepted, free_bytes=None):
    """Download the offer's changed files into Launcher.staged/ and record the job. `accepted` must be True, the
    user's answer to offer_text (NotAsked otherwise). Refuses while another update is pending. On any failure the
    staging folder is removed and the drive is as it was. Returns the journal dict."""
    if accepted is not True:
        raise NotAsked("The user has not been asked.")
    j = read_journal(app)
    if j and j["phase"] in PENDING:
        raise UpdateBusy("A program update is already waiting or being tried. Open the program again first.")
    staged = _p(app, STAGED)
    clear_staging(app)
    if free_bytes is None:
        free_bytes = shutil.disk_usage(app).free
    try:
        LU.download_changed(fetcher, offer, staged, accepted=True, free_bytes=free_bytes)
        atomic_write(_p(staged, RECORD), offer.data)
        atomic_write(_p(staged, RECORD_SIG), offer.sig)
    except BaseException:
        clear_staging(app)
        raise
    j = {"phase": "staged", "version": offer.version, "serial": offer.serial, "old_version": offer.current_version,
         "ops": _sorted_ops([f.path for f in offer.changed] + [RECORD, RECORD_SIG]), "attempts": 0,
         "booting": False, "confirmed": 0, "reason": ""}
    faults.tick("stage-files-done")
    write_journal(app, j)
    return j


def run_update(app, lib, anchors, fetcher, ask, lang="en", now=None, fetched=None, free_bytes=None, progress=None):
    """The whole client step, for the UI to call after an update check (the fetcher already holds the verified
    metadata): find a release, ask the user, stage it. `ask(title, body) -> bool` is the UI's yes/no. Returns the
    Offer that was staged, or None (nothing to offer, or the user said no). Raises LauncherReleaseRefused with a
    plain sentence for a release that is refused. Never changes the drive without the yes."""
    if fetched is None:
        fetched = fetcher.fetch_small_files(LU.wanted())
    offer = LU.find_offer(lib, anchors, app, now=now, fetched=fetched, skip_serial=rolled_back_serial(app),
                          progress=progress)
    if offer is None or pending(app):
        return None
    title, body = offer_text(offer, lang)
    if ask(title, body) is not True:
        return None
    stage_update(app, offer, fetcher, True, free_bytes=free_bytes)
    return offer


# -- the swap ---------------------------------------------------------------------------------------------------
def _same_file(path, size, sha):
    from fetch.launcher_update import _same
    return _same(path, LR.FileEntry("x", sha, size))


def _restore_bat_name(old_version):
    v = "".join(c for c in (old_version or "previous") if c.isalnum() or c in "._-") or "previous"
    return "Restore-Launcher-%s.bat" % v


def restore_bat_text(ops, added=()):
    """Batch text (CRLF) that puts every changed file back by hand: the old file moves back over the new one, a file
    the update added is deleted. Each line checks first, so it is safe to run twice or after a half-done swap."""
    def q(p):
        return '"%s"' % p.replace("/", "\\").replace("%", "%%")
    lines = ["@echo off", "chcp 65001 >nul", "rem Puts the previous version of the program back.",
             "rem Close the program first. Your files in the Library folder are not touched.", 'cd /d "%~dp0"']
    for p in reversed(ops):
        if p in added:
            lines.append("if exist %s del /F /Q %s" % (q(p), q(p)))
        else:
            lines.append("if exist %s move /Y %s %s >nul" % (q(PREVIOUS + "/" + p), q(PREVIOUS + "/" + p), q(p)))
    lines += ["del /F /Q %s >nul 2>nul" % q(JOURNAL), "echo Done. Start the program again.", "pause", ""]
    return "\r\n".join(lines)


def _verify_staged(app, j, anchors, now):
    """Plain reason string if the staged job cannot be applied, else None. Checks the root signature, serial and
    expiry of the staged release record again (a wrong PC clock or a replay is caught here too) and every staged
    file against it."""
    staged = _p(app, STAGED)
    try:
        data = read_bytes(_p(staged, RECORD), LR.MAX_BYTES)
        sig = read_bytes(_p(staged, RECORD_SIG), 1024)
    except (LibsyncError, OSError):
        return "The downloaded update is incomplete."
    cur = LU.installed_release(app, anchors)
    try:
        rel = LR.verify_release(anchors, data, sig, now=now, min_serial=(cur.serial + 1) if cur else 0)
    except LauncherReleaseRefused as e:
        return str(e)
    by = rel.by_path()
    for p in j["ops"]:
        if p in (RECORD, RECORD_SIG):
            continue
        ent = by.get(p)
        if ent is None:
            return "The downloaded update does not match its list."
        if not _same_file(_p(staged, *p.split("/")), ent.size, ent.sha256):
            return "A downloaded file is missing or damaged (an antivirus program may have removed it)."
    return None


def _swap(app, j):
    """Do the renames. Raises on any failure; the caller rolls back. The journal says "swapping" first."""
    staged, prev = _p(app, STAGED), _p(app, PREVIOUS)
    ops = j["ops"]
    for i, p in enumerate(ops):
        parts = p.split("/")
        live, old, new = _p(app, *parts), _p(prev, *parts), _p(staged, *parts)
        faults.tick("aside-%d" % i)
        if os.path.exists(live):
            os.makedirs(os.path.dirname(old), exist_ok=True)
            _rename(live, old)
        faults.tick("in-%d" % i)
        os.makedirs(os.path.dirname(live), exist_ok=True)
        _rename(new, live)
    faults.tick("swapped")


def rollback(app, j):
    """Put every op back to its first state. Decided from what is on disk, so it can be run again after a cut:
        old file in previous/  -> any new file in its place goes back to staged/, the old one comes home
        a file the update added -> if it is in place, it goes back to staged/
    Raises on a failed rename; nothing is deleted."""
    staged, prev = _p(app, STAGED), _p(app, PREVIOUS)
    added = j.get("added", [])
    for i, p in reversed(list(enumerate(j["ops"]))):
        parts = p.split("/")
        live, old, new = _p(app, *parts), _p(prev, *parts), _p(staged, *parts)
        faults.tick("rb-%d" % i)
        if p in added:
            if os.path.exists(live) and not os.path.exists(new):
                os.makedirs(os.path.dirname(new), exist_ok=True)
                _rename(live, new)
        elif os.path.exists(old):
            if os.path.exists(live):
                os.makedirs(os.path.dirname(new), exist_ok=True)
                os.replace(live, new)
            faults.tick("rb-home-%d" % i)
            _rename(old, live)


def _rolled_back(app, j):
    """Rollback(), True when it finished. A failure leaves the journal and Launcher.previous alone (the next start
    tries again; the Restore batch file also works)."""
    try:
        rollback(app, j)
        return True
    except Exception:
        return False


def _finish_failed(app, j, phase, reason):
    j = dict(j, phase=phase, reason=reason)
    write_journal(app, j)
    _rmtree(_p(app, STAGED))
    _rmtree(_p(app, PREVIOUS))
    _rm(_p(app, _restore_bat_name(j.get("old_version"))))


def _apply(app, j, anchors, now):
    why = _verify_staged(app, j, anchors, now)
    if why:
        _finish_failed(app, j, "failed", why)
        return Outcome("not_applied", False, j["version"], why)
    added = [p for p in j["ops"] if not os.path.exists(_p(app, *p.split("/")))]
    j = dict(j, phase="swapping", attempts=j.get("attempts", 0) + 1, added=added)
    atomic_write(_p(app, _restore_bat_name(j.get("old_version"))), restore_bat_text(j["ops"], added).encode("utf-8"))
    faults.tick("journal-swapping")
    write_journal(app, j)
    try:
        _swap(app, j)
    except Exception as e:                          # a file vanished, was locked, the stick failed: undo it all
        why = "The files could not be replaced (%s)." % e.__class__.__name__
        if _rolled_back(app, j):
            _finish_failed(app, j, "failed", why)
        return Outcome("not_applied", False, j["version"], why)
    j = dict(j, phase="trial", booting=False, confirmed=0)
    faults.tick("journal-trial")
    write_journal(app, j)
    return Outcome("applied", True, j["version"])


def start_step(app, anchors, now=None):
    """Call first thing at every start. Finishes, undoes or leaves alone whatever the journal says. Returns an
    Outcome; `outcome.restart` means: start the program again now (new files are in place, or old ones came back).
    Never raises for a problem with the update itself (a simulated kill in the tests is a BaseException and does)."""
    j = read_journal(app)
    if j is None:
        return Outcome()
    phase = j["phase"]
    if phase == "staged":
        return _apply(app, j, anchors, now)
    if phase == "swapping":                         # cut in the middle of the renames
        if not _rolled_back(app, j):
            return Outcome("not_applied", False, j.get("version"), "The previous update could not be undone yet.")
        if j.get("attempts", 0) < MAX_SWAP_ATTEMPTS:
            return _apply(app, dict(j, phase="staged"), anchors, now)
        _finish_failed(app, j, "failed", "The update was interrupted too many times.")
        return Outcome("rolled_back", True, j.get("version"), "It was interrupted too many times.")
    if phase == "trial":
        if j.get("booting"):                        # the last start never confirmed
            if not _rolled_back(app, j):
                return Outcome("not_applied", False, j.get("version"), "The previous version could not be put back yet.")
            why = "It did not start properly."
            _finish_failed(app, j, "rolledback", why)
            return Outcome("rolled_back", True, j.get("version"), why)
        write_journal(app, dict(j, booting=True))
        return Outcome()
    if phase == "done":
        _cleanup_done(app, j)
    return Outcome()


def _cleanup_done(app, j):
    _rmtree(_p(app, STAGED))
    _rmtree(_p(app, PREVIOUS))
    _rm(_p(app, _restore_bat_name(j.get("old_version"))))
    _rm(_p(app, JOURNAL))


def confirm_start(app):
    """The launcher calls this once its window is up. Counts a clean start; the second one ends the trial and lets
    the previous version go. Returns True while a trial is still running."""
    j = read_journal(app)
    if not j or j["phase"] != "trial" or not j.get("booting"):
        return bool(j) and j["phase"] == "trial"
    n = j.get("confirmed", 0) + 1
    if n >= CONFIRMS_NEEDED:
        write_journal(app, dict(j, phase="done", booting=False, confirmed=n))
        faults.tick("confirm-done")
        _cleanup_done(app, j)
        return False
    write_journal(app, dict(j, booting=False, confirmed=n))
    return True


def relaunch(argv=None):
    """Start the program again (the files on disk are new, this process is the old one) and let the caller exit."""
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = [sys.executable] + args if getattr(sys, "frozen", False) else [sys.executable, "-m", "launcher"] + args
    subprocess.Popen(cmd, close_fds=True)
