"""Adapter: the launcher's two-step online flow (preview from the signed manifest, then download) on top of
core/fetch. Lives here, not in core/fetch, because it knows the launcher's portable layout and error screens.

    online.json    beside the exe:  {"onion": "<56 chars>.onion", "bridges": {"obfs4": [...], ...}}   (bridges optional)
    ClientAuth/    beside the exe:  the onion client-authorization key file(s), `*.auth_private`
    Tor/           beside the exe:  tor(.exe) and Tor/pluggable_transports/{lyrebird (also runs Snowflake since Tor 16), snowflake-client (older bundles)}(.exe)

Neither the onion address nor the client key is in the repo; the operator supplies them per drive/batch. With no
online.json (or no "onion" in it) make_fetcher() returns None and the launcher keeps its "not ready" message.
A configured drive that lacks the key or the Tor program gets a plain setup error, not a crash.

Not exercised against real Tor: the tests use the fetch_tests fakes (fake onion HTTP server and fake SOCKS proxy)
and a fake Tor manager.
"""
import functools
import json
import os
import re
import shutil
import time

from . import _libsync  # noqa: F401
from libsync import importer, keys
from libsync import notices as notices_core
from libsync.errors import LibsyncError
from libsync import endpoints as ep
from libsync.paths import META

from fetch import bridges as bridges_mod
from fetch import endpoints as endpoints_mod
from fetch import socks5
from fetch.downloader import DownloadMode, Fetcher, FilesFailed, FLOOR_RATE, SLOW, clamp_streams
from fetch.errors import Cancelled, NetworkError, TorError
from fetch.tor import TorManager

from .errors_map import FetchFailed, OnlineSettingsProblem, OnlineSetupProblem, SetupProblem

_ONION = re.compile(r"^[a-z2-7]{56}\.onion$")
TOR_DIRNAME = "Tor"
AUTH_DIRNAME = "ClientAuth"
SETTINGS_FILENAME = "online.json"


def _exe(name):
    return name + (".exe" if os.name == "nt" else "")


def tor_name():
    return _exe("tor")


def _find(path):
    """path if it is a file; else (not Windows) the same program on PATH (a system `tor`), else path."""
    if os.path.isfile(path) or os.name == "nt":
        return path
    return shutil.which(os.path.basename(path)) or path


TOR_RETRIES = 6      # consecutive failures that moved no byte before a file is given up on (waits 2, 4, 8, 16, 32, 45 s)
_DOWNLOAD_KEYS = ("mode", "custom")
_CUSTOM_KEYS = ("blocks_min", "blocks_max", "delay_min", "delay_max")


def download_settings(settings):
    """The "download" part of online.json -> (default mode "fast"|"slow", the DownloadMode that slow means here).

        "download": {"mode": "fast"}                     the default; also what an absent "download" means
        "download": {"mode": "slow"}                     the built-in slow preset: 16 blocks (32 MiB) per request, 5 to
                                                          15 s between requests, about 12 GB an hour (300 GB: about 25 h)
        "download": {"mode": "custom", "custom": {"blocks_min": 1, "blocks_max": 4, "delay_min": 2, "delay_max": 30}}
                                                          slow, with the operator's numbers for the whole batch (this
                                                          example is 1 to 4 blocks, 2 to 30 s: about 0.33 MB/s)

    "custom" values may also sit beside "fast" or "slow": they then define what Slow means on this drive. There is no
    per-chunk or circuit setting; any other key is refused. Raises OnlineSettingsProblem (plain text in the detail)."""
    d = (settings or {}).get("download")
    if d is None:
        return "fast", SLOW
    if not isinstance(d, dict):
        raise OnlineSettingsProblem("the download setting must be a group of settings")

    def no_circuit(keys, where):
        for k in keys:
            if "circuit" in str(k).lower():
                raise OnlineSettingsProblem("%s: a circuit setting is not available; the drive always keeps the "
                                            "network's own choice" % where)
    no_circuit(d, "download")
    for k in d:
        if k not in _DOWNLOAD_KEYS:
            raise OnlineSettingsProblem("download: the setting %r is not allowed (only mode and custom)" % k)
    mode = d.get("mode", "fast")
    if mode not in ("fast", "slow", "custom"):
        raise OnlineSettingsProblem("download: the mode %r is not one of fast, slow, custom" % (mode,))
    slow = SLOW
    c = d.get("custom")
    if c is not None or mode == "custom":
        if not isinstance(c, dict):
            raise OnlineSettingsProblem("download: mode custom needs the four custom values")
        no_circuit(c, "download custom")
        for k in c:
            if k not in _CUSTOM_KEYS:
                raise OnlineSettingsProblem("download custom: the setting %r is not allowed" % k)
        for k in _CUSTOM_KEYS:
            if k not in c:
                raise OnlineSettingsProblem("download custom: %s is missing" % k)
        try:
            slow = DownloadMode(*[c[k] for k in _CUSTOM_KEYS], name="custom")
        except ValueError as e:
            raise OnlineSettingsProblem("download custom: %s" % e)
    return ("fast" if mode == "fast" else "slow"), slow


