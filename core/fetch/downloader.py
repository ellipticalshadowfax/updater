"""Resumable downloader: onion server -> temp pack folder -> libsync importer.

Flow (Fetcher.run):
 1. GET manifest.json, .sig, delegation.json, .sig (size-capped) into <lib>/.library/fetch/meta/.
 2. libsync.importer.preview_pack on that metadata-only folder: signature chain, version/serial rules,
    path safety and the free-space preview all happen BEFORE any file is downloaded. A bad signature or a
    tampered manifest raises here and nothing has been downloaded or changed.
 3. Work out which store/<sha256> files are still needed (tombstones/`have` are already respected by the
    libsync plan; atomic collections that cannot be installed whole contribute all their missing files).
 4. Space check: remaining download + reserve must fit (libsync links the downloaded files into the
    library, so no second copy is made; on a filesystem without hard links, exFAT/FAT32, the import copies them and
    the check counts the download twice). Raises InsufficientSpace before the first byte is fetched.
 5. Download each file to fetch/partial/<h>.part with HTTP Range resume, verify size + sha256, then rename to
    fetch/pack/store/<h>. Existing complete files are re-verified (damaged -> refetched).
 6. libsync.importer.import_pack on fetch/pack (it re-verifies everything). On success the work folder is removed.

A network failure while downloading files imports whatever has fully arrived and been verified (status
"partial"); atomic collections still install whole or not at all, and files the new manifest drops stay
until the update completes. Partial downloads and not-yet-installable files are kept so the next run
resumes. If nothing installable arrived, NetworkError is raised and the library is unchanged; a failure
while fetching the metadata never changes anything. A 404 for a file is not fatal: that file is reported as `unavailable`
and the importer defers atomic collections / reports missing files, keeping old editions. A file that cannot be
fetched after the retries (a drop that moves no bytes, a damaged copy that keeps coming) is recorded in `failed` and the
run goes on with the next one; only a few in a row (MAX_FAILED_STREAK) stop it. Requests reuse one HTTP/1.1
connection (see httpget), so thousands of small files do not each cost a Tor circuit.
"""
import copy
import functools
import hashlib
import json
import os
import random
import shutil
import threading
import time

from libsync import blocks, importer, manifest, state
from libsync import endpoints as ep
from libsync.errors import InsufficientSpace, LibsyncError
from libsync.paths import META
from libsync.util import atomic_write, read_bytes

from .errors import Cancelled, HashMismatch, NetworkError, ServerError, Unavailable
from .httpget import IDLE_LIMIT, Timeout, Transport, parse_content_range, tls_context  # noqa: F401

CHUNK = 64 << 10
SWITCH_RETRIES = 1            # reconnects tried on an endpoint before moving on, while another endpoint is left
BLOCK_STRIKES = 2             # bad blocks tolerated per file from one endpoint before giving up
TIMEOUTS_BEFORE_NEWNYM = 3    # slow mode: this many timeouts in a row, then one NEWNYM and a retry
MAX_BLOCKS, MAX_DELAY = 64, 100   # sanity limits (the server keeps idle connections for 120 s, see nginx.conf)
BACKOFF_CAP = 45              # seconds: the longest wait between two retries (Tor circuits take a while to come back)
MAX_FAILED_STREAK = 3         # files in a row that fail for good before the whole run stops (the network is down)
PRIMARY_RETRY_AFTER = 25      # files fetched from a backup endpoint before the first one is tried again
PROGRESS_INTERVAL = 0.25      # seconds: the download progress callback fires at most this often (and once at a file's end)
SLICE_ABOVE = 5               # waits longer than this are slept in slices of a second so Cancel stays quick
MAX_STREAMS = 4               # parallel streams (fast mode only; the default is 1)
META_FILES = (("manifest.json", 64 << 20), ("manifest.json.sig", 1024),
              ("delegation.json", 4096), ("delegation.json.sig", 1024))


class DownloadMode(object):
    """Slow mode: a file is fetched in Range requests of `blocks_min`..`blocks_max` whole blocks with a pause of
    `delay_min`..`delay_max` seconds between them. It spreads load and makes a smaller burst of traffic; it does not
    hide how much is downloaded and it makes the download longer. Fast mode is simply no DownloadMode (None)."""

    def __init__(self, blocks_min, blocks_max, delay_min, delay_max, name="slow"):
        for v in (blocks_min, blocks_max):
            if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= MAX_BLOCKS:
                raise ValueError("a chunk is between 1 and %d blocks" % MAX_BLOCKS)
        for v in (delay_min, delay_max):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= MAX_DELAY:
                raise ValueError("a pause is between 0 and %d seconds" % MAX_DELAY)
        if blocks_min > blocks_max:
            raise ValueError("the smallest chunk is larger than the largest")
        if delay_min > delay_max:
            raise ValueError("the shortest pause is longer than the longest")
        self.blocks_min, self.blocks_max, self.delay_min, self.delay_max, self.name = (
            blocks_min, blocks_max, delay_min, delay_max, name)

    def average_rate(self, block_size=blocks.BLOCK_SIZE):
        """Bytes per second on average, ignoring transfer time (what the preview's estimate uses). The built-in
        preset (16 blocks, 5-15 s) comes to 3.2 MiB/s, about 12 GB an hour, 300 GB in about 25 hours."""
        pause = (self.delay_min + self.delay_max) / 2.0
        return (self.blocks_min + self.blocks_max) / 2.0 * block_size / max(pause, 0.001)


