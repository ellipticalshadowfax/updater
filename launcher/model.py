"""Tk-free launcher logic. Every public operation returns a Result: ok -> .value, else .error (ErrorView).
Methods block; the Tk layer runs them in a worker thread. Nothing here writes settings, logs or
identifiers; the only things written are libsync's own library changes and the files the user asked for.
"""
import math
import os
import shutil
import threading
import time

from . import _libsync  # noqa: F401
from libsync import check, fill, importer, keys, library, paths, request, state
from libsync.report import REPORT_NAME
from libsync import selection as selmod
from libsync import notices as notices_core
from libsync.errors import LibsyncError

from . import tree as treemod
from .changes_view import ChangeList, ChangeSet
from .chooser import Chooser
from .config import Config
from fetch import notices as notices_client
from fetch import launcher_update as launcher_update_client
from fetch.errors import Cancelled
from .errors_map import FetchUnavailable, describe_error
from . import selfupdate
from .strings import Translator


class Result(object):
    def __init__(self, value=None, error=None):
        self.value, self.error = value, error

    @property
    def ok(self):
        return self.error is None


class CancelToken(object):
    """The Cancel button's flag. The Tk thread sets it; workers poll it (calling the token returns True once set).
    A cancelled operation raises fetch.errors.Cancelled, which the model reports as the "stopped" screen."""

    def __init__(self):
        self._ev = threading.Event()

    def set(self):
        self._ev.set()

    def is_set(self):
        return self._ev.is_set()

    __call__ = is_set


class AskBroker(object):
    """Hands a question from the worker thread (the fetcher) to the Tk thread and waits for the answer. The Tk thread
    calls take() from its polling loop and answer() on the request. With nobody answering, the worker waits until
    cancel() turns true, and then the answer is No."""

    class Request(object):
        def __init__(self, kind, host):
            self.kind, self.host, self.value, self._event = kind, host, None, threading.Event()

        def answer(self, yes):
            self.value = bool(yes)
            self._event.set()

    def __init__(self):
        self._lock, self._pending = threading.Lock(), None

    def ask(self, kind, host, cancel=None, poll=0.05):
        req = self.Request(kind, host)
        with self._lock:
            self._pending = req
        while not req._event.wait(poll):
            if cancel is not None and cancel():
                req.answer(False)
        return bool(req.value)

    def take(self):
        """The waiting question, or None. Each question is handed out once."""
        with self._lock:
            req, self._pending = self._pending, None
        return req


class NullFetcher(object):
    """Default online fetcher until core/fetch/ exists. A real fetcher implements the same two methods:

    fetch_manifest(dest_dir, progress) -> pack_dir
        Fetch only the signed manifest + delegation (no store/) into dest_dir. The preview then reports
        the download size as `missing_bytes`.
    fetch_files(pack_dir, wanted, progress) -> None
        Download store/<hash> for the (full) hashes in `wanted` into pack_dir/store, resumable.
    `progress(done_bytes, total_bytes)` may be called from the worker thread; it may be None.
    When the user can cancel, the launcher also passes cancel=<callable returning True once asked to stop>
    to both methods (only then, so a fetcher without the keyword keeps working); raise
    fetch.errors.Cancelled when it fires. fetch_manifest's progress is then libsync-style (phase, done, total),
    with phase "tor" and done = bootstrap percent (total 100) while Tor connects.
    Raise errors_map.FetchFailed for connection problems.
    """

    def fetch_manifest(self, dest_dir, progress=None, cancel=None):
        raise FetchUnavailable("online fetcher not installed")

    def fetch_files(self, pack_dir, wanted, progress=None, cancel=None):
        raise FetchUnavailable("online fetcher not installed")


PACK_MARKER = "manifest.json"
SYSTEM_DEST = "System"             # the collection at this dest holds bridges.json; the user never needs to see it
SAMPLE_SHARE = 0.05                # the share of files a sample check reads in full (the core default; the texts say 5%)


def find_packs(folder, max_depth=2):
    """Where is the update inside a chosen USB/folder? Returns pack folders (those holding manifest.json),
    the chosen folder first, then subfolders to max_depth. A drive root with an 'Update' folder works."""
    found = []
    if not os.path.isdir(folder):
        return found
    base = folder.rstrip("\\/").count(os.sep)
    for dp, dns, fns in os.walk(folder):
        if PACK_MARKER in fns:
            found.append(dp)
            dns[:] = []                                   # do not descend into a pack's store/
            continue
        dns[:] = sorted(d for d in dns if not d.startswith(".") and d != "$RECYCLE.BIN"
                        and d != "System Volume Information"
                        and dp.rstrip("\\/").count(os.sep) - base + 1 < max_depth)
    return found