def clearnet_setting(settings):
    """Online.json "clearnet": true or false, or absent (None: the build decides, see endpoints.clearnet_allowed).
    The Python 3.8 build keeps clearnet mirrors off unless the operator sets true here, knowing its TLS stack is old."""
    v = (settings or {}).get("clearnet")
    if v is not None and not isinstance(v, bool):
        raise OnlineSettingsProblem("clearnet must be true or false")
    return v


def load_settings(config):
    """Settings dict, or None when the drive has no online configuration. Raises OnlineSetupProblem if the file
    exists but cannot be read."""
    path = os.path.join(config.app_dir, SETTINGS_FILENAME)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "rb") as f:
            data = json.loads(f.read(1 << 20).decode("utf-8"))
        assert isinstance(data, dict)
    except Exception:
        raise OnlineSetupProblem("online.json is unreadable")
    onion = data.get("onion")
    if not isinstance(onion, str) or not onion.strip():
        return None
    out = dict(data)
    out["onion"] = onion.strip().lower()
    download_settings(out)                            # refuse a bad download setting now, with a plain message
    clearnet_setting(out)
    return out


def _no_tor(host, port):
    raise NetworkError("Tor is not available.")


class _BrokenFetcher(object):
    """Stands in when online.json exists but is unusable: the problem shows when the user presses Update."""

    def __init__(self, problem):
        self.problem = problem

    def fetch_manifest(self, dest, progress=None, cancel=None):
        raise self.problem

    def fetch_files(self, pack_dir, wanted, progress=None, cancel=None):
        raise self.problem


def make_fetcher(config, **kw):
    """The launcher's fetcher for this drive: CoreFetcher when configured, None when online is not set up."""
    try:
        settings = load_settings(config)
    except OnlineSetupProblem as e:
        return _BrokenFetcher(e)
    if settings is None:
        return None
    return CoreFetcher(config, settings, **kw)


