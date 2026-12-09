"""Scalability and robustness of the downloader, against the fake onion and fake SOCKS proxy: the 16-block slow
preset, progress-aware retries, a failed file not stopping the run, connection reuse, throttled progress, resumed
metadata, the double-space warning. Nothing really waits (sleep and clock are injected)."""
import functools
import hashlib
import os
import types
import unittest

from tests.helpers import Env, NOW
from fetch import downloader, socks5
from fetch.downloader import DownloadMode, Fetcher, SLOW, SWITCH_RETRIES
from fetch.errors import Cancelled, NetworkError
from fetch.httpget import Transport
from libsync import endpoints as ep
from libsync.errors import InsufficientSpace
from .base import BIG_COL, ONION, Base, big_source
from .servers import FakeSocks
from .servers_s12 import RangeOnion
from .servers_s13 import RoutedSocks, onion

GB = 10 ** 9
MIB = 1 << 20


class Rearm(RangeOnion):
    """RangeOnion that cuts every answer for the listed paths after n body bytes (not just the first)."""

    def __init__(self, test, root):
        self.always_cut = {}
        RangeOnion.__init__(self, test, root)

    def handle(self, h):
        n = self.always_cut.get(h.path)
        if n is not None:
            self.cut_at[h.path] = n
        RangeOnion.handle(self, h)


class Clock(object):
    def __init__(self, step=0.0):
        self.now, self.step = 1000.0, step

    def __call__(self):
        self.now += self.step
        return self.now


def pv_stub():
    return types.SimpleNamespace(need_bytes=0, reserve=0, free_bytes=10 ** 12)


class Preset(unittest.TestCase):
    def test_slow_is_sixteen_blocks_with_five_to_fifteen_second_pauses(self):
        self.assertEqual((SLOW.blocks_min, SLOW.blocks_max, SLOW.delay_min, SLOW.delay_max), (16, 16, 5, 15))

    def test_average_rate_and_the_300_gb_estimate(self):
        r = SLOW.average_rate()
        self.assertAlmostEqual(r, 32 * MIB / 10.0, delta=1)                   # 32 MiB every 10 s on average
        self.assertAlmostEqual(r * 3600 / GB, 12.08, places=1)                # about 12 GB an hour
        hours = 300 * GB / r / 3600.0
        self.assertTrue(24 < hours < 26, hours)

    def test_custom_values_still_work(self):
        m = DownloadMode(1, 4, 2, 30)
        self.assertAlmostEqual(m.average_rate() / MIB, 5.0 / 16.0, places=3)