class PreviewView(object):
    def __init__(self, pv, t, online=False):
        self.need_bytes, self.free_bytes = pv.need_bytes, pv.free_bytes
        self.missing_bytes, self.shortfall, self.moved = pv.missing_bytes, pv.shortfall, pv.moved
        if online:                                        # nothing is in the pack yet; it must all be fetched
            self.fits = pv.fits_with_download
            self.shortfall = max(0, pv.need_bytes + pv.missing_bytes + pv.reserve - pv.free_bytes)
        else:
            self.fits = pv.fits
        self.nothing_to_do = not (pv.need_bytes or pv.missing_bytes or pv.moved)
        L = []
        if online and pv.missing_bytes:
            key = "online.preview.dl" if pv.need_bytes else "online.preview.dl_only"
            L.append(t(key, dl=t.size(pv.missing_bytes), need=t.size(pv.need_bytes), free=t.size(pv.free_bytes)))
        elif self.nothing_to_do:
            L.append(t("online.uptodate" if online else "import.preview.nothing"))
        else:
            L.append(t("import.preview.add", need=t.size(pv.need_bytes), free=t.size(pv.free_bytes)))
        if not online and pv.missing_bytes:
            L.append(t("import.preview.missing", n=t.size(pv.missing_bytes)))
        if pv.moved:
            L.append(t("import.preview.moved", n=pv.moved))
        if not self.nothing_to_do:
            if self.fits:
                L.append(t("import.preview.fits"))
            else:
                L.append(t("import.preview.nofit", short=t.size(self.shortfall)))
                L.append(t("import.preview.nofit.help"))
        self.lines = L
        self.can_import = self.fits and not self.nothing_to_do
        self.offer_free_up = not self.fits


class ImportView(object):
    def __init__(self, r, t, partial=False, lib=None):
        """lib: the library folder, so the change report (_Removed/WHAT CHANGED.txt) can be found; report_path is None
        when there is no lib, this import wrote no report (r.report_written), or the file is gone."""
        self.result, self.partial = r, partial
        L = [t("import.partial" if partial else "import.done")]
        sm0 = getattr(r, "summary", None)
        for n, key in ((r.added, "import.done.added"), (r.moved, "import.done.moved"),
                       (len(sm0.retired) if sm0 is not None else r.retired, "import.done.retired"),
                       (len(r.missing), "import.partial.missing" if partial else "import.done.missing"),
                       (r.skipped_removed, "import.done.skipped"), (len(r.damaged), "import.done.damaged")):
            if n:
                L.append(t(key, n=n))
        if r.deferred:
            L.append(t("import.done.deferred", names=", ".join(sorted(r.deferred))))
        sm = getattr(r, "summary", None)                  # what the update did with changed, kept and removed files
        self.summary = sm
        self.moved = list(sm.moved) if sm is not None else []
        if sm is not None:
            for n, key in ((len(sm.replaced), "import.done.replaced"), (len(sm.updated), "import.done.updated"),
                           (len(sm.refused), "import.done.refused"), (len(sm.kept), "import.done.kept"),
                           (len(sm.deleted), "import.done.deleted")):
                if n:
                    L.append(t(key, n=n))
        self.report_path = None
        if lib and getattr(r, "report_written", False):      # only when this import wrote a section
            path = os.path.join(lib, paths.REMOVED, REPORT_NAME)
            if os.path.isfile(path):
                self.report_path = path
                L.append(t("report.where"))
        if not r.adopted_manifest:
            L.append(t("import.done.older"))
        self.lines = L


class FillPreviewView(object):
    def __init__(self, pv, t):
        self.send_bytes, self.free_bytes, self.shortfall, self.report = pv.send_bytes, pv.free_bytes, pv.shortfall, pv.report
        if not pv.files:
            self.lines, self.can_make = [t("share.nothing")], False
        else:
            self.lines = [t("share.preview", size=t.size(pv.send_bytes), free=t.size(pv.free_bytes))]
            self.can_make = pv.fits
            self.lines.append(t("share.preview.fits") if pv.fits else t("share.preview.nofit", short=t.size(pv.shortfall)))


class FillView(object):
    def __init__(self, report, titles, t):
        self.report, self.lines = report, []
        sent = 0
        for cid, r in sorted(report.items()):
            sent += r["sent"]
            if r["status"] == "complete" and r["needed"] == 0:
                continue                                  # friend already had it all
            why = ", ".join(t("share.reason." + x) for x in r["reasons"] if t("share.reason." + x) != "share.reason." + x)
            line = t("share.line", title=titles.get(cid, cid), status=t("share.status." + r["status"]))
            self.lines.append(line + (" (%s)" % why if why else ""))
        self.sent_any = sent > 0
        self.lines.insert(0, t("share.done") if self.sent_any else t("share.nothing"))