class CoreFetcher(object):
    """Implements the launcher's fetcher interface (fetch_manifest, fetch_files) with core.fetch.Fetcher."""

    slow_capable = True   # the preview offers Normal or Slow; fetch_files takes `waiting=` and the model sets the mode
    resumable = True      # the launcher must keep .library/fetch after a failure so the next run resumes
    consume = True        # the launcher previews/imports with consume=True: downloads are linked, not copied

    streams_capable = True    # set_streams(n): parallel downloads in fast mode (the preview offers 1, 2 or 4)

    clearnet_capable = True   # a clearnet endpoint is used only after ask_clearnet(kind, host) -> True

    def __init__(self, config, settings, anchors=None, connect=None, tor_factory=None, now=None,
                 free_bytes=None, sleep=time.sleep, backoff=2.0, python_version=None, direct_connect=None, tls=None):
        self.config, self.settings, self._anchors = config, dict(settings), anchors
        self._injected_connect = connect
        self._connect = connect
        self.tor_factory = tor_factory or TorManager
        self.now, self.free_bytes, self.sleep, self.backoff = now, free_bytes, sleep, backoff
        self.fetcher_kwargs = {}
        self.clearnet = endpoints_mod.clearnet_allowed(python_version, clearnet_setting(self.settings))
        self.ask_clearnet = None                      # set by the launcher: ask_clearnet(kind, host) -> bool
        self._direct_connect, self._tls = direct_connect, tls
        self.endpoint_notes = []                      # [(code, English detail)]: "refused", "conflict"
        self.failed = []                              # hash prefixes the last fetch_files could not fetch (it raised FilesFailed)
        self.notice_files = {}                        # {path: bytes} the last preview fetched
        self.default_mode, self._slow = download_settings(self.settings)
        self.mode = self.default_mode                 # for this update; set_mode() changes it, never the settings
        self.streams = 1                              # likewise, per update (fast mode only; slow is always one)
        self.tor = None
        self.fetcher = None
        self.accept_updates, self.delete_removed = None, ()      # the Updates / Removed screens' choices

    def set_choices(self, accept_updates=None, delete_removed=()):
        """The user's choices on the Updates list (a set of paths to replace; None: the old rule) and the Removed list
        (a set of paths to delete). A refused update is not downloaded; a partial import honours both."""
        self.accept_updates, self.delete_removed = accept_updates, set(delete_removed or ())
        if self.fetcher is not None:
            self.fetcher.accept_updates, self.fetcher.delete_removed = self.accept_updates, self.delete_removed

    # -- download mode ------------------------------------------------------------------------------
    def set_mode(self, mode):
        if mode not in ("fast", "slow"):
            raise ValueError("unknown download mode")
        self.mode = mode
        if self.fetcher is not None:
            self.fetcher.mode = self._mode_obj()

    def set_streams(self, n):
        self.streams = clamp_streams(n)
        if self.fetcher is not None:
            self.fetcher.streams = self.streams

    def _stream_connect(self):
        """connect(host, port) maker for one worker, with its own SOCKS credentials (Tor: its own circuit); None when
        the connection is not Tor's SOCKS port (a test double): the workers then share the plain connect."""
        tor = self.tor
        if tor is None or self._injected_connect is not None:
            return None
        addr = tuple(tor.socks_address)
        return lambda auth: functools.partial(socks5.connect, addr, auth=auth)

    def _mode_obj(self):
        return self._slow if self.mode == "slow" else None

    @property
    def copy_on_import(self):
        """True when the drive's filesystem cannot hard-link (exFAT/FAT32): the import then copies every downloaded
        file, so the update needs the download space TWICE. Known once fetch_manifest has run (False before)."""
        return bool(self.fetcher is not None and not self.fetcher.can_link())

    def extra_copy_bytes(self, missing_bytes):
        """Space on top of the download itself that the import needs because it copies (0 when it can link). The
        preview's need + download fits-check should add this; download_files' own space check already does."""
        return self.fetcher.extra_copy_bytes(missing_bytes) if self.fetcher is not None else 0

    def space_note(self, missing_bytes):
        """None, or {"code": "copy_on_import", "extra_bytes": n, "text": English} when this drive cannot hard-link and
        so needs the download space twice: say so plainly in the preview instead of silently doubling."""
        extra = self.extra_copy_bytes(missing_bytes)
        if not extra:
            return None
        return {"code": "copy_on_import", "extra_bytes": extra,
                "text": "This drive's file system cannot link files, so the update needs the download space twice: "
                        "once for the download and once for the copy into the library."}

    def slow_rate(self):
        """Average bytes per second of Slow on this drive (the preview's estimate), ignoring transfer time."""
        return self._slow.average_rate()

    def transfer_rate(self):
        """Bytes per second the estimate assumes for the transfer itself (the core's floor, or a lower measured speed)."""
        return self.fetcher.transfer_rate() if self.fetcher is not None else FLOOR_RATE

    def partial_bytes(self, wanted):
        """Bytes of `wanted` [(hash, size)] already held in partial files the download would resume (0 without a session)."""
        return self.fetcher.partial_bytes(wanted) if self.fetcher is not None else 0

    # -- setup checks -------------------------------------------------------------------------------
    def _paths(self):
        app = self.config.app_dir
        tor_dir = os.path.join(app, TOR_DIRNAME)
        pt_dir = os.path.join(tor_dir, "pluggable_transports")
        pts = {}
        lyre = _find(os.path.join(pt_dir, _exe("lyrebird")))
        snow = _find(os.path.join(pt_dir, _exe("snowflake-client")))
        if os.path.isfile(lyre):
            pts["obfs4"] = pts["webtunnel"] = lyre
            # Tor 16's Expert Bundle has no separate snowflake-client: Snowflake is built into lyrebird (its own
            # pt_config.json says `ClientTransportPlugin snowflake exec lyrebird`). An older bundle's separate
            # snowflake-client, if present, wins below.
            pts["snowflake"] = lyre
        if os.path.isfile(snow):
            pts["snowflake"] = snow
        return _find(os.path.join(tor_dir, tor_name())), pts, os.path.join(app, AUTH_DIRNAME)

    def _check_setup(self):
        if not _ONION.match(str(self.settings.get("onion") or "")):
            raise OnlineSetupProblem("the server address in online.json is not valid")
        if self._injected_connect is not None:
            return
        tor_path, _pts, auth_dir = self._paths()
        if not os.path.isfile(tor_path):
            raise OnlineSetupProblem("the Tor program is missing: " + os.path.join(TOR_DIRNAME, tor_name())
                                     + ("" if os.name == "nt" else " (or install `tor` on this computer)"))
        if self.tor_factory is TorManager:                 # the real thing, not a test double
            if os.name != "nt" and not os.access(tor_path, os.X_OK):
                raise OnlineSetupProblem("the Tor program cannot be run (%s): is it marked executable, and is the "
                                         "drive mounted without noexec?" % tor_path)
            try:
                import stem  # noqa: F401
            except ImportError:
                raise OnlineSetupProblem("the Python package `stem` is missing (python -m pip install stem)")
        try:
            keyfiles = [n for n in os.listdir(auth_dir) if n.endswith(".auth_private")]
        except OSError:
            keyfiles = []
        if not keyfiles:
            raise OnlineSetupProblem("the access key is missing: " + AUTH_DIRNAME + "/*.auth_private")

    def anchors(self):
        if self._anchors is None:
            if not os.path.isfile(self.config.trust_path):
                raise SetupProblem(self.config.trust_path)
            self._anchors = keys.TrustAnchors.load(self.config.trust_path)
        return self._anchors

    # -- network ------------------------------------------------------------------------------------
    def _bridges(self):
        builtin = self.settings.get("bridges")
        if not (isinstance(builtin, dict) and all(isinstance(v, list) for v in builtin.values())):
            builtin = {}
        return bridges_mod.merge(builtin, bridges_mod.load_from_library(self.config.library))

    def _ensure_connect(self, progress=None, cancel=None):
        if self._connect is not None:
            return
        tor_path, pts, auth_dir = self._paths()
        tor = self.tor_factory(tor_path=tor_path, data_dir=os.path.join(self.config.library, META, "tor"),
                               pt_paths=pts, client_auth_dir=auth_dir)
        self.tor = tor
        tor_progress = None
        if progress:
            def tor_progress(_transport, pct, state):
                if state in ("starting", "bootstrapping", "connected"):
                    progress("tor", pct, 100)
        tor.start_with_fallback(self._bridges(), progress=tor_progress, cancel=cancel)
        self._connect = functools.partial(socks5.connect, tuple(tor.socks_address))

    def close(self):
        """Stop Tor (if we started it) and forget the session. Safe to call any time."""
        tor, self.tor, self.fetcher = self.tor, None, None
        if tor is not None:
            self._connect = self._injected_connect
            try:
                tor.stop()
            except Exception:
                pass

    # -- endpoints ---------------------------------------------------------------------
    def _confirm(self, kind, endpoint):
        fn = self.ask_clearnet
        return bool(fn and fn(kind, endpoint.host))

    @property
    def on_backup(self):
        return bool(self.fetcher is not None and self.fetcher.on_backup)

    @property
    def backup_kind(self):
        e = self.fetcher.endpoint if self.fetcher is not None else None
        return e.kind if e is not None else None

    def _endpoint_list(self, auth_dir):
        """The ordered endpoints (a verified list first, then remembered fallbacks, then online.json's address) and
        notes for the preview. A problem reading the list never stops an update: online.json's address is used."""
        try:
            r = endpoints_mod.resolve(self.config.library, self.anchors(), online_onion=self.settings["onion"],
                                      auth_dir=auth_dir, now=self.now)
        except (LibsyncError, OSError):
            return [ep.Endpoint(ep.ONION, self.settings["onion"])], []
        return r.endpoints, r.notes

    def salvage(self, exc, progress=None):
        """If the download failed because of the network, import what arrived. ImportResult or None."""
        if not isinstance(exc, NetworkError) or self.fetcher is None:
            return None
        return self.fetcher.import_partial(progress)

    # -- the launcher's interface -------------------------------------------------------------------
    def fetch_manifest(self, dest_dir, progress=None, cancel=None):
        """Fetch only the signed metadata; returns a metadata-only pack folder for the launcher to preview.
        progress("tor", percent, 100) while Tor connects; cancel() True stops Tor and raises Cancelled."""
        self.close()
        self.notice_files = {}
        try:
            self._check_setup()
            importer.recover(self.config.library)
            auth_dir = os.path.join(self.config.app_dir, AUTH_DIRNAME)
            eps, self.endpoint_notes = self._endpoint_list(auth_dir)
            try:
                self._ensure_connect(progress, cancel)
            except TorError:
                eps = [e for e in eps if e.kind == ep.DIRECT]      # Tor cannot start: only a direct mirror is left
                if not (eps and self.clearnet):
                    raise
                self._connect = _no_tor
            f = Fetcher(self.config.library, self.anchors(), self._connect, eps[0].host, eps[0].port,
                        now=self.now, free_bytes=self.free_bytes, sleep=self.sleep, backoff=self.backoff,
                        **dict({"mode": self._mode_obj(), "newnym": getattr(self.tor, "newnym", None),
                                "retries": TOR_RETRIES,
                                "endpoints": eps, "confirm": self._confirm, "clearnet": self.clearnet,
                                "direct_connect": self._direct_connect, "tls": self._tls,
                                "streams": self.streams, "stream_connect": self._stream_connect()},
                               **self.fetcher_kwargs))
            f.attempt_timeout = endpoints_mod.ENDPOINT_TIMEOUT
            f.cancel = cancel
            f.progress = progress                     # "metadata" i of n while the signed file list arrives
            try:
                f.fetch_metadata()
                pack = f.stage_metadata()
            finally:
                f.progress = None
            self.notice_files = self._notice_files(f)
        except BaseException:
            self.close()
            raise
        self.fetcher = f
        return pack

    @staticmethod
    def _notice_files(f):
        """The preview's one extra fetch: System/notices.json (and its signature) when the signed list names a file the
        drive does not hold yet. Anything that goes wrong means no notice; only Cancel passes through."""
        try:
            return f.fetch_small_files({notices_core.NOTICES_PATH: notices_core.MAX_BYTES,
                                        notices_core.SIG_PATH: 1024})
        except Cancelled:
            raise
        except Exception:
            return {}

    def fetch_files(self, pack_dir, wanted, progress=None, cancel=None, waiting=None):
        """Download everything the manifest in pack_dir still needs into pack_dir/store (resumable). The
        launcher then imports pack_dir with consume=True. `wanted` is ignored: the importer's plan decides."""
        f = self.fetcher
        if f is None or os.path.abspath(pack_dir) != os.path.abspath(f.pack):
            raise FetchFailed("no update session")
        f.cancel = cancel
        f.mode = self._mode_obj()
        f.streams = self.streams
        f.on_wait = waiting                           # waiting(seconds_left, pause_total) during a slow-mode pause
        f.progress = (lambda ph, d, t: progress(d, t)) if progress else None
        f.accept_updates, f.delete_removed = self.accept_updates, set(self.delete_removed)
        choices = dict(accept_updates=self.accept_updates, delete_removed=self.delete_removed)
        pv = importer.preview_pack(self.config.library, pack_dir, self.anchors(), now=self.now,
                                   free_bytes=self.free_bytes, reserve=f.reserve, consume=True, **choices)
        # plan from the metadata alone, so files kept from an earlier run are re-hashed by download_needed
        pp = importer.plan_pack(self.config.library, f.meta, self.anchors(), now=self.now, **choices)
        self.failed = []
        f.download_needed(pp.missing, pv, man=pp.manifest)
        if f.failed:                                  # the rest arrived; the model salvages (partial import, work kept)
            self.failed = list(f.failed)
            raise FilesFailed(f.failed, f.failure)