class Retry(Base, unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src, self.data = big_source(self.env)
        self.pack = self.env.build(source=self.src, version=1)
        self.onion = Rearm(self, self.pack)
        self.socks = FakeSocks(self, self.onion.port)
        self.lib = self.env.lib()
        self.h = hashlib.sha256(self.data).hexdigest()
        self.url = "/store/" + self.h
        self.sleeps = []

    def part_or_final(self, f):
        return os.path.join(f.store, self.h)

    def test_a_file_that_keeps_dropping_but_keeps_moving_completes(self):
        self.onion.always_cut[self.url] = 40000                      # every request dies after 40000 bytes
        f = self.fetcher(retries=2, sleep=self.sleeps.append)
        f.download_one(self.h, len(self.data))                       # needs 8 requests: far more than retries + 1
        with open(self.part_or_final(f), "rb") as fh:
            self.assertEqual(fh.read(), self.data)
        self.assertGreaterEqual(len(self.store_requests()), 8)
        self.assertTrue(all(s == f.backoff for s in self.sleeps), self.sleeps)   # progress: the short wait every time

    def test_a_file_that_never_moves_fails_after_the_bound(self):
        self.onion.always_cut[self.url] = 0
        f = self.fetcher(retries=2, sleep=self.sleeps.append)
        with self.assertRaises(NetworkError):
            f.download_one(self.h, len(self.data))
        self.assertEqual(len(self.store_requests()), 3)              # the first try and two retries
        self.assertEqual(len(self.sleeps), 2)
        self.assertLess(self.sleeps[0], self.sleeps[1])              # waits grow while nothing moves

    def test_progress_resets_the_count_in_the_middle(self):
        self.onion.always_cut[self.url] = 0
        calls = []
        f = self.fetcher(retries=2, sleep=lambda s: None)

        def sleep(s):                                                # after the first wasted attempt: let bytes flow once
            calls.append(s)
            if len(calls) == 1:
                self.onion.always_cut[self.url] = 30000
            elif len(calls) == 2:
                self.onion.always_cut[self.url] = 0
        f.sleep = sleep
        with self.assertRaises(NetworkError):
            f.download_one(self.h, len(self.data))
        # 1 empty, 1 moving (resets), then 3 empty requests (the first try and two retries) before the bound
        self.assertEqual(len(self.store_requests()), 5)              # without the reset it would stop after 3

    def test_backoff_grows_toward_a_cap(self):
        self.onion.always_cut[self.url] = 0
        f = self.fetcher(retries=9, backoff=2.0, sleep=self.sleeps.append)
        waits, real = [], f._wait
        f._wait = lambda s: (waits.append(s), real(s))[1]
        with self.assertRaises(NetworkError):
            f.download_one(self.h, len(self.data))
        self.assertTrue(30 <= downloader.BACKOFF_CAP <= 60)
        self.assertEqual(waits, [2.0, 4.0, 8.0, 16.0, 32.0] + [downloader.BACKOFF_CAP] * 4)
        self.assertAlmostEqual(sum(self.sleeps), sum(waits))

    def test_a_long_wait_is_slept_in_slices_so_cancel_stays_quick(self):
        self.onion.always_cut[self.url] = 0
        f = self.fetcher(retries=6, backoff=2.0, sleep=self.sleeps.append)
        with self.assertRaises(NetworkError):
            f.download_one(self.h, len(self.data))
        self.assertTrue(all(s <= 5 for s in self.sleeps), self.sleeps)
        self.assertGreater(len(self.sleeps), 6)

    def test_cancel_during_a_long_wait(self):
        self.onion.always_cut[self.url] = 0
        state = {"n": 0}

        def cancel():
            return state["n"] > 12

        def sleep(s):
            state["n"] += 1
        f = self.fetcher(retries=9, backoff=2.0, sleep=sleep, cancel=cancel)
        with self.assertRaises(Cancelled):
            f.download_one(self.h, len(self.data))

    def test_the_switch_to_a_backup_is_still_one_failure_without_progress(self):
        a, b = onion(0), onion(1)
        proxy = RoutedSocks(self, {b: self.onion.port})
        f = Fetcher(self.lib, self.env.anchors, functools.partial(socks5.connect, ("127.0.0.1", proxy.port)), a, now=NOW, free_bytes=GB, reserve=0, sleep=lambda s: None,
            endpoints=[ep.Endpoint(ep.ONION, a), ep.Endpoint(ep.ONION, b)])
        f.download_one(self.h, len(self.data))
        self.assertEqual([h for h, _p in proxy.connects][:1 + SWITCH_RETRIES], [a] * (1 + SWITCH_RETRIES))
        self.assertTrue(f.on_backup)


class Many(Base, unittest.TestCase):
    """Many small files served from memory (no pack needed: download_needed only wants (hash, size) pairs)."""

    def setUp(self):
        self.env = Env(self)
        self.pack = self.env.uniq("empty")
        os.makedirs(self.pack)
        self.onion = Rearm(self, self.pack)
        self.socks = FakeSocks(self, self.onion.port)
        self.lib = self.env.lib()

    def files(self, n, size=1400, tag=b"f"):
        out = []
        for i in range(n):
            d = (tag + b"%08d" % i) * (size // 9 + 1)
            d = d[:size]
            h = hashlib.sha256(d).hexdigest()
            self.onion.overrides["/store/" + h] = d
            out.append((h, size))
        return out

    # -- connection reuse --
    def test_fast_mode_reuses_one_connection_for_many_files(self):
        needed = self.files(50)
        f = self.fetcher()
        f.download_needed(needed, pv_stub())
        self.assertEqual(len(self.onion.requests), 50)
        self.assertLessEqual(len(self.socks.connects), 2)
        for _p, h in self.onion.requests:
            self.assertNotEqual(h.get("connection"), "close")
        self.assertEqual(f.failed, [])

    def test_a_server_that_closed_the_connection_is_replaced_transparently(self):
        needed = self.files(10)
        self.onion.drop_after[4] = True                              # silently closed after the 4th answer
        f = self.fetcher()
        f.download_needed(needed, pv_stub())
        self.assertEqual(len(self.onion.requests), 10)               # nothing asked twice
        self.assertEqual(len(self.socks.connects), 2)
        self.assertEqual(f.failed, [])

    def test_an_idle_connection_is_not_reused_after_90_seconds(self):
        clock = Clock()
        a, b = self.files(2, tag=b"a"), self.files(2, tag=b"b")
        f = self.fetcher(clock=clock)
        for h, size in a:
            f.download_one(h, size)
        self.assertEqual(len(self.socks.connects), 1)
        clock.now += 95
        for h, size in b:
            f.download_one(h, size)
        self.assertEqual(len(self.socks.connects), 2)
        self.assertEqual(len(self.onion.requests), 4)
        self.assertLess(downloader.IDLE_LIMIT, 100)

    def test_a_connection_idle_a_short_while_is_reused(self):
        clock = Clock()
        a, b = self.files(2, tag=b"a"), self.files(2, tag=b"b")
        f = self.fetcher(clock=clock)
        for h, size in a:
            f.download_one(h, size)
        clock.now += 30
        for h, size in b:
            f.download_one(h, size)
        self.assertEqual(len(self.socks.connects), 1)

    def test_transport_connects_once_for_many_reused_requests(self):
        h, size = self.files(1)[0]
        t = Transport(ONION, 80, lambda host, port: __import__("socket").create_connection(("127.0.0.1", self.onion.port)))
        for _ in range(5):
            r = t.open("/store/" + h, reuse=True)
            self.assertEqual(len(r.read(size + 10)), size)
            self.assertEqual(r.read(1), b"")
            r.close()
        self.assertEqual(len(set(self.onion.peers)), 1)
        t.close_idle()

    def test_an_empty_answer_that_was_never_read_does_not_spoil_the_connection(self):
        h, size = self.files(1)[0]
        t = Transport(ONION, 80, lambda host, port: __import__("socket").create_connection(("127.0.0.1", self.onion.port)))
        r = t.open("/store/" + "0" * 64, reuse=True)                  # 404 with an empty body, closed unread
        self.assertEqual(r.status, 404)
        r.close()
        r = t.open("/store/" + h, reuse=True)
        self.assertEqual(len(r.read(size + 10)), size)
        r.close()
        self.assertEqual(len(set(self.onion.peers)), 1)
        t.close_idle()

    def test_slow_mode_keeps_the_connection_across_files_too(self):
        # big enough to be chunked: 3 blocks of 2 MiB (no block fields: the default block size)
        d = bytes(bytearray(range(256))) * (3 * MIB // 256 - 3)
        h = hashlib.sha256(d).hexdigest()
        self.onion.overrides["/store/" + h] = d
        small = self.files(5)
        mode = DownloadMode(1, 1, 0, 0)
        f = self.fetcher(mode=mode)
        f.download_needed([(h, len(d))] + small, pv_stub())
        self.assertEqual(len(self.socks.connects), 1)

    # -- a failed file does not stop the run --
    def test_one_file_that_cannot_be_fetched_is_recorded_and_the_rest_arrive(self):
        needed = self.files(8)
        bad = needed[3][0]
        self.onion.overrides["/store/" + bad] = b"x" * 1400          # same size, wrong content
        f = self.fetcher()
        unavailable = f.download_needed(needed, pv_stub())
        self.assertEqual(unavailable, [])
        self.assertEqual(f.failed, [bad[:8]])
        for h, _s in needed:
            self.assertEqual(os.path.exists(os.path.join(f.store, h)), h != bad)

    def test_a_dropping_file_is_recorded_after_the_bound_and_the_run_goes_on(self):
        needed = self.files(5)
        bad = needed[1][0]
        self.onion.always_cut["/store/" + bad] = 0
        self.onion = self.onion
        self.sleeps = []
        f = self.fetcher(retries=1, sleep=self.sleeps.append)
        f.download_needed(needed, pv_stub())
        self.assertEqual(f.failed, [bad[:8]])
        self.assertTrue(all(os.path.exists(os.path.join(f.store, h)) for h, _ in needed if h != bad))

    def test_when_everything_fails_the_run_stops_with_the_network_error(self):
        needed = self.files(20)
        for h, _s in needed:
            self.onion.always_cut["/store/" + h] = 0
        f = self.fetcher(retries=0)
        with self.assertRaises(NetworkError):
            f.download_needed(needed, pv_stub())
        self.assertLessEqual(len(f.failed), downloader.MAX_FAILED_STREAK)
        self.assertLessEqual(len(self.onion.requests), downloader.MAX_FAILED_STREAK + 1)

    def test_a_success_between_failures_resets_the_streak(self):
        needed = self.files(12)
        for i in (0, 1, 3, 4, 6, 7, 9, 10):                          # two bad, one good, ... never three in a row
            self.onion.always_cut["/store/" + needed[i][0]] = 0
        f = self.fetcher(retries=0)
        f.download_needed(needed, pv_stub())
        self.assertEqual(len(f.failed), 8)

    def test_unavailable_is_still_reported_apart_from_failed(self):
        needed = self.files(4)
        del self.onion.overrides["/store/" + needed[0][0]]
        self.onion.missing.add("/store/" + needed[0][0])
        f = self.fetcher()
        self.assertEqual(f.download_needed(needed, pv_stub()), [needed[0][0][:8]])
        self.assertEqual(f.failed, [])

    def test_failed_is_reset_for_each_download_needed(self):
        needed = self.files(3)
        self.onion.always_cut["/store/" + needed[0][0]] = 0
        f = self.fetcher(retries=0)
        f.download_needed(needed, pv_stub())
        self.assertEqual(len(f.failed), 1)
        del self.onion.always_cut["/store/" + needed[0][0]]
        f.download_needed(needed, pv_stub())
        self.assertEqual(f.failed, [])

    # -- progress is throttled --
    def test_progress_callbacks_are_throttled_but_the_last_one_of_a_file_always_comes(self):
        d = bytes(bytearray(range(256))) * (1 << 12)                  # 1 MiB: 16 reads of 64 KiB
        h = hashlib.sha256(d).hexdigest()
        self.onion.overrides["/store/" + h] = d
        got = []
        f = self.fetcher(clock=Clock(0.0), progress=lambda ph, d_, t: got.append((ph, d_, t)))
        f.download_needed([(h, len(d))], pv_stub())
        self.assertLessEqual(len(got), 2)
        self.assertEqual(got[-1], ("download", len(d), len(d)))

    def test_progress_fires_about_four_times_a_second(self):
        d = bytes(bytearray(range(256))) * (1 << 12)
        h = hashlib.sha256(d).hexdigest()
        self.onion.overrides["/store/" + h] = d
        got = []
        clock = Clock(0.1)                                            # 0.1 s per read: 10 reads a second
        f = self.fetcher(clock=clock, progress=lambda ph, d_, t: got.append(d_))
        f.download_needed([(h, len(d))], pv_stub())
        self.assertTrue(4 <= len(got) <= 9, got)
        self.assertEqual(got[-1], len(d))
        self.assertEqual(got, sorted(set(got)))

    def test_every_file_gets_its_final_callback(self):
        needed = self.files(6)
        got = []
        f = self.fetcher(clock=Clock(0.0), progress=lambda ph, d_, t: got.append(d_))
        f.download_needed(needed, pv_stub())
        self.assertEqual(got[-1], 6 * 1400)
        self.assertLessEqual(len(got), 2 * 6)

    # -- double space without hard links --
    def test_the_probe_finds_hard_links_where_they_work(self):
        f = self.fetcher()
        os.makedirs(f.pack, exist_ok=True)
        self.assertTrue(f.can_link())
        self.assertEqual(os.listdir(f.pack), [])
        self.assertFalse(os.path.exists(os.path.join(self.lib, ".library", "linkprobe-fetch")))

    def test_without_hard_links_the_download_space_gate_counts_the_copy(self):
        needed = self.files(10)
        total = 10 * 1400
        f = self.fetcher(free_bytes=total + 1000)
        f._link = False
        with self.assertRaises(InsufficientSpace) as cm:
            f.download_needed(needed, types.SimpleNamespace(need_bytes=0, reserve=0, free_bytes=total + 1000))
        self.assertEqual(cm.exception.needed, 2 * total)
        self.assertEqual(self.onion.requests, [])
        f2 = self.fetcher()
        f2.download_needed(needed, types.SimpleNamespace(need_bytes=0, reserve=0, free_bytes=total + 1000))   # links: fits

    def test_extra_copy_bytes_and_note(self):
        f = self.fetcher()
        f._link = False
        self.assertEqual(f.extra_copy_bytes(12345), 12345)
        f._link = True
        self.assertEqual(f.extra_copy_bytes(12345), 0)


class Whole(Base, unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src, self.data = big_source(self.env)
        self.pack = self.env.build(source=self.src, version=1)
        self.onion = Rearm(self, self.pack)
        self.socks = FakeSocks(self, self.onion.port)
        self.lib = self.env.lib()
        self.h = hashlib.sha256(self.data).hexdigest()

    def test_run_reports_a_file_it_could_not_fetch_and_installs_the_rest(self):
        self.onion.always_cut["/store/" + self.h] = 0
        res = self.fetcher(retries=1).run()
        self.assertEqual(res.failed, [self.h[:8]])
        self.assertEqual(res.unavailable, [])
        self.assertTrue(res.import_result.added > 0)
        self.assertFalse(os.path.exists(os.path.join(self.lib, "Video", "480p", "big.mp4")))

    def test_run_without_failures_has_an_empty_failed_list(self):
        res = self.fetcher().run()
        self.assertEqual(res.failed, [])
        self.assertEqual(res.status, "imported")

    def test_metadata_resumes_with_a_range_request_after_a_drop(self):
        self.onion.cut_at["/manifest.json"] = 100
        f = self.fetcher()
        f.fetch_metadata()
        with open(os.path.join(self.pack, "manifest.json"), "rb") as a, open(os.path.join(f.meta, "manifest.json"), "rb") as b:
            self.assertEqual(a.read(), b.read())
        rngs = [h.get("range") for p, h in self.onion.requests if p == "/manifest.json"]
        self.assertEqual(rngs, [None, "bytes=100-"])

    def test_metadata_restarts_when_the_server_ignores_range(self):
        self.onion.cut_at["/manifest.json"] = 100
        self.onion.no_range = True
        f = self.fetcher()
        f.fetch_metadata()
        with open(os.path.join(self.pack, "manifest.json"), "rb") as a, open(os.path.join(f.meta, "manifest.json"), "rb") as b:
            self.assertEqual(a.read(), b.read())

    def test_the_manifest_is_not_parsed_again_for_block_fields(self):
        calls = []
        real = downloader.read_bytes
        downloader.read_bytes = lambda p, *a, **k: (calls.append(p), real(p, *a, **k))[1]
        self.addCleanup(setattr, downloader, "read_bytes", real)
        self.fetcher().run()
        self.assertEqual([c for c in calls if c.endswith("manifest.json")], [])

    def test_metadata_requests_reuse_the_connection(self):
        self.fetcher().fetch_metadata()
        self.assertEqual(len(self.socks.connects), 1)


class Blocks(Base, unittest.TestCase):
    """Block verification still works after the copy-free rewrite."""

    def setUp(self):
        from libsync import build
        from tests.helpers import write
        self.env = Env(self)
        src = self.env.source()
        self.data = bytes(bytearray((i * 13 + (i >> 7)) & 255 for i in range(300000)))
        write(os.path.join(src, BIG_COL, "big.mp4"), self.data)
        self.pack = self.env.uniq("pack")
        build.build_pack(self.env.spec(1), src, self.env.key["signing"], self.env.deleg, self.pack, block_size=65536)
        self.onion = Rearm(self, self.pack)
        self.socks = FakeSocks(self, self.onion.port)
        self.lib = self.env.lib()
        self.h = hashlib.sha256(self.data).hexdigest()

    def test_blocks_are_checked_across_odd_sized_reads_and_a_drop(self):
        self.onion.always_cut["/store/" + self.h] = 100000           # one whole block, 34464 bytes of the next
        res = self.fetcher(retries=1).run()
        self.assertEqual(res.status, "imported")
        self.assertEqual(res.failed, [])
        with open(os.path.join(self.lib, "Video", "480p", "big.mp4"), "rb") as f:
            self.assertEqual(f.read(), self.data)

    def test_a_damaged_block_is_still_caught(self):
        bad = bytearray(self.data)
        bad[70000] ^= 1
        self.onion.flaky["/store/" + self.h] = [1, bytes(bad)]
        res = self.fetcher().run()
        self.assertEqual(res.failed, [])
        with open(os.path.join(self.lib, "Video", "480p", "big.mp4"), "rb") as f:
            self.assertEqual(f.read(), self.data)


class Cooldown(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.pack = self.env.uniq("empty")
        os.makedirs(self.pack)
        self.A, self.B = RangeOnion(self, self.pack), RangeOnion(self, self.pack)
        self.pa, self.pb = onion(0), onion(1)
        self.proxy = RoutedSocks(self, {self.pa: self.A.port, self.pb: self.B.port}, down=[self.pa])
        self.lib = self.env.lib()
        self.asked = []
        self.n = 0

    def files(self, n):
        out = []
        for _ in range(n):
            self.n += 1
            d = (b"%08d" % self.n) * 100
            h = hashlib.sha256(d).hexdigest()
            for s in (self.A, self.B):
                s.overrides["/store/" + h] = d
            out.append((h, len(d)))
        return out

    def fetcher(self, endpoints=None, **kw):
        eps = endpoints or [ep.Endpoint(ep.ONION, self.pa), ep.Endpoint(ep.ONION, self.pb)]

        def confirm(kind, e):
            self.asked.append(kind)
            return False
        return Fetcher(self.lib, self.env.anchors, functools.partial(socks5.connect, ("127.0.0.1", self.proxy.port)),
                       eps[0].host, now=NOW, free_bytes=GB, reserve=0, sleep=lambda s: None, endpoints=eps,
                       confirm=confirm, clearnet=True, **kw)

    def hosts(self):
        return [h for h, _p in self.proxy.connects]

    def test_the_primary_is_tried_again_after_n_files_and_kept_once_it_is_back(self):
        f = self.fetcher(primary_retry_after=3)
        f.download_needed(self.files(7), pv_stub())                  # A is down: file 1 moves to B, then B serves
        self.assertTrue(f.on_backup)
        self.assertEqual(f.failed, [])
        a_before = self.hosts().count(self.pa)
        self.assertGreater(a_before, 1 + SWITCH_RETRIES)             # it tried A again after 3 files and it was still down
        self.proxy.down.discard(self.pa)                             # A comes back
        f.download_needed(self.files(8), pv_stub())
        self.assertFalse(f.on_backup)
        self.assertTrue([p for p in self.A.paths() if p.startswith("/store/")])
        self.assertEqual(self.asked, [])

    def test_the_cooldown_grows_while_the_primary_stays_down(self):
        f = self.fetcher(primary_retry_after=2)
        f.download_needed(self.files(40), pv_stub())
        tries = self.hosts().count(self.pa)
        self.assertLessEqual(tries, 14)

    def test_clearnet_is_never_reached_without_the_confirmation(self):
        eps = [ep.Endpoint(ep.ONION, self.pa), ep.Endpoint(ep.DIRECT, "mirror.example.org")]
        direct = []
        f = self.fetcher(endpoints=eps, primary_retry_after=1, direct_connect=lambda h, p: direct.append(h))
        with self.assertRaises(NetworkError):
            f.download_needed(self.files(3), pv_stub())
        self.assertEqual(direct, [])
        self.assertEqual(self.asked, [ep.DIRECT])


if __name__ == "__main__":
    unittest.main()