class Launcher(object):
    def __init__(self, config=None, lang="en", fetcher=None, free_bytes=None, now=None):
        self.config = config or Config()
        self.t = Translator(lang)
        self.fetcher = fetcher or NullFetcher()
        self._free, self._now, self._anchors = free_bytes, now, None
        self.broker = AskBroker()                  # questions the fetcher asks the user (clearnet backup servers)
        self.self_update_outcome = None            # set by __main__: what the start-up step of a program update did
        self.restart_requested = False             # the screen's "Restart now": __main__ starts the program again

    # -- plumbing ---------------------------------------------------------------------------------
    def set_language(self, lang):
        self.t = Translator(lang)

    @property
    def lang(self):
        return self.t.lang

    def _kw(self):
        kw = {}
        if self._free is not None:
            kw["free_bytes"] = self._free
        if self._now is not None:
            kw["now"] = self._now
        return kw

    _PROGRESS_PHASES = ("verify", "stage", "apply", "copy", "download", "check", "check.files", "tor", "wait")

    def progress_view(self, phase, done, total):
        """(fraction 0..1 or None for 'unknown', text) for a libsync/fetcher progress event."""
        key = "progress." + phase
        if phase not in self._PROGRESS_PHASES:
            return None, self.t("common.working")
        known = bool(total) and total > 0
        frac = min(1.0, max(0.0, done / float(total))) if known else None
        if phase == "tor":                                 # done = Tor's bootstrap percent, total 100
            return frac, self.t(key, pct=int(min(100, max(0, done))))
        if phase == "wait":                                # done = seconds of this pause still to go (slow mode)
            return None, self.t(key, s=int(math.ceil(max(0, done))))
        if phase == "apply":
            return frac, self.t(key)
        if phase == "check.files":                         # a quick check counts files, not bytes
            return frac, self.t(key, done=int(done), total=int(total))
        if not known:
            return None, self.t("common.working")
        return frac, self.t(key, done=self.t.size(min(done, total)), total=self.t.size(total))

    def _reporter(self, progress, bytes_phases=True, cancel=None):
        """Wrap a UI callback f(fraction, text) into a libsync callback (phase, done, total).
        A broken UI callback must never break a write, so its errors are swallowed. cancel (a callable):
        when it returns True the callback raises Cancelled, which libsync treats as "stop, change nothing";
        that check is outside the swallowing, and runs even without a UI callback."""
        if progress is None and cancel is None:
            return None

        def cb(phase, done, total):
            if cancel is not None and cancel():
                raise Cancelled()
            if progress is None:
                return
            phase = phase.replace("import-", "")
            try:
                f, text = self.progress_view(phase, done, total)
                progress(f, text)
            except Exception:
                pass
        return cb

    def _guard(self, fn, *a):
        try:
            return Result(value=fn(*a))
        except Exception as e:                            # anything: the user never sees a traceback
            return Result(error=describe_error(e, self.t))

    def anchors(self):
        if self._anchors is None:
            self._anchors = keys.TrustAnchors.load(self.config.trust_path)
        return self._anchors

    def _ensure_library(self):
        if not os.path.isdir(self.config.library):
            os.makedirs(self.config.library)              # first run on a blank drive

    def free_space(self):
        if self._free is not None:
            return self._free(self.config.library) if callable(self._free) else self._free
        probe = self.config.library
        while probe and not os.path.isdir(probe):
            parent = os.path.dirname(probe)
            if parent == probe:
                break
            probe = parent
        return shutil.disk_usage(probe).free

    # -- home -------------------------------------------------------------------------------------
    def home_info(self):
        return self._guard(lambda: {"free": self.free_space(), "has_library": bool(self._status_raw()),
                                    "free_text": self.t("home.free", free=self.t.size(self.free_space()))})

    # -- button 2: import from USB/folder -----------------------------------------------------------
    def preview_import(self, pack_dir):
        def go():
            self._ensure_library()
            pv = importer.preview_pack(self.config.library, pack_dir, self.anchors(), **self._kw())
            return PreviewView(pv, self.t)
        return self._guard(go)

    def run_import(self, pack_dir, progress=None, accept_updates=None, delete_removed=None):
        """Progress(fraction|None, text) is called from the worker thread. accept_updates / delete_removed: the choices
        from the Updates and Removed screens (see review_changes); None: as before."""
        def go():
            self._ensure_library()
            return ImportView(importer.import_pack(self.config.library, pack_dir, self.anchors(),
                                                   progress=self._reporter(progress),
                                                   accept_updates=accept_updates, delete_removed=delete_removed or (),
                                                   lang=self.lang, **self._kw()), self.t, lib=self.config.library)
        return self._guard(go)

    # -- the change screens: updates, removed, moved ----------------------------------
    def review_changes(self, pack_dir, selection=None):
        """Result(ChangeSet): what applying this pack (a manifest-only folder is enough, e.g. the online preview's) would
        change on the drive. Changes nothing. Show cs.updates (ticked: replace) and cs.removed (ticked: delete) when
        cs.needs_review, then apply with cs.accept_updates() and cs.delete_removed()."""
        def go():
            self._ensure_library()
            ch = importer.changes(self.config.library, pack_dir, self.anchors(), selection=selection,
                                  **self._now_kw())
            return ChangeSet(ch, self.t, hide=self._system_ids())
        return self._guard(go)

    def check_choices(self, pack_dir, selection, cs, online=True):
        """Result(PreviewView) of applying with the screens' choices: whether it still fits (refused updates download
        nothing, so unticking some can make it fit)."""
        def go():
            pv = importer.preview_pack(self.config.library, pack_dir, self.anchors(), selection=selection,
                                       accept_updates=cs.accept_updates(), delete_removed=cs.delete_removed(),
                                       consume=online and self._fetcher_flag("consume"), **self._kw())
            return PreviewView(pv, self.t, online=online)
        return self._guard(go)

    def delete_removed_text(self, cs):
        """(title, body, yes label) of the confirmation before ticked files are moved to _Removed/, or None when
        nothing is ticked (deleting always asks)."""
        n = len(cs.removed.ticked())
        if not n:
            return None
        return (self.t("changes.delete.title"),
                self.t("changes.delete.body", n=n, size=self.t.size(cs.removed.ticked_bytes())),
                self.t("changes.delete.yes"))

    def moved_list(self, view):
        """The read-only list behind 'Show what moved' for an ImportView (what the finished update moved)."""
        items = [{"path": m["dst"], "src": m["src"], "size": 0} for m in view.moved]
        return ChangeList("moved", items, self.t)

    def report_text(self, path):
        """The change report's text for its window; '' when it cannot be read (the window is then empty)."""
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return ""

    # -- help -------------------------------------------------------------------------------
    HELP_TOPICS = ("update", "chooser", "changes", "check", "privacy", "program")

    def help_pages(self):
        """[(topic key, title, text)] for the in-app Help screen, in the chosen language."""
        pct = int(round(SAMPLE_SHARE * 100))
        return [(k, self.t("help.topic." + k), self.t("help.text." + k, pct=pct)) for k in self.HELP_TOPICS]

    # -- button 1: online update (fetcher is injectable) ----------------------------------------------
    def _fetcher_flag(self, name):
        return bool(getattr(self.fetcher, name, False))

    def _close_fetcher(self):
        close = getattr(self.fetcher, "close", None)
        if close:
            close()

    def _drop_fetch_dir(self, failed=False):
        """Remove the online scratch folder; after a failure a resumable fetcher keeps it for the next run."""
        if not (failed and self._fetcher_flag("resumable")):
            shutil.rmtree(self.config.fetch_dir, ignore_errors=True)

    def clearnet_text(self, kind, host):
        """(title, [body lines], yes label, no label) of the warning shown before a clearnet backup server is used. It
        names exactly who can see what for that kind."""
        body = self.t("clearnet.ask." + kind, host=host)
        return self.t("clearnet.title"), body.split("\n"), self.t("clearnet.yes"), self.t("clearnet.no")

    def _wire_clearnet(self, cancel):
        if self._fetcher_flag("clearnet_capable"):
            self.fetcher.ask_clearnet = lambda kind, host: self.broker.ask(kind, host, cancel)

    def _endpoint_lines(self, plan):
        """Plain notes under the preview: a refused or conflicting server list, and a backup server in use (with the
        slow-mode flag, because slow mode is made for the main hidden server)."""
        if not self._fetcher_flag("clearnet_capable"):
            return
        for code, _detail in getattr(self.fetcher, "endpoint_notes", []):
            if code in ("refused", "conflict"):
                plan.view.lines.append(self.t("online.endpoints." + code))
        if self.fetcher.on_backup:
            where = self.t("endpoint.where." + str(self.fetcher.backup_kind))
            plan.view.lines.append(self.t("online.backup.note", where=where))
            plan.backup = True
            if self._fetcher_flag("slow_capable"):
                plan.view.lines.append(self.t("online.backup.slow"))

    def online_preview(self, progress=None, cancel=None):
        """Fetch only the signed manifest, then preview the download. Returns Result(OnlinePlan).
        cancel: callable, True once the user asked to stop (also while Tor connects); nothing is imported."""
        def go():
            self._ensure_library()
            dest = self.config.fetch_dir
            if not self._fetcher_flag("resumable"):
                shutil.rmtree(dest, ignore_errors=True)
            os.makedirs(dest, exist_ok=True)
            try:
                kw = {"cancel": cancel} if cancel is not None else {}
                self._wire_clearnet(cancel)
                pack = self.fetcher.fetch_manifest(dest, self._reporter(progress), **kw)
                pv = importer.preview_pack(self.config.library, pack, self.anchors(),
                                           consume=self._fetcher_flag("consume"), **self._kw())
            except Exception:
                self._close_fetcher()
                self._drop_fetch_dir(failed=True)
                try:
                    os.rmdir(dest)                        # only if nothing resumable is in it
                except OSError:
                    pass
                raise
            plan = OnlinePlan(pack, PreviewView(pv, self.t, online=True), pv)
            n_size_lines = len(plan.view.lines)
            self._offer_modes(plan, pv)
            self._endpoint_lines(plan)
            self._time_lines(plan)
            plan.extra_lines = plan.view.lines[n_size_lines:]      # the notes without the everything-size line
            self._catalogue_inputs(plan)
            plan.notice = self._notice(getattr(self.fetcher, "notice_files", None))
            return plan
        return self._guard(go)

    # -- the chooser: what to download, tick by tick -------------------------------
    def _freeze_old_drive(self, plan):
        """a drive with files but no recorded selection (adopted or imported before the chooser) plans as
        'everything' in the core, so before the chooser offers its first update the selection is frozen to exactly what
        the drive holds now (and every collection it has been offered). Nothing new then arrives on its own; the New
        collections show up in the chooser to be ticked. A blank drive (no installed list of files) is left alone: it
        starts from the publisher's defaults. online_apply without a selection still means 'everything'; the screens
        always go through the chooser."""
        lib = self.config.library
        if plan.recorded is None and self._manifest() is not None:
            plan.recorded = selmod.freeze_current(lib)
            plan.selection = plan.recorded

    def _catalogue_inputs(self, plan):
        """What the chooser needs, taken from the fetched list of files: the list itself and the starting ticks."""
        lib = self.config.library
        try:
            pp = importer.plan_pack(lib, plan.pack_dir, self.anchors(), **self._now_kw())
        except Exception:                          # the chooser is optional: the plain preview still works
            return
        plan.manifest = pp.manifest
        sel = selmod.load_selection(lib)
        plan.recorded = sel
        plan.selection = sel if sel is not None else selmod.default_selection(pp.manifest)

    def catalogue_view(self, plan, selection=None):
        """The chooser for an online plan: a Chooser (lazy tree, ticks, search, file-type filter, fit bar), or None when
        the plan has no list of files. Builds one line per collection and nothing below. selection: start from
        these ticks instead of the drive's (or the publisher's defaults on a blank drive)."""
        if plan.manifest is None:
            return None
        lib = self.config.library
        st = state.load_state(lib)
        man = plan.manifest
        self._freeze_old_drive(plan)
        hide = set(cid for cid, c in man["collections"].items() if str(c.get("dest", "")).strip("/") == SYSTEM_DEST)
        return Chooser(man, selection or plan.selection, state.live_entries(lib, st), st["removed"], self.t, self.lang,
                       free=self.free_space(), hide=hide, recorded=plan.recorded)

    # -- notices: plain text from the signed System/notices.json; nothing here opens or runs anything ----
    def _clock(self):
        return time.time() if self._now is None else self._now

    def _when(self, then):
        """'today', 'yesterday' or '3 days ago' for a unix time, by calendar day (UTC), from this computer's clock."""
        days = max(0, (notices_core.today(self._clock()) - notices_core.today(then)).days)
        if days == 0:
            return self.t("when.today")
        return self.t("when.yesterday") if days == 1 else self.t("when.days", n=days)

    def _time_lines(self, plan):
        """'Last checked' and how old the drive's own list of files is, from local data only. Read first, then this
        check is recorded, so the screen shows the check before this one."""
        lib = self.config.library
        last = notices_client.last_check(lib)
        plan.view.lines.append(self.t("online.lastcheck", when=self._when(last)) if last is not None
                               else self.t("online.lastcheck.never"))
        have = notices_client.manifest_installed_at(lib)
        plan.view.lines.append(self.t("online.listage", when=self._when(have)) if have is not None
                               else self.t("online.listage.none"))
        notices_client.write_last_check(lib, self._clock())

    def _notice(self, fetched=None):
        try:
            shown = notices_client.choose(self.config.library, self.anchors(), now=self._clock(), lang=self.lang,
                                          fetched=fetched)
        except Exception:                      # a notice must never stop anything
            return None
        return NoticeView(shown, self.t) if shown is not None else None

    def pending_notice(self):
        """The notice in the drive's library that was not shown yet (after an import, or when there is no network), or
        None. Plain text; reads only the drive."""
        return self._notice(None)

    def notice_seen(self, notice):
        """The user pressed Got it: remember the id in the library's records (the only place it is kept)."""
        if notice is not None:
            notices_core.mark_seen(self.config.library, notice.id)

    def _offer_modes(self, plan, pv):
        """A fetcher that can do slow mode (slow_capable) lets the user pick Normal or Slow for this update; the
        default is the drive's online.json mode. The preview gets one line saying slow takes longer, with the estimate
        from the mode's average rate (pauses included, transfer time not)."""
        if not self._fetcher_flag("slow_capable"):
            return
        plan.can_choose_mode = True
        plan.mode = getattr(self.fetcher, "default_mode", "fast")
        rate = self.fetcher.slow_rate()
        if pv.missing_bytes and rate > 0:
            plan.slow_text = self.t("online.slow.note", time=duration_text(pv.missing_bytes / float(rate)))
            plan.view.lines.append(plan.slow_text)

    def online_apply(self, plan, progress=None, cancel=None, mode=None, selection=None, accept_updates=None,
                     delete_removed=None):
        """Mode: "fast" or "slow" for this update (None: the plan's default). Ignored by a fetcher without modes.
        selection: the chooser's selection. It is saved on the drive first (so a download that stops half way and is
        resumed later keeps the choices), then the download and the import use it. None: as before (the drive's own).
        accept_updates, delete_removed: the Updates and Removed screens' choices (ChangeSet.accept_updates() and
        .delete_removed()); a refused update downloads nothing. None: the old rule, nothing deleted."""
        def go():
            self._ensure_library()
            failed = True
            try:
                set_choices = getattr(self.fetcher, "set_choices", None)
                if set_choices is not None:
                    set_choices(accept_updates, delete_removed or ())
                if selection is not None or accept_updates is not None or delete_removed:
                    if selection is not None:
                        selmod.save_selection(self.config.library, selection)
                    pp = importer.plan_pack(self.config.library, plan.pack_dir, self.anchors(),
                                            accept_updates=accept_updates, delete_removed=delete_removed or (),
                                            **self._now_kw())
                    plan.wanted_hint = [h for h, _s in pp.missing]
                rep = self._reporter(progress)
                try:
                    kw = {"cancel": cancel} if cancel is not None else {}
                    self._wire_clearnet(cancel)
                    if self._fetcher_flag("slow_capable"):
                        self.fetcher.set_mode(mode or plan.mode)
                        if rep:
                            kw["waiting"] = lambda left, total: rep("wait", left, total)
                    self.fetcher.fetch_files(plan.pack_dir, plan.wanted_hint,
                                             (lambda d, t: rep("download", d, t)) if rep else None, **kw)
                except Exception as e:
                    salvage = getattr(self.fetcher, "salvage", None)
                    got = salvage(e, rep) if salvage else None
                    if got is None:
                        raise
                    # failed stays True: keep for resume
                    return ImportView(got, self.t, partial=True, lib=self.config.library)
                if cancel is not None and cancel():                # last chance to stop before anything is imported
                    raise Cancelled()
                out = ImportView(importer.import_pack(self.config.library, plan.pack_dir, self.anchors(),
                                                      progress=rep, consume=self._fetcher_flag("consume"),
                                                      selection=selection, accept_updates=accept_updates,
                                                      delete_removed=delete_removed or (), lang=self.lang,
                                                      **self._kw()), self.t, lib=self.config.library)
                failed = False
                return out
            finally:
                self._close_fetcher()
                self._drop_fetch_dir(failed=failed)
        return self._guard(go)

    # -- program update: ask first, stage, tell the user to restart -----
    def startup_note(self):
        """(title, text, detail) the screen shows once at start-up when a program update was rolled back or could not be
        put in place, or None. The English reason is kept out of the Spanish text and goes to `detail` (More details)."""
        out, self.self_update_outcome = self.self_update_outcome, None
        if out is None or out.kind is None:
            return None
        shown = selfupdate.Outcome(out.kind, out.restart, out.version, out.reason if self.lang == "en" else "")
        text = selfupdate.outcome_text(shown, self.lang)
        if text is None:
            return None
        return self.t("selfupdate.outcome.title"), text, out.reason or ""

    def restart_text(self, again=False):
        """(title, body, restart-now label, later label) of the note after a program update was downloaded."""
        return (self.t("selfupdate.restart.title"), self.t("selfupdate.restart.again" if again else "selfupdate.restart.body"),
                self.t("selfupdate.restart.now"), self.t("selfupdate.restart.later"))

    def self_update_labels(self):
        return self.t("selfupdate.yes"), self.t("selfupdate.no")

    def self_update_possible(self):
        """True when the update check left a connected core fetcher (so a program release can be looked for), or a
        downloaded update is waiting for its restart. Fakes and the stub fetcher: False, the step is skipped."""
        return getattr(self.fetcher, "fetcher", None) is not None or selfupdate.waiting_restart(self.config.app_dir)

    def self_update(self, progress=None, cancel=None):
        """After the update check has fetched the signed list (the fetcher is still connected): look for a newer
        program release and, ONLY IF the user says yes to the question, download it into the staging folder (the
        swap happens at the next start). Returns Result(SelfUpdateView). The question goes to the Tk thread through
        the AskBroker (kind "selfupdate", host = (title, body)); nobody answering, or Cancel, means No. A refused
        release is an error with a plain message (nothing was changed)."""
        def go():
            view = SelfUpdateView()
            app = self.config.app_dir
            core = getattr(self.fetcher, "fetcher", None)       # the core Fetcher, once fetch_manifest has run
            if selfupdate.waiting_restart(app):
                view.waiting = True                             # one is downloaded already: say so, offer nothing new
                return view
            if core is None:
                return view
            if cancel is not None:
                core.cancel = cancel
            if progress:
                progress(None, self.t("selfupdate.checking"))

            def ask(title, body):
                view.asked = True
                yes = self.broker.ask("selfupdate", (title, body), cancel)
                if yes and progress:
                    progress(None, self.t("selfupdate.staging"))
                return yes
            free = self.free_space() if self._free is not None else None
            offer = selfupdate.run_update(app, self.config.library, self.anchors(), core, ask, lang=self.lang,
                                          now=self._clock(), free_bytes=free)
            view.staged = offer is not None
            view.version = offer.version if offer is not None else None
            return view
        return self._guard(go)

    def online_cancel(self, plan=None):
        self._close_fetcher()
        shutil.rmtree(self.config.fetch_dir, ignore_errors=True)

    # -- button 3: pack for a friend ---------------------------------------------------------------
    def preview_fill(self, request_file, out_dir, **kw):
        """Size of the pack and whether it fits where it will be written. Writes nothing."""
        def go():
            self._ensure_library()
            pv = fill.preview_fill(self.config.library, request_file, self.anchors(), out_dir=out_dir,
                                   **dict(self._kw(), **kw))
            return FillPreviewView(pv, self.t)
        return self._guard(go)

    def make_pack(self, request_file, out_dir, progress=None, **kw):
        def go():
            self._ensure_library()
            report = fill.fill_pack(self.config.library, request_file, out_dir, self.anchors(),
                                    progress=self._reporter(progress), **dict(self._kw(), **kw))
            titles = dict((cid, treemod.pick_title(c["title"], self.lang))
                          for cid, c in self._status_raw().items())
            return FillView(report, titles, self.t)
        return self._guard(go)

    def make_request(self, out_file, max_gb=0, types=(), langs=(), collections=()):
        def go():
            self._ensure_library()
            system = self._system_ids()
            cols = [c for c in collections if c not in system]
            if system and (types or langs or cols):           # the user cannot pick System; it always rides along
                cols += sorted(system)
            request.write_request(self.config.library, out_file, types=list(types), langs=list(langs),
                                  collections=cols, max_bytes=int(float(max_gb) * 1e9))
            return out_file
        return self._guard(go)

    def _now_kw(self):
        return {"now": self._now} if self._now is not None else {}

    # -- library browser ---------------------------------------------------------------------------
    def _status_raw(self):
        if not os.path.isdir(self.config.library):
            return {}
        status = library.library_status(self.config.library)
        kept = self._kept_files()
        if kept:
            status[treemod.KEPT_ID] = {
                "title": self.t("lib.kept.title"), "type": treemod.KEPT, "lang": self.lang, "atomic": False,
                "total_bytes": sum(f["size"] for f in kept), "removed_bytes": 0,
                "have_bytes": sum(f["size"] for f in kept), "files": kept}
        return status

    def _manifest(self):
        try:
            return library._local_manifest(self.config.library)
        except Exception:
            return None

    def _system_ids(self):
        """Collections kept out of the user-facing lists: the one whose dest is System (bridges.json).
        Only a display choice: verify, repair, import, fill packs and the bridge loader still see it."""
        man = self._manifest()
        return set(cid for cid, c in (man["collections"] if man else {}).items()
                   if str(c.get("dest", "")).strip("/") == SYSTEM_DEST)

    def _kept_files(self):
        """Files a partial update kept although the new manifest dropped them: still on the drive and
        recorded as managed, but not in the manifest, so library_status() does not list them."""
        lib = self.config.library
        man = self._manifest()
        if not man:
            return []
        in_manifest = set(e["path"] for e in man["files"])
        hidden = self._system_ids()
        st = state.load_state(lib)
        out = []
        for p, e in sorted(state.live_entries(lib, st).items()):
            if p in in_manifest or e[2] in hidden or p.split("/")[0] == SYSTEM_DEST:
                continue
            out.append({"path": p, "size": e[1], "status": treemod.KEPT,
                        "atomic": bool(man["collections"].get(e[2], {}).get("atomic"))})
        return out

    def status(self):
        return self._guard(self._status_raw)

    def browse(self):
        """Result(list of top-level Nodes)."""
        return self._guard(lambda: treemod.build_tree(self._status_raw(), self.lang, hide=self._system_ids()))

    def collection_totals(self, node):
        return self.t("lib.totals", have=self.t.size(node.have_bytes), total=self.t.size(node.total_bytes),
                      removed=self.t.size(node.removed_bytes))

    def plan_remove(self, nodes):
        """The tree's RemovePlan, with its byte count taken from library.estimate_freed (what really goes,
        other copies of the same contents included). Falls back to the tree's number if it cannot be read."""
        plan = treemod.plan_remove(nodes)
        if not plan.empty:
            plan.bytes = self._true_freed(plan)
        return plan

    def plan_restore(self, nodes):
        return treemod.plan_restore(nodes)

    def status_label(self, status):
        return self.t("lib.status." + status)

    def type_label(self, ctype):
        return self.t("lib.type." + ctype)

    def _true_freed(self, plan):
        """What removing really frees (other copies of the same content go too); falls back to the plan's
        own number if the library cannot be read."""
        try:
            return library.estimate_freed(self.config.library, plan.files, plan.collections)
        except Exception:
            return plan.bytes

    def confirm_remove_text(self, plan):
        """(title, body) for the confirmation box. Frees space immediately; restorable from a later update."""
        n = len(plan.files)
        size = self.t.size(self._true_freed(plan))
        body = (self.t("lib.remove.body", size=size) if n <= 1 and not plan.collections
                else self.t("lib.remove.body.n", n=n or len(plan.collections), size=size))
        return self.t("lib.remove.title"), body

    def confirm_restore_text(self):
        return self.t("lib.restore.title"), self.t("lib.restore.body")

    def apply_remove(self, plan):
        """Executes a RemovePlan the user has confirmed. Result(bytes freed)."""
        def go():
            freed = 0
            lib = self.config.library
            for cid in plan.collections:
                freed += library.remove_collection(lib, cid)
            if plan.files:
                freed += library.remove_files(lib, plan.files)
            return freed
        return self._guard(go)

    def apply_restore(self, plan):
        def go():
            lib = self.config.library
            for cid in plan.collections:
                library.restore_collection(lib, cid)
            if plan.files:
                library.restore_files(lib, plan.files)
        return self._guard(go)

    # -- free up space (suggest only; the user ticks and confirms) ---------------------------------------
    def free_up_suggestions(self, shortfall=0):
        return self._guard(lambda: treemod.free_up_suggestions(self._status_raw(), self.lang, shortfall,
                                                               hide=self._system_ids()))

    def confirm_free_up_text(self, items):
        total = sum(i.bytes for i in items)
        return self.t("lib.remove.title"), self.t("free.confirm.body", n=len(items), size=self.t.size(total))

    def apply_free_up(self, items):
        """Items: the FreeUpItems the user ticked AND confirmed. Never call this without that confirmation."""
        plan = treemod.RemovePlan()
        plan.collections = sorted(i.collection for i in items if i.collection != treemod.KEPT_ID)
        plan.files = sorted(f for i in items if i.collection == treemod.KEPT_ID for f in i.files)
        return self.apply_remove(plan)

    # -- check my drive (on demand only: it hashes every file) -----------------------------------------
    def check_options(self):
        """The mode picker: a CheckOptions with the options to offer, each with its plain sentence on what it
        proves and does not prove. 'Continue the full check' is offered only when an earlier full check left a record."""
        def go():
            n = 0
            if os.path.isdir(self.config.library):
                n = len(check._load_record(self.config.library))
            return CheckOptions(self.t, n)
        return self._guard(go)

    def check_drive(self, progress=None, cancel=None, mode="full", resume=False, fresh=False):
        """Result(CheckView). Read-only (apart from the record of what a resumable check proved). Never call this
        automatically. cancel: callable, True once the user asked to stop; the result is then the "stopped" error and
        nothing has changed.
        mode: quick | sample | full (the picker's options give these; the default here stays full). resume: a full
        check that records what it proves and skips what an earlier one proved. fresh: forget that record first (a new
        full check that can be continued later)."""
        def go():
            if not os.path.isdir(self.config.library):
                return CheckView(None, self.t, 0)
            lib = self.config.library
            rep = self._reporter(progress, cancel=cancel)
            if mode == "quick" and rep is not None:
                inner = rep
                rep = lambda phase, done, total: inner("check.files" if phase == "check" else phase, done, total)
            if fresh:
                try:
                    os.remove(state.meta_path(lib, check.RECORD))
                except OSError:
                    pass
            report = check.verify_library(lib, self.anchors(), progress=rep, mode=mode, sample=SAMPLE_SHARE,
                                          resume=resume)
            return CheckView(report, self.t, self.free_space())
        return self._guard(go)

    def confirm_repair_text(self, view):
        """(title, body) for the confirmation box, with the free-space note."""
        r = view.report
        body = self.t("check.fix.body", kept=self.t.size(r.damaged_bytes), need=self.t.size(r.resupply_bytes),
                      free=self.t.size(view.free))
        if r.resupply_bytes > view.free:
            body += " " + self.t("check.fix.nospace", short=self.t.size(r.resupply_bytes - view.free))
        return self.t("check.fix.title"), body

    def repair_drive(self, view):
        """Executes the repair the user confirmed. Result(list of lines)."""
        def go():
            res = check.repair_library(self.config.library, view.report)
            lines = [self.t("check.fixed")]
            if res.skipped:
                lines.append(self.t("check.fixed.skipped", n=len(res.skipped)))
            return lines
        return self._guard(go)