def clamp_streams(value):
    """The `streams` setting: an int, kept between 1 and MAX_STREAMS. Anything else is a ValueError."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("the number of streams is a whole number from 1 to %d" % MAX_STREAMS)
    return max(1, min(MAX_STREAMS, value))


class _Pool(object):
    """What the workers of one parallel download_needed share: one lock, the endpoint in use (a switch applies to
    all), the cooldown counters, the aggregate progress, the ordered queue and the results."""

    def __init__(self, fetcher, items):
        self.lock, self.stop = threading.RLock(), threading.Event()
        self.i, self.ok_on_backup, self.cooldown, self.returned = (
            fetcher._i if fetcher._http is not None else -1, fetcher._ok_on_backup, fetcher._cooldown, fetcher._returned)
        self.transferred, self.last_emit, self.emitted = fetcher.transferred, fetcher._last_emit, fetcher._emitted
        self.items, self.next = items, 0
        self.streak, self.fatal = 0, None
        self.failed, self.unavailable, self.workers = [], [], []

    def take(self):
        with self.lock:
            if self.stop.is_set() or self.next >= len(self.items):
                return None
            self.next += 1
            return self.items[self.next - 1]


FLOOR_RATE = 100 << 10        # bytes/s: the transfer speed the time estimate assumes when none was measured (Tor is often
                              # slower than a clearnet link; a measured speed is used only when it is lower still)
RATE_SAMPLE_MIN = 256 << 10   # bytes: a measured transfer smaller than this says more about latency than speed, so it is ignored

SLOW = DownloadMode(16, 16, 5, 15)     # 32 MiB per request at the 2 MiB block size, 5-15 s apart: about 12 GB/h


class FilesFailed(NetworkError):
    """Some files could not be fetched after the retries (the rest arrived). `.failed` lists their hash prefixes.
    A NetworkError, so the launcher's usual salvage (import what arrived, keep the rest for the next run) applies."""

    def __init__(self, failed, cause=None):
        self.failed, self.cause = list(failed), cause
        NetworkError.__init__(self, "%d file(s) could not be fetched; running the update again continues." % len(self.failed))


class FetchResult(object):
    def __init__(self, status, import_result=None, downloaded=0, unavailable=(), needed=0, failed=()):
        self.status = status                  # "imported" | "partial" (some files failed or the network dropped) | "newer_local"
        self.import_result = import_result
        self.downloaded_bytes = downloaded    # bytes transferred this run (resumed bytes not counted)
        self.unavailable = list(unavailable)  # hash prefixes the server did not have
        self.needed_files = needed
        self.failed = list(failed)            # hash prefixes that could not be fetched this run: "run Update again"


def _sha_prefix(path, hasher, limit):
    with open(path, "rb") as f:
        left = limit
        while left > 0:
            b = f.read(min(CHUNK, left))
            if not b:
                break
            hasher.update(b)
            left -= len(b)