class CheckView(object):
    def __init__(self, report, t, free):
        self.report, self.free = report, free
        if report is None:
            self.lines, self.can_repair = [t("check.nolib")], False
            return
        self.can_repair = not report.clean
        self.mode, self.proven = report.mode, report.proven
        if report.clean:
            if report.mode == "quick":
                self.lines = [t("check.clean.quick", n=report.ok)]
            elif report.mode == "sample":
                self.lines = [t("check.clean.sample", n=report.ok, read=report.hashed_files)]
            else:
                self.lines = [t("check.clean", n=report.ok)]
        else:
            self.lines = [t("check.problems", bad=len(report.damaged), gone=len(report.missing),
                            n=report.checked_files + len(report.missing))]
            if not report.proven:
                self.lines.append(t("check.notproven"))
        if report.skipped_verified:
            self.lines.append(t("check.skipped", n=report.skipped_verified))
        if report.extra:
            self.lines.append(t("check.extra", n=len(report.extra)))


class CheckOption(object):
    """One line of the check picker: key (quick | sample | full | resume), how to run it, and what it says."""

    def __init__(self, key, label, says, mode, resume, fresh):
        self.key, self.label, self.says = key, label, says
        self.mode, self.resume, self.fresh = mode, resume, fresh


class CheckOptions(object):
    """The picker's options. Quick is the preselected one (the CLI default too). `resume` is present only when
    .library/check-state.json holds proved files; `recorded` is how many."""

    def __init__(self, t, recorded):
        self.recorded, self.default = recorded, "quick"
        pct = int(round(SAMPLE_SHARE * 100))
        self.options = [
            CheckOption("quick", t("check.mode.quick"), t("check.mode.quick.says"), "quick", False, False),
            CheckOption("sample", t("check.mode.sample"), t("check.mode.sample.says", pct=pct), "sample", False, False),
            # a full check from the top also records what it proves, so a stopped one can be continued
            CheckOption("full", t("check.mode.full"), t("check.mode.full.says"), "full", True, True)]
        if recorded:
            self.options.append(CheckOption("resume", t("check.mode.resume"), t("check.mode.resume.says", n=recorded),
                                            "full", True, False))

    def get(self, key):
        for o in self.options:
            if o.key == key:
                return o
        raise KeyError(key)