class Fetcher(object):
    def __init__(self, lib, anchors, connect, host, port=80, now=None, free_bytes=None,
                 reserve=importer.DEFAULT_RESERVE, stage_copies=0, retries=3, refetches=2,
                 backoff=2.0, sleep=time.sleep, progress=None, cancel=None, mode=None, rng=None,
                 newnym=None, on_wait=None, endpoints=None, confirm=None, clearnet=False, direct_connect=None,
                 tls=None, selection=None, accept_updates=None, delete_removed=(), clock=time.monotonic,
                 primary_retry_after=PRIMARY_RETRY_AFTER, streams=1, stream_connect=None):
        """Connect(host, port) -> socket (use functools.partial(socks5.connect, ("127.0.0.1", socks_port))).
        stage_copies: extra copies of the download made while importing (0: libsync links the downloaded
        files into the library; set 1 on a filesystem without hard links; a filesystem found not to support them gets 1
        anyway, see can_link). retries: reconnects in a row that moved no byte before giving up on a file/metadata fetch (a
        request that transferred anything resets the count; resume continues where it stopped; the wait between tries
        doubles from `backoff` up to BACKOFF_CAP). refetches: full re-downloads allowed after a bad hash.
        mode: None or "fast" (one request per file, as always) or a DownloadMode (slow). rng: source of chunk sizes
        and pauses (random.SystemRandom by default; tests inject one). newnym: called once after three timeouts in
        a row in slow mode. on_wait(seconds_left, pause_total): called about once a second during a pause.
        endpoints: [libsync.endpoints.Endpoint] in the order to try (onion kinds first; the caller sorts);
        None means the single onion `host`:`port`. `connect` reaches onion and clearnet-via-tor endpoints (through
        Tor); direct_connect(host, port) reaches clearnet-direct ones. A clearnet kind is used only if clearnet=True
        AND confirm(kind, endpoint) -> True, asked once per kind per Fetcher; with no confirm it is never used. tls: the
        ssl context for clearnet kinds (default: system certificates, name checked). After SWITCH_RETRIES failed
        reconnects, or when a file keeps failing (the block strikes or whole-file refetches run out), the fetcher
        moves to the next usable endpoint and stays there. selection: a libsync.selection.Selection to download for
        and record with the import; None uses the one recorded in the library (none recorded: everything).
        accept_updates, delete_removed: the user's choices on the Updates and Removed lists (importer.import_pack).
        clock: monotonic seconds (progress throttle, idle connections). primary_retry_after: files fetched from a backup
        endpoint before the first endpoint is tried again (doubled after each failed return, up to 8 times). `failed`
        lists the hash prefixes the last download_needed could not fetch. streams: parallel downloads of files, 1 to
        MAX_STREAMS, FAST MODE ONLY (slow mode and the metadata fetches always use one). Each worker has its own
        connection; stream_connect(auth) -> a connect function that sends the (user, password) pair auth, so that
        Tor puts each worker on its own circuit (None: the workers share `connect`)."""
        self.accept_updates, self.delete_removed = accept_updates, set(delete_removed)
        self.lib, self.anchors, self.now, self.free_bytes, self.reserve = lib, anchors, now, free_bytes, reserve
        self.selection = selection
        self._connect, self._direct, self._tls = connect, direct_connect, tls
        self.endpoints = list(endpoints) if endpoints is not None else [ep.Endpoint(ep.ONION, host, port)]
        self.confirm, self.clearnet = confirm, clearnet
        self._confirmed, self._declined = set(), set()
        self._i, self._http = -1, None
        self.attempt_timeout = None           # seconds; set, it shortens connection attempts to every endpoint after the first
        self.stage_copies, self.retries, self.refetches = stage_copies, retries, refetches
        self.backoff, self.sleep, self.progress, self.cancel = backoff, sleep, progress, cancel
        self.work = os.path.join(lib, META, "fetch")
        self.meta, self.pack = os.path.join(self.work, "meta"), os.path.join(self.work, "pack")
        self.store, self.partial = os.path.join(self.pack, "store"), os.path.join(self.work, "partial")
        self.mode = None if mode in (None, "fast") else mode
        self.rng = rng or random.SystemRandom()
        self.newnym, self.on_wait = newnym, on_wait
        self._timeouts = 0
        self.transferred = 0
        self._measured = None                 # bytes/s seen while the list of files arrived (None: nothing big enough to say)
        self._total = 0
        self._bf = None                       # {hash: (size, (bs, bh))} from the verified metadata, lazily
        self._man = None                      # the parsed, verified manifest when a caller already has it
        self._clock, self.primary_retry_after = clock, primary_retry_after
        self.failed, self.failure = [], None   # hash prefixes download_needed gave up on; the last such error
        self._verified = {}                   # {hash: (size, mtime_ns, ino, dev)} of files this run fully hash-verified
        self._moved = 0                       # bytes read from the server so far (retries ask whether a request moved any)
        self._last_emit, self._emitted = None, -1
        self._link = None                     # can_link(): None until probed
        self._ok_on_backup, self._cooldown, self._returned = 0, primary_retry_after, False
        self.streams, self._stream_connect = clamp_streams(streams), stream_connect
        self._pool = None                     # set on the copies of this fetcher that download in parallel

    # -- endpoints --
    @property
    def http(self):
        if self._http is None:
            if not self._switch():
                raise NetworkError("No update server could be reached.")
        return self._http

    @http.setter
    def http(self, value):
        self._http = value

    @property
    def endpoint(self):
        """The endpoint in use (None before the first request)."""
        return self.endpoints[self._i] if self._http is not None and 0 <= self._i < len(self.endpoints) else None

    @property
    def on_backup(self):
        """True once the fetcher is on any endpoint other than the first one listed."""
        return self.endpoint is not None and self._i > 0

    def _short(self, connect):
        if self.attempt_timeout and self._i > 0:
            return functools.partial(connect, timeout=self.attempt_timeout)
        return connect

    def _transport(self, e):
        if e.kind == ep.ONION:
            return Transport(e.host, e.port, self._short(self._connect), clock=self._clock)
        if self._tls is None:
            self._tls = tls_context()
        if e.kind == ep.VIA_TOR:
            return Transport(e.host, e.port, self._short(self._connect), self._tls, self._clock)
        if self._direct is None:
            from .endpoints import direct_connect
            self._direct = direct_connect
        return Transport(e.host, e.port, self._short(self._direct), self._tls, self._clock)

    def _usable(self, e):
        if not e.is_clearnet:
            return True
        if not self.clearnet or e.kind in self._declined:
            return False
        if e.kind not in self._confirmed:
            if self.confirm is None or not self.confirm(e.kind, e):    # a clearnet kind is never used unasked
                self._declined.add(e.kind)
                return False
            self._confirmed.add(e.kind)
        return True

    def _could_switch(self):
        return any((not e.is_clearnet) or (self.clearnet and self.confirm is not None and e.kind not in self._declined)
                   for e in self.endpoints[self._i + 1:])

    def _adopt(self, i):
        """Follow a move another worker made: use endpoint i (the connection is made on first use)."""
        self._i, self._timeouts = i, 0                       # first: _transport shortens attempts on any endpoint after the first
        old, self._http = self._http, self._transport(self.endpoints[i])
        if old is not None:
            old.close_idle()

    def _pull(self):
        """Parallel worker, pool lock held: take the shared endpoint state. True when that moved this worker."""
        p = self._pool
        self._ok_on_backup, self._cooldown, self._returned = p.ok_on_backup, p.cooldown, p.returned
        if 0 <= p.i < len(self.endpoints) and p.i != self._i:
            self._adopt(p.i)
            return True
        return False

    def _push(self, moved=True):
        p = self._pool
        p.ok_on_backup, p.cooldown, p.returned = self._ok_on_backup, self._cooldown, self._returned
        if moved and 0 <= self._i < len(self.endpoints):
            p.i = self._i

    def _switch(self):
        """Move to the next usable endpoint (onion kinds come first in the list, so clearnet is reached only after
        every onion endpoint failed). False when none is left. A parallel worker first follows a move another worker
        already made (one switch applies to all) and only moves on when it is already where the pool is."""
        p = self._pool
        if p is None:
            return self._switch_one()
        with p.lock:
            if self._pull():
                return True
            ok = self._switch_one()
            self._push(ok)
            return ok

    def _switch_one(self):
        if self._returned:                                   # the primary failed again after a return: wait longer next time
            self._returned = False
            self._cooldown = min(self._cooldown * 2, self.primary_retry_after * 8)
        while self._i + 1 < len(self.endpoints):
            self._i += 1
            e = self.endpoints[self._i]
            if self._usable(e):
                old, self._http = self._http, self._transport(e)
                if old is not None:
                    old.close_idle()
                self._timeouts = 0
                self._ok_on_backup = 0
                return True
        return False

    def _file_done(self):
        p = self._pool
        if p is None:
            return self._file_done_one()
        with p.lock:
            self._pull()
            self._file_done_one()
            self._push()

    def _file_done_one(self):
        """A file arrived. On a backup endpoint, after `primary_retry_after` of them go back to the first endpoint (a
        dead onion costs one failed try per cooldown, not one per file); never to clearnet without its confirmation."""
        if self._i == 0 and self._returned:
            self._returned, self._cooldown = False, self.primary_retry_after      # the primary works again
        if self._i <= 0 or self._http is None or self.primary_retry_after <= 0:
            return
        self._ok_on_backup += 1
        if self._ok_on_backup < self._cooldown:
            return
        self._ok_on_backup = 0
        if not self._usable(self.endpoints[0]):
            return
        old, self._http = self._http, self._transport(self.endpoints[0])
        old.close_idle()
        self._i, self._timeouts, self._returned = 0, 0, True

    # -- helpers --
    def _emit(self, phase, done, total):
        if self.progress:
            self.progress(phase, done, total)

    def _count(self, n):
        """n more bytes arrived (the aggregate of all workers in a parallel run), then the throttled callback."""
        p = self._pool
        if p is None:
            self.transferred += n
            self._emit_download()
            return
        with p.lock:
            p.transferred += n
            self._emit_download()

    def _emit_download(self, force=False):
        """The download callback, at most PROGRESS_INTERVAL apart (a 300 GB run is millions of reads), unless forced.
        A parallel run reports the aggregate and calls it under the pool lock, so the numbers never go backwards."""
        if not self.progress:
            return
        p = self._pool
        if p is not None:
            with p.lock:
                now = self._clock()
                if not force and p.last_emit is not None and now - p.last_emit < PROGRESS_INTERVAL:
                    return
                p.last_emit, p.emitted = now, p.transferred
                self.progress("download", p.transferred, self._total)
            return
        now = self._clock()
        if not force and self._last_emit is not None and now - self._last_emit < PROGRESS_INTERVAL:
            return
        self._last_emit, self._emitted = now, self.transferred
        self.progress("download", self.transferred, self._total)

    def _flush_progress(self):
        p = self._pool
        if p is not None:
            with p.lock:
                if p.emitted != p.transferred:
                    self._emit_download(True)
            return
        if self._emitted != self.transferred:
            self._emit_download(True)

    def _wait(self, seconds):
        """Sleep before a retry; a long wait is slept in slices of a second so Cancel is answered quickly."""
        if seconds <= SLICE_ABOVE:
            self.sleep(seconds)
            return
        left = seconds
        while left > 0:
            self._check_cancel()
            step = min(1.0, left)
            self.sleep(step)
            left -= step
        self._check_cancel()

    def _check_cancel(self):
        if self.cancel and self.cancel():
            raise Cancelled()

    def _retrying(self, fn):
        """Run fn, retrying after a network failure. n counts failures IN A ROW that moved no byte: a request that
        transferred anything resets it (a multi-day slow-mode file may drop many times and is still going forward), so
        only a stuck file or server gives up. The wait doubles up to BACKOFF_CAP while nothing moves."""
        n = 0
        while True:
            self._check_cancel()
            before = self._moved
            try:
                out = fn()
                self._timeouts = 0
                return out
            except NetworkError as e:
                self._note_failure(e)
                if self._http is None:
                    raise                                              # no endpoint could even be chosen
                if self._moved != before and self.retries > 0:         # it was moving: not stuck, just interrupted
                    n = 0
                    self._wait(self.backoff)
                    continue
                if n >= (SWITCH_RETRIES if self._http is not None and self._could_switch() else self.retries):
                    if self._http is not None and self._switch():       # a dead endpoint: the next one, fresh count
                        n = 0
                        continue
                    raise
                n += 1
                self._wait(min(self.backoff * 2 ** (n - 1), BACKOFF_CAP))

    def _note_failure(self, e):
        """Recovery rule (slow mode only): three timeouts in a row, then one NEWNYM; anything else resets the count."""
        if self.mode is None or self.newnym is None:
            return
        if not (isinstance(e, Timeout) or "timed out" in str(e).lower()):
            self._timeouts = 0
            return
        self._timeouts += 1
        if self._timeouts >= TIMEOUTS_BEFORE_NEWNYM:
            self._timeouts = 0
            try:
                self.newnym()
            except Exception:
                pass                                      # a failing controller must not stop the download

    def _pause(self):
        """A random pause between two chunks, slept in slices of at most a second so Cancel is quick."""
        total = left = self.rng.uniform(self.mode.delay_min, self.mode.delay_max)
        while left > 0:
            self._check_cancel()
            if self.on_wait:
                self.on_wait(left, total)
            step = min(1.0, left)
            self.sleep(step)
            left -= step
        self._check_cancel()

    # -- metadata --
    def _get_small(self, name, limit):
        """A metadata file, at most `limit` bytes. After a drop the next try resumes with a Range request from the
        bytes already held (the manifest is up to 64 MiB), starting over if the server ignores Range or its answer
        does not fit what came before."""
        data, seen = bytearray(), {"total": None}

        def once():
            start = len(data)
            r = self.http.open("/" + name, start=start, reuse=True)
            try:
                if r.status == 206 and start:
                    cr = parse_content_range(r.content_range)
                    if cr is None or cr[0] != start or cr[1] != cr[2] - 1 or seen["total"] not in (None, cr[2]):
                        del data[:]
                        raise NetworkError("restart")              # not the same file any more: start over (counted)
                    seen["total"] = cr[2]
                    expect = cr[2] - start
                elif r.status == 416 and start:
                    del data[:]
                    raise NetworkError("restart")
                elif r.status == 200:
                    del data[:]                                    # the whole file (first try, or Range was ignored)
                    expect = seen["total"] = r.length
                else:
                    raise ServerError("The update server did not have the file list (%s)." % r.status)
                if r.length is not None and len(data) + r.length > limit:
                    raise ServerError("The update server sent something unexpectedly large.")
                got = 0
                while True:
                    b = r.read(CHUNK)
                    if not b:
                        break
                    got += len(b)
                    self._moved += len(b)
                    if len(data) + len(b) > limit:
                        raise ServerError("The update server sent something unexpectedly large.")
                    data.extend(b)
                if expect is not None and got != expect:
                    raise NetworkError("The connection was interrupted.")
                return bytes(data)
            finally:
                r.close()
        return self._retrying(once)

    def fetch_metadata(self):
        shutil.rmtree(self.meta, ignore_errors=True)
        self._bf, self._man = None, None
        try:
            for i, (name, limit) in enumerate(META_FILES):
                self._emit("metadata", i, len(META_FILES))
                began = self._clock()
                data = self._get_small(name, limit)
                took = self._clock() - began
                if len(data) >= RATE_SAMPLE_MIN and took > 0:
                    self._measured = len(data) / took
                atomic_write(os.path.join(self.meta, name), data)
        finally:
            if self._http is not None:
                self._http.close_idle()                    # the user may take minutes over the preview

    def fetch_small_files(self, wanted):
        """Preview only (notices): from the verified metadata, fetch the few small System files named in
        `wanted` {manifest path: size cap in bytes} that the drive does not hold yet. One plain request each (same
        request as any file download, no extra header or identifier), no retry, no endpoint switch. A file is kept only
        if its length and sha-256 match the manifest; anything else (not listed, over its cap, held already, 404,
        network trouble, wrong hash) is simply left out and nothing is reported. Nothing is written to the library or
        the pack. Returns {path: bytes}. A manifest older than the library's is not used at all. Cancel is honoured."""
        out = {}
        try:
            st = state.load_state(self.lib)
            v = manifest.load_verified(self.meta, self.anchors, now=self.now, min_serial=st["delegation_serial"])
        except LibsyncError:
            return out
        self._man, self._bf = v.man, None                  # parsed and verified: block fields need not parse it again
        if v.man["version"] < st["version"]:
            return out
        by_path = dict((e["path"], e) for e in v.man["files"])
        for path, cap in wanted.items():
            e = by_path.get(path)
            if e is None or e["size"] > cap:
                continue
            held = st["have"].get(path)
            if held and held[0] == e["h"]:
                continue
            self._check_cancel()
            try:
                r = self.http.open("/store/" + e["h"], reuse=True)
                try:
                    if r.status != 200 or (r.length is not None and r.length != e["size"]):
                        continue
                    data = r.read(e["size"] + 1)
                    if len(data) != e["size"] or r.read(1):
                        continue
                finally:
                    r.close()
            except (NetworkError, ServerError):
                continue
            if hashlib.sha256(data).hexdigest() == e["h"]:
                out[path] = data
        if self._http is not None:
            self._http.close_idle()
        return out

    # -- planning --
    def _on_disk(self, h):
        n = 0
        for p in (os.path.join(self.store, h), os.path.join(self.partial, h + ".part")):
            try:
                n += os.path.getsize(p)
            except OSError:
                pass
        return n

    def transfer_rate(self):
        """Bytes per second the preview's time estimate should assume for the transfer itself: FLOOR_RATE, or the
        speed measured while the list of files arrived when that was lower."""
        return min(FLOOR_RATE, self._measured) if self._measured else FLOOR_RATE

    def partial_bytes(self, wanted):
        """Bytes of `wanted` [(hash, size)] that sit in valid partial files and that a download would keep, for the
        preview to leave out of the size still to fetch. A partial file counts as the downloader would reuse it: only its
        whole, correct blocks when the server lists block tags (one small request per partial file), all of it
        otherwise; one longer than its file counts nothing. Reads only; a file that restarts from zero counts 0."""
        total = 0
        for h, size in wanted:
            part = os.path.join(self.partial, h + ".part")
            try:
                have = os.path.getsize(part)
            except OSError:
                continue
            if not 0 < have <= size:
                continue
            f = self._block_fields(h, size)
            tags = self._block_list(h, size, f[0], f[1]) if f else None
            try:
                total += self._good_prefix(part, have, size, f[0], tags) if f and tags else have
            except OSError:
                pass
        return total

    # -- block hashes (optional; best effort, see libsync/blocks.py) --
    def _block_fields(self, h, size):
        """(bs, bh) from the verified metadata for file h, or None (no fields, or ones that make no sense)."""
        if self._bf is None:
            self._bf = {}
            try:
                man = self._man if self._man is not None else json.loads(
                    read_bytes(os.path.join(self.meta, "manifest.json")).decode("utf-8"))
                for e in man["files"]:
                    f = blocks.fields(e)
                    if f:
                        self._bf[e["h"]] = (e["size"], f)
            except (LibsyncError, ValueError, KeyError, TypeError, AttributeError):
                self._bf = {}
        got = self._bf.get(h)
        return got[1] if got and got[0] == size else None

    def _block_list(self, h, size, bs, bh):
        """The file's block tags as bytes, or None on ANY problem (404, network, wrong length or hash).
        One attempt only: block checking must never hold an update up."""
        want = blocks.block_count(size, bs) * blocks.TAG_SIZE
        try:
            r = self.http.open("/blocks/" + h, reuse=True)
            try:
                if r.status != 200 or (r.length is not None and r.length != want):
                    return None
                data, got = [], 0
                while got <= want:
                    self._check_cancel()
                    b = r.read(CHUNK)
                    if not b:
                        break
                    got += len(b)
                    data.append(b)
            finally:
                r.close()
        except (NetworkError, ServerError):
            return None
        data = b"".join(data)
        return data if blocks.check_list(data, size, bs, bh) else None

    @staticmethod
    def _verify_prefix(part, have, size, bs, tags, hasher):
        """Keep the longest prefix of the .part file made of whole, correct blocks (the short last block counts
        once the file is complete); cut the file back to it. Returns its length. hasher sees exactly that prefix."""
        good = Fetcher._good_prefix(part, have, size, bs, tags, hasher)
        if good != have:
            os.truncate(part, good)
        return good

    @staticmethod
    def _good_prefix(part, have, size, bs, tags, hasher=None):
        """The length of that prefix, without touching the file (hasher, if given, sees the prefix)."""
        good, i = 0, 0
        buf = bytearray(min(bs, size))                        # one buffer for every block, read into without copies
        view = memoryview(buf)
        with open(part, "rb") as f:
            while True:
                start = i * bs
                end = min(start + bs, size)
                if start >= size or end > have:
                    break
                data = view[:end - start]
                if f.readinto(data) != end - start or blocks.tag(data) != tags[i * blocks.TAG_SIZE:(i + 1) * blocks.TAG_SIZE]:
                    break
                if hasher is not None:
                    hasher.update(data)
                good, i = end, i + 1
        return good

    # -- one file --
    def _download_attempt(self, h, size, part, tags=None, bs=0, cbs=0):
        """Returns "ok" (whole file present and hash-correct), or "block" (a block failed its tag; the .part
        file now ends at the last good block). Raises HashMismatch (part deleted) when the whole-file hash fails."""
        have = os.path.getsize(part) if os.path.exists(part) else 0
        if have > size:
            os.remove(part)
            have = 0
        hasher = hashlib.sha256()
        if size == 0 and not have:
            open(part, "wb").close()                         # an empty file has no bytes to fetch, only a part to finish
        if have and tags:
            have = self._verify_prefix(part, have, size, bs, tags, hasher)
        elif have:
            _sha_prefix(part, hasher, have)
        chunked = bool(self.mode and cbs and size > cbs)   # slow mode and more than one block: bounded ranges
        first = True
        while have < size:                                   # the connection stays open for the next request or file
            end = None
            if chunked:
                if not first:
                    self._pause()
                first = False
                n = self.rng.randint(self.mode.blocks_min, self.mode.blocks_max)
                end = min((have // cbs + n) * cbs, size) - 1      # whole blocks, the last one may be short
            state, have, hasher = self._transfer(h, size, part, have, end, hasher, tags, bs)
            if state == "block":
                return "block"
            self._timeouts = 0
        if hasher.hexdigest() != h:
            os.remove(part)
            raise HashMismatch("A downloaded file was damaged.")
        return "ok"

    def _transfer(self, h, size, part, have, end, hasher, tags, bs):
        """One request: bytes have..end (end None: to the end of the file) appended to the .part file.
        Returns ("ok"|"block", new have, hasher). "block": a block failed its tag, the .part ends at the last good block."""
        r = self.http.open("/store/" + h, start=have, end=end, reuse=True)
        try:
            if r.status == 404:
                raise Unavailable("The server does not have a file.")
            if r.status == 416:
                if os.path.exists(part):
                    os.remove(part)
                raise NetworkError("restart")        # resume point rejected: start over (counted as a retry)
            if r.status == 206 and (have or end is not None):
                last = size - 1 if end is None else end
                cr = parse_content_range(r.content_range)
                if cr is None or cr[0] != have or cr[2] != size or cr[1] != last:
                    raise ServerError("The update server answered a resume request wrongly.")
                expect = last - have + 1
            elif r.status == 200:
                if have:                                 # server ignored Range: start from zero
                    have = 0
                    hasher = hashlib.sha256()
                expect = size
            else:
                raise ServerError("Unexpected answer from the update server (%s)." % r.status)
            if r.length is not None and r.length != expect:
                raise ServerError("The update server sent a file of the wrong size.")
            with open(part, "wb" if have == 0 else "ab") as f:
                got = 0
                buf = bytearray(bs) if tags else None     # with block tags: the block now arriving, filled in place
                filled, at = 0, have                      # bytes of it held, and where it starts in the file
                while got < expect:
                    self._check_cancel()
                    b = r.read(min(CHUNK, expect - got))
                    if not b:
                        f.flush()
                        raise NetworkError("The connection was interrupted.")
                    got += len(b)
                    self._moved += len(b)
                    self._count(len(b))
                    if not tags:
                        f.write(b)
                        hasher.update(b)
                        continue
                    piece, off = memoryview(b), 0             # a block reaches the file only after it checks out
                    while off < len(piece):
                        n = min(bs, size - at)
                        take = min(n - filled, len(piece) - off)
                        buf[filled:filled + take] = piece[off:off + take]
                        filled, off = filled + take, off + take
                        if filled < n:
                            break
                        blk = memoryview(buf)[:n]
                        i = at // bs
                        if blocks.tag(blk) != tags[i * blocks.TAG_SIZE:(i + 1) * blocks.TAG_SIZE]:
                            f.flush()
                            return "block", have, hasher
                        f.write(blk)
                        hasher.update(blk)
                        at += n
                        filled = 0
                f.flush()
                os.fsync(f.fileno())
                if r.read(1):
                    raise ServerError("The update server sent too much data.")
        finally:
            r.close()
        return "ok", have + got, hasher

    def download_one(self, h, size):
        try:
            self._download_one(h, size)
        finally:
            self._flush_progress()                           # the last callback of a file is never throttled away

    def _download_one(self, h, size):
        if self._pool is not None:
            with self._pool.lock:
                self._pull()                                 # a switch another worker made applies here too
        final = os.path.join(self.store, h)
        part = os.path.join(self.partial, h + ".part")
        os.makedirs(self.store, exist_ok=True)
        os.makedirs(self.partial, exist_ok=True)
        if os.path.exists(final):                            # from an earlier run: trust only after re-hashing
            hh = hashlib.sha256()
            _sha_prefix(final, hh, size + 1)
            if os.path.getsize(final) == size and hh.hexdigest() == h:
                self._note_verified(h, final)
                return
            os.remove(final)
        tags, bs, cbs = None, 0, 0
        f = self._block_fields(h, size)
        if f:
            bs = cbs = f[0]
            tags = self._block_list(h, size, bs, f[1])
        elif self.mode:
            cbs = blocks.BLOCK_SIZE                          # no block fields: chunks of the default size, whole-file hash only
        bad = strikes = 0
        while True:
            res = self._retrying(lambda: self._download_attempt_safe(h, size, part, tags, bs, cbs))
            if res == "block":                               # the part file is cut back to the last good block
                strikes += 1
                if strikes > BLOCK_STRIKES:
                    if self._switch():                       # this endpoint keeps sending bad blocks: the next one
                        strikes = 0
                        continue
                    raise HashMismatch("The update server keeps sending a damaged file. Try again later.")
                continue
            if res == "bad":                                 # whole-file hash failed: part deleted
                tags = None                                  # if the blocks all passed, the list is not to be trusted
                bad += 1
                if bad > self.refetches:
                    if self._switch():
                        bad = 0
                        continue
                    raise HashMismatch("The update server keeps sending a damaged file. Try again later.")
                continue
            os.replace(part, final)
            self._note_verified(h, final)
            return

    def _note_verified(self, h, path):
        """Remember a file this run just hash-verified, with the stat that identifies exactly these bytes on disk.
        The importer (consume=True) skips re-reading it only while size, mtime_ns and inode still match."""
        try:
            s = os.lstat(path)
        except OSError:
            self._verified.pop(h, None)
            return
        if s.st_ino or s.st_dev:                              # a filesystem without inode numbers: no shortcut
            self._verified[h] = (s.st_size, s.st_mtime_ns, s.st_ino, s.st_dev)

    def _save_verified(self):
        """Write (or, with nothing verified, remove) pack/.verified.json for the manifest now in the pack folder.
        A failure only costs the shortcut: the importer then verifies everything."""
        try:
            with open(os.path.join(self.pack, "manifest.json"), "rb") as f:
                man = f.read()
            importer.write_verified(self.pack, man, self._verified)
        except OSError:
            pass

    def _download_attempt_safe(self, h, size, part, tags=None, bs=0, cbs=0):
        try:
            return self._download_attempt(h, size, part, tags, bs, cbs)
        except HashMismatch:
            return "bad"                                      # part already deleted; caller refetches

    # -- stages (public: Fetcher.run is these in order; the launcher adapter previews between them) --
    def stage_metadata(self):
        """Copy the fetched metadata into the pack folder (a metadata-only pack: the importer previews it
        as 'everything is still to download'). Returns the pack folder. Call after fetch_metadata()."""
        os.makedirs(self.pack, exist_ok=True)
        for name, _ in META_FILES:
            shutil.copyfile(os.path.join(self.meta, name), os.path.join(self.pack, name))
        self._save_verified()                                # a new metadata copy: nothing from an older run counts
        return self.pack

    def can_link(self):
        """True if downloaded files can be hard-linked into the library (the importer then makes no second copy).
        False on exFAT/FAT32 and the like: the import copies every downloaded file, so the update needs the download
        space twice. Probed once with a throwaway link between the work folder and the library's own folder."""
        if self._link is None:
            src = os.path.join(self.pack, ".linkprobe")
            dst = os.path.join(self.lib, META, "linkprobe-fetch")
            try:
                os.makedirs(self.pack, exist_ok=True)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                for p in (src, dst):
                    if os.path.lexists(p):
                        os.remove(p)
                open(src, "wb").close()
                os.link(src, dst)
                self._link = True
            except (OSError, NotImplementedError):
                self._link = False
            for p in (src, dst):
                try:
                    os.remove(p)
                except OSError:
                    pass
        return self._link

    def extra_copy_bytes(self, missing_bytes):
        """Space the import needs on top of the download itself because it must copy (no hard links, or stage_copies)."""
        return max(self.stage_copies, 0 if self.can_link() else 1) * missing_bytes

    def download_needed(self, needed, pv, man=None):
        """Check space (pv: importer.preview_pack(..., consume=True) of this pack) and download `needed`
        [(hash, size)] into the pack's store, resumable. Raises InsufficientSpace before the first byte.
        Returns the hash prefixes the server did not have (the importer defers/reports those). A file that fails
        for good (the retries ran out, or the copies keep coming damaged) goes into `self.failed` and the run goes
        on; MAX_FAILED_STREAK of them in a row stop it with that file's error. man: the parsed verified manifest, if
        the caller has it (saves parsing it again for the block fields). The link probe's result adds a second copy
        to the space check when the filesystem cannot hard-link."""
        total = sum(s for _, s in needed)
        already = sum(min(self._on_disk(h), s) for h, s in needed)
        required = (total - already) + max(self.stage_copies, 0 if self.can_link() else 1) * total + pv.need_bytes
        if required + pv.reserve > pv.free_bytes:
            raise InsufficientSpace(required, pv.free_bytes, pv.reserve)
        self._total = total
        if man is not None:
            self._man, self._bf = man, None
        unavailable, self.failed, self.failure, streak = [], [], None, 0
        self._verified = {}                                   # only files verified in this call may be skipped later
        self._save_verified()
        try:
            n = self._stream_count(len(needed))
            if n > 1:
                unavailable = self._download_parallel(needed, n)
                return unavailable
            for h, size in needed:
                try:
                    self.download_one(h, size)
                except Unavailable:
                    unavailable.append(h[:8])
                    streak = 0                                    # the server answered
                    continue
                except (NetworkError, HashMismatch, ServerError) as e:
                    self.failure = e
                    self.failed.append(h[:8])
                    streak += 1
                    if streak >= MAX_FAILED_STREAK:
                        raise                                     # not one bad file: the network or server is gone
                    continue
                streak = 0
                self._file_done()
        finally:
            if self._http is not None:
                self._http.close_idle()
            self._save_verified()
        return unavailable

    def _stream_count(self, files):
        """Workers for `files` files: `streams` in fast mode, never more than there are files; slow mode is always one."""
        if self.mode is not None:
            return 1
        return max(1, min(clamp_streams(self.streams), files))

    def _worker(self, pool):
        """A copy of this fetcher for one thread: its own connection, SOCKS credentials, counters and verified record;
        the endpoint choice, progress and results go through `pool`."""
        w = copy.copy(self)
        w._pool, w._http, w._i, w._timeouts, w._moved, w._verified = pool, None, -1, 0, 0, {}
        if self._stream_connect is not None:
            w._connect = self._stream_connect((os.urandom(8).hex(), os.urandom(8).hex()))   # one circuit per worker
        outer = self.cancel
        w.cancel = lambda: pool.stop.is_set() or bool(outer and outer())
        return w

    def _download_parallel(self, needed, n):
        """download_needed with n workers taking files, in order, from one shared queue (no file is given out twice, so
        no two workers touch one .part file). Every file goes through the same _download_one as with one stream. A
        fatal error (cancel, disk full, a run of failed files) stops the others and is re-raised here, as the same
        exception the single stream would raise. Results come back in the order of `needed`."""
        seen, items = set(), []
        for h, size in needed:
            if h not in seen:                                      # one file, one writer
                seen.add(h)
                items.append((len(items), h, size))
        if self._http is not None:
            self._http.close_idle()
        self._block_fields("", 0)                                  # build the shared block-field table before any thread reads it
        pool = _Pool(self, items)
        pool.workers = [self._worker(pool) for _ in range(n)]

        def fatal(e):
            with pool.lock:
                if pool.fatal is None:
                    pool.fatal = e
                    pool.stop.set()
                    for w in pool.workers:
                        if w._http is not None:
                            w._http.close_idle()                   # a worker stuck in a read wakes up now

        def run(w):
            try:
                while True:
                    item = pool.take()
                    if item is None:
                        return
                    idx, h, size = item
                    try:
                        w.download_one(h, size)
                    except Unavailable:
                        with pool.lock:
                            pool.unavailable.append((idx, h[:8]))
                            pool.streak = 0
                        continue
                    except (NetworkError, HashMismatch, ServerError) as e:
                        with pool.lock:
                            if pool.stop.is_set():
                                return                             # a casualty of the stop, not a result
                            pool.failed.append((idx, h[:8], e))
                            pool.streak += 1
                            if pool.streak >= MAX_FAILED_STREAK:
                                fatal(e)                           # not one bad file: the network or server is gone
                                return
                        continue
                    with pool.lock:
                        pool.streak = 0
                    w._file_done()
            except BaseException as e:                             # Cancelled, a full disk, a bug: stop everyone
                fatal(e)
            finally:
                if w._http is not None:
                    w._http.close_idle()

        threads = [threading.Thread(target=run, args=(w,), name="fetch-stream-%d" % k)
                   for k, w in enumerate(pool.workers)]
        for t in threads:
            t.daemon = True
            t.start()
        try:
            for t in threads:
                t.join()
        finally:
            pool.stop.set()                                        # the main thread was interrupted: release the workers
            for t in threads:
                t.join()
            for w in pool.workers:
                self._verified.update(w._verified)
            self.transferred, self._last_emit, self._emitted = pool.transferred, pool.last_emit, pool.emitted
            self._ok_on_backup, self._cooldown, self._returned = pool.ok_on_backup, pool.cooldown, pool.returned
            if 0 <= pool.i < len(self.endpoints) and (self._http is None or pool.i != self._i):
                self._adopt(pool.i)
        done = sorted(pool.failed, key=lambda r: r[0])
        self.failed = [h8 for _, h8, _ in done]
        if done:
            self.failure = done[-1][2]
        if pool.fatal is not None:
            raise pool.fatal
        return [h8 for _, h8 in sorted(pool.unavailable)]

    def import_partial(self, progress=None):
        """After a network failure: import what has fully arrived. progress is import_pack's callback.
        Returns the ImportResult, or None when there is nothing to install or it cannot be installed
        (the caller then reports the network failure; the downloads are kept)."""
        try:
            if not os.path.isdir(self.store) or not os.listdir(self.store):
                return None
            self.stage_metadata()
            pv = importer.preview_pack(self.lib, self.pack, self.anchors, now=self.now,
                                       free_bytes=self.free_bytes, reserve=self.reserve, consume=True,
                                       selection=self.selection, accept_updates=self.accept_updates,
                                   delete_removed=self.delete_removed)
            if not pv.ready:
                return None
            res = importer.import_pack(self.lib, self.pack, self.anchors, now=self.now,
                                       free_bytes=self.free_bytes, reserve=self.reserve, consume=True,
                                       keep_old=True, progress=progress, selection=self.selection,
                                       accept_updates=self.accept_updates,
                                   delete_removed=self.delete_removed)
            installed = set(e[0] for e in state.load_state(self.lib)["have"].values())
            for name in os.listdir(self.store):          # keep what could not be installed yet
                if name in installed:
                    os.remove(os.path.join(self.store, name))
        except (LibsyncError, OSError):
            return None
        return res

    # -- whole update --
    def run(self):
        importer.recover(self.lib)
        self.fetch_metadata()
        pv = importer.preview_pack(self.lib, self.meta, self.anchors, now=self.now,
                                   free_bytes=self.free_bytes, reserve=self.reserve, consume=True,
                                   selection=self.selection, accept_updates=self.accept_updates,
                                   delete_removed=self.delete_removed)
        pp = importer.plan_pack(self.lib, self.meta, self.anchors, now=self.now, selection=self.selection,
                                accept_updates=self.accept_updates,
                                   delete_removed=self.delete_removed)
        if not pp.adopted:
            shutil.rmtree(self.work, ignore_errors=True)
            return FetchResult("newer_local")
        needed = pp.missing
        try:
            unavailable = self.download_needed(needed, pv, man=pp.manifest)
            if self.failed:                                # some files could not be fetched: install what arrived
                raise self.failure
        except (NetworkError, HashMismatch, ServerError):
            res = self.import_partial(lambda ph, d, t: self._emit("import-" + ph, d, t))
            if res is None:
                raise
            return FetchResult("partial", res, self.transferred, (), len(needed), self.failed)
        self.stage_metadata()
        self._emit("import", 0, 1)
        res = importer.import_pack(self.lib, self.pack, self.anchors, now=self.now,
                                   free_bytes=self.free_bytes, reserve=self.reserve, consume=True,
                                   progress=lambda ph, d, t: self._emit("import-" + ph, d, t),
                                   selection=self.selection, accept_updates=self.accept_updates,
                                   delete_removed=self.delete_removed)
        shutil.rmtree(self.work, ignore_errors=True)
        self._emit("import", 1, 1)
        return FetchResult("imported", res, self.transferred, unavailable, len(needed), self.failed)