def duration_text(seconds):
    """'12 min' or '3 h 05 min' (the same in both languages; at least a minute)."""
    mins = max(1, int(round(seconds / 60.0)))
    return "%d min" % mins if mins < 60 else "%d h %02d min" % (mins // 60, mins % 60)


class NoticeView(object):
    """A notice as the screen shows it: strings only (the title first, then the date line, a blank line, the text)."""

    def __init__(self, shown, t):
        self.id, self.date, self.title, self.text = shown.id, shown.date, shown.title, shown.text
        self.lines = [self.title, t("notice.date", date=self.date), ""] + self.text.split("\n")


class SelfUpdateView(object):
    """What the program-update step did: asked (the user was put the question), staged (downloaded, waits for the next
    start), waiting (one was already downloaded earlier), version."""

    def __init__(self):
        self.asked = self.staged = self.waiting = False
        self.version = None


class OnlinePlan(object):
    def __init__(self, pack_dir, view, pv):
        self.pack_dir, self.view = pack_dir, view
        self.notice = None             # a NoticeView to show before the preview, or None
        self.mode, self.can_choose_mode, self.slow_text = "fast", False, ""   # see Launcher._offer_modes
        self.backup = False            # the update is coming from a backup server (see _endpoint_lines)
        self.wanted_hint = None        # None = "everything the pack's manifest needs"; see report
        self.manifest = None           # the list of files to choose from, or None
        self.selection = self.recorded = None   # the chooser's starting ticks; the selection saved on the drive
        self.extra_lines = []          # the preview's notes (last checked, servers, slow mode) without the size line
