"""Fast and slow download modes, against the fake onion and fake SOCKS proxy. Nothing really
waits (sleep and the random source are injected); nothing here says anything about real Tor."""
import functools
import os
import random
import shutil
import socket
import unittest

from tests.helpers import Env, NOW, read, write
from libsync import build, check
from fetch import socks5
from fetch.downloader import DownloadMode, Fetcher, SLOW
from fetch.errors import Cancelled, HashMismatch, NetworkError, ServerError
from fetch.httpget import Response, Timeout
from fetch.tor import TorManager
from .base import BIG, BIG_COL, ONION, Base
from .servers import FakeSocks
from .servers_s12 import RangeOnion, ScriptedRandom
from .test_blocks_s11b import SIZE, flip, make_data
from .test_tor import FakeController

BS = 65536
ALLOWED_HEADERS = {"host", "accept-encoding", "range", "connection"}


class Slow(Base, unittest.TestCase):
    """A 300000-byte video with 64 KiB blocks (5 blocks, the last one short)."""
    BLOCKS = BS

    def setUp(self):
        env = Env(self)
        src = env.source()
        self.data = make_data(SIZE)
        write(os.path.join(src, BIG_COL, "big.mp4"), self.data)
        self.env, self.src = env, src
        self.pack = self.make_pack(src, self.BLOCKS)
        self.onion = RangeOnion(self, self.pack)
        self.socks = FakeSocks(self, self.onion.port)
        self.lib = env.lib()
        e = env.entry(self.pack, BIG)
        self.h, self.url = e["h"], "/store/" + e["h"]
        self.part = os.path.join(self.lib, ".library", "fetch", "partial", self.h + ".part")
        self.sleeps = []
        self.mode = DownloadMode(1, 2, 2, 30)

    def make_pack(self, src, block_size):
        out = self.env.uniq("pack")
        build.build_pack(self.env.spec(1), src, self.env.key["signing"], self.env.deleg, out, block_size=block_size)
        return out

    def slow(self, rng=None, mode=None, **kw):
        kw.setdefault("sleep", self.sleeps.append)
        return self.fetcher(mode=mode or self.mode, rng=rng or ScriptedRandom(), **kw)

    def ranges(self, url=None):
        return [h.get("range") for p, h in self.onion.requests if p == (url or self.url)]

    def big_peers(self):
        return [self.onion.peers[i] for i, (p, _h) in enumerate(self.onion.requests) if p == self.url]

    def installed_ok(self):
        self.assertEqual(read(os.path.join(self.lib, *BIG.split("/"))), self.data)
        self.assertTrue(check.verify_library(self.lib, self.env.anchors).clean)

    # -- ranges, sizes and pauses --
    def test_chunks_are_whole_blocks_within_the_limits_and_the_last_ends_at_the_file_end(self):
        rng = ScriptedRandom(sizes=[2, 1, 2], delays=[5, 6])
        res = self.slow(rng).run()
        self.assertEqual(res.status, "imported")
        self.assertEqual(self.ranges(), ["bytes=0-%d" % (2 * BS - 1), "bytes=%d-%d" % (2 * BS, 3 * BS - 1),
                                         "bytes=%d-%d" % (3 * BS, SIZE - 1)])
        self.assertEqual([c for c in rng.calls if c[0] == "randint"], [("randint", 1, 2)] * 3)
        self.assertEqual([c for c in rng.calls if c[0] == "uniform"], [("uniform", 2, 30)] * 2)
        self.installed_ok()

    def test_a_pause_comes_between_chunks_only_and_is_slept_in_slices_of_at_most_a_second(self):
        rng = ScriptedRandom(sizes=[2, 1, 2], delays=[5, 2.5])
        self.slow(rng).run()
        self.assertEqual(self.sleeps, [1, 1, 1, 1, 1, 1, 1, 0.5])           # 5 s then 2.5 s, nothing before the first chunk
        self.assertTrue(all(s <= 1.0 for s in self.sleeps))

    def test_default_sizes_and_delays_come_from_system_random(self):
        f = Fetcher(self.lib, self.env.anchors, lambda h, p: None, ONION, mode=SLOW)
        self.assertIsInstance(f.rng, random.SystemRandom)
        self.assertEqual((SLOW.blocks_min, SLOW.blocks_max, SLOW.delay_min, SLOW.delay_max), (16, 16, 5, 15))

    def test_real_random_stays_inside_the_limits(self):
        f = self.slow(rng=random.SystemRandom())
        res = f.run()
        self.assertEqual(res.status, "imported")
        sizes = [int(r.split("=")[1].split("-")[1]) + 1 for r in self.ranges()]
        starts = [int(r.split("=")[1].split("-")[0]) for r in self.ranges()]
        for a, b in zip(starts, sizes):
            self.assertEqual(a % BS, 0)
            self.assertTrue(b - a <= 2 * BS and (b % BS == 0 or b == SIZE))
        self.assertTrue(all(2 <= s <= 30 or s <= 1.0 for s in self.sleeps))     # (the test's own mode, 2 to 30 s)
        self.installed_ok()

    def test_a_file_of_one_block_or_less_is_one_plain_request_even_in_slow_mode(self):
        res = self.slow().run()
        small = [p for p in self.store_requests() if p != self.url]
        self.assertTrue(small)
        for p in small:
            self.assertEqual(self.ranges(p), [None])
        self.assertEqual(res.status, "imported")

    def test_a_file_without_block_fields_is_chunked_by_the_default_two_mib(self):
        env = Env(self)
        src = env.source()
        big = make_data(2 * (2 << 20) + 100000)
        write(os.path.join(src, BIG_COL, "big.mp4"), big)
        self.env = env
        pack = self.make_pack(src, None)                                    # no bs / bh in the manifest
        self.onion = RangeOnion(self, pack)
        self.socks = FakeSocks(self, self.onion.port)
        self.lib = env.lib()
        e = env.entry(pack, BIG)
        url = "/store/" + e["h"]
        res = self.slow(ScriptedRandom(sizes=[1, 1, 1])).run()
        two = 2 << 20
        self.assertEqual(self.ranges(url), ["bytes=0-%d" % (two - 1), "bytes=%d-%d" % (two, 2 * two - 1),
                                            "bytes=%d-%d" % (2 * two, len(big) - 1)])
        self.assertEqual([p for p in self.onion.paths() if p.startswith("/blocks/")], [])
        self.assertEqual(res.status, "imported")
        self.assertEqual(read(os.path.join(self.lib, *BIG.split("/"))), big)

    def test_a_small_file_without_block_fields_is_one_request(self):
        src = self.src
        self.pack = self.make_pack(src, None)
        self.onion = RangeOnion(self, self.pack)
        self.socks = FakeSocks(self, self.onion.port)
        self.slow().run()
        self.assertEqual(self.ranges(), [None])

    # -- connection reuse --
    def test_one_connection_carries_all_chunks(self):
        res = self.slow(ScriptedRandom(sizes=[1, 1, 1, 1, 1])).run()
        self.assertEqual(len(self.ranges()), 5)
        self.assertEqual(len(set(self.big_peers())), 1)
        for p, h in self.onion.requests:
            if p == self.url:
                self.assertNotIn("connection", h)                           # HTTP/1.1 default keep-alive
        self.assertEqual(res.status, "imported")

    def test_a_dropped_connection_is_reopened_without_a_retry_or_a_backoff(self):
        # drop after the answer to the request that is the 3rd overall in this server's count
        first_big = None
        self.slow(ScriptedRandom(sizes=[1] * 5)).run()                       # dry run to learn the request numbers
        first_big = [i for i, (p, _h) in enumerate(self.onion.requests) if p == self.url][1] + 1
        shutil.rmtree(os.path.join(self.lib, ".library"), ignore_errors=True)
        self.lib = self.env.lib()
        self.onion.requests[:] = []
        del self.onion.peers[:]
        self.onion.count = 0
        self.onion.drop_after[first_big] = True
        self.sleeps[:] = []
        res = self.slow(ScriptedRandom(sizes=[1] * 5, delays=[2] * 4), backoff=77).run()
        self.assertEqual(res.status, "imported")
        self.assertEqual(len(self.ranges()), 5)                              # no chunk asked twice
        self.assertEqual(len(set(self.big_peers())), 2)                      # exactly one reconnect
        self.assertNotIn(77, self.sleeps)
        self.installed_ok()

    # -- the old safety net still works per chunk --
    def test_resume_after_a_drop_in_the_middle_of_a_chunk_keeps_verified_blocks(self):
        self.onion.cut_at[self.url] = BS + 100                               # 1 whole block then 100 bytes of the next
        res = self.slow(ScriptedRandom(sizes=[2, 2, 2]), backoff=3).run()
        self.assertEqual(res.status, "imported")
        r = self.ranges()
        self.assertEqual(r[0], "bytes=0-%d" % (2 * BS - 1))
        self.assertEqual(r[1], "bytes=%d-%d" % (BS, 3 * BS - 1))             # resumed at the last verified block
        self.assertIn(3, self.sleeps)                                        # a real failure gets the normal backoff
        self.installed_ok()

    def test_part_file_holds_only_verified_whole_blocks_after_a_stop(self):
        self.onion.cut_at[self.url] = BS + 100
        res = self.slow(ScriptedRandom(sizes=[2] * 3), retries=0).run()
        self.assertEqual(res.status, "partial")                              # the network failure kept what arrived
        self.assertEqual(read(self.part), self.data[:BS])

    def test_wrong_content_range_on_a_chunk_is_refused(self):
        self.onion.bad_range[self.url] = 1
        res = self.slow().run()                                              # the file is reported, the rest still arrives
        self.assertEqual((res.status, res.failed), ("partial", [self.h[:8]]))
        self.assertFalse(os.path.exists(os.path.join(self.lib, *BIG.split("/"))))

    def test_416_on_a_chunk_starts_the_file_over_and_still_finishes(self):
        self.onion.force_416[self.url] = 1
        res = self.slow(ScriptedRandom(sizes=[2, 2, 2])).run()
        self.assertEqual(res.status, "imported")
        self.installed_ok()

    def test_a_bad_block_inside_a_chunk_is_found_and_only_it_is_refetched(self):
        self.onion.flaky[self.url] = [2, flip(self.data, 2 * BS + 10)]    # chunk 1 is unaffected, chunk 2 holds the bad block
        res = self.slow(ScriptedRandom(sizes=[2, 2, 2])).run()
        self.assertEqual(res.status, "imported")
        self.assertEqual(self.ranges(), ["bytes=0-%d" % (2 * BS - 1), "bytes=%d-%d" % (2 * BS, 4 * BS - 1),
                                         "bytes=%d-%d" % (2 * BS, 4 * BS - 1), "bytes=%d-%d" % (4 * BS, SIZE - 1)])
        self.installed_ok()

    def test_a_server_that_keeps_a_bad_block_is_given_up_in_slow_mode_too(self):
        self.onion.overrides[self.url] = flip(self.data, 2 * BS + 10)
        res = self.slow(ScriptedRandom(sizes=[2] * 9)).run()
        self.assertEqual((res.status, res.failed), ("partial", [self.h[:8]]))
        self.assertEqual(read(self.part), self.data[:2 * BS])

    def test_a_server_that_ignores_ranges_still_gives_the_whole_file(self):
        self.onion.no_range = True
        res = self.slow().run()
        self.assertEqual(res.status, "imported")
        self.assertEqual(len(self.ranges()), 1)
        self.installed_ok()

    # -- cancel, progress, headers --
    def test_cancel_during_a_pause_ends_within_one_slice(self):
        state = {"n": 0}

        def cancel():
            return len(self.sleeps) >= 2
        f = self.slow(ScriptedRandom(sizes=[1] * 5, delays=[30] * 4), cancel=cancel)
        with self.assertRaises(Cancelled):
            f.run()
        self.assertLessEqual(len(self.sleeps), 3)
        self.assertLessEqual(sum(self.sleeps), 3)                            # about a second, not 30
        self.assertEqual(len(self.ranges()), 1)

    def test_progress_reaches_one_and_the_pause_is_reported(self):
        seen, waits = [], []
        f = self.slow(ScriptedRandom(sizes=[2, 1, 2], delays=[3, 3]), progress=lambda ph, d, t: seen.append((ph, d, t)),
                      on_wait=lambda left, total: waits.append((left, total)))
        f.run()
        dl = [(d, t) for ph, d, t in seen if ph == "download"]
        self.assertEqual(dl[-1][0], dl[-1][1])
        self.assertTrue(waits)
        self.assertEqual(waits[0], (3, 3))
        self.assertEqual(waits[-1][0], 1)
        self.assertEqual(sorted(set(t for _l, t in waits)), [3])

    def test_requests_carry_no_new_identifier(self):
        self.slow(ScriptedRandom(sizes=[1] * 5)).run()
        for _p, h in self.onion.requests:
            self.assertTrue(set(h) <= ALLOWED_HEADERS, h)
        for p, h in self.onion.requests:
            self.assertNotIn("connection", h)                                # one keep-alive connection throughout

    # -- fast mode is exactly today --
    def test_fast_mode_is_one_plain_request_per_file_on_one_kept_connection(self):
        self.fetcher().run()
        self.assertEqual(self.ranges(), [None])
        for _p, h in self.onion.requests:
            self.assertNotIn("connection", h)
            self.assertTrue(set(h) <= ALLOWED_HEADERS)
        self.assertEqual(len(set(self.onion.peers)), 2)                      # the metadata's connection, then the files'
        self.assertEqual(len(self.socks.connects), 2)

    def test_fast_by_name_gives_the_same_request_sequence_as_no_mode(self):
        self.fetcher().run()
        a = [(p, sorted(h.items())) for p, h in self.onion.requests]
        self.onion.requests[:] = []
        shutil.rmtree(os.path.join(self.lib, ".library"), ignore_errors=True)
        self.lib = self.env.lib()
        self.fetcher(mode="fast", rng=ScriptedRandom()).run()
        self.assertEqual(a, [(p, sorted(h.items())) for p, h in self.onion.requests])

    def test_fast_resume_still_uses_an_open_ended_range(self):
        self.onion.cut_at[self.url] = 100000
        self.fetcher().run()
        self.assertEqual(self.ranges(), [None, "bytes=%d-" % BS])            # verified prefix of whole blocks

    def test_fast_mode_never_pauses_and_never_signals(self):
        sig = []
        self.fetcher(newnym=lambda: sig.append(1)).run()
        self.assertEqual(self.sleeps, [])
        self.assertEqual(sig, [])

    # -- recovery rule --
    def flaky_connect(self, fail_pattern):
        """Connect() that raises a timeout on the calls whose index is in fail_pattern."""
        real = functools.partial(socks5.connect, ("127.0.0.1", self.socks.port))
        calls = {"n": 0}

        def connect(host, port):
            i = calls["n"]
            calls["n"] += 1
            if i in fail_pattern:
                raise socket.timeout("timed out")
            return real(host, port)
        return connect

    def with_connect(self, connect, **kw):
        kw.setdefault("now", NOW)
        kw.setdefault("free_bytes", 10 ** 9)
        kw.setdefault("reserve", 0)
        kw.setdefault("sleep", self.sleeps.append)
        return Fetcher(self.lib, self.env.anchors, connect, ONION, **kw)

    def test_a_healthy_slow_download_sends_no_signal(self):
        sig = []
        self.slow(ScriptedRandom(sizes=[1] * 5), newnym=lambda: sig.append(1)).run()
        self.assertEqual(sig, [])

    def test_three_timeouts_in_a_row_send_exactly_one_signal_and_the_retry_works(self):
        sig = []
        f = self.with_connect(self.flaky_connect({0, 1, 2}), mode=self.mode, rng=ScriptedRandom(),
                              newnym=lambda: sig.append(1))
        res = f.run()
        self.assertEqual(res.status, "imported")
        self.assertEqual(sig, [1])

    def test_two_timeouts_are_not_enough(self):
        sig = []
        f = self.with_connect(self.flaky_connect({0, 1}), mode=self.mode, rng=ScriptedRandom(),
                              newnym=lambda: sig.append(1))
        f.run()
        self.assertEqual(sig, [])

    def test_timeouts_with_successes_between_them_never_add_up(self):
        sig = []
        f = self.with_connect(self.flaky_connect({0, 1, 3, 4, 6, 7, 9, 10}), mode=self.mode, rng=ScriptedRandom(),
                              newnym=lambda: sig.append(1))
        f.run()
        self.assertEqual(sig, [])

    def test_six_in_a_row_with_enough_retries_send_one_signal_per_three(self):
        sig = []
        f = self.with_connect(self.flaky_connect(set(range(6))), mode=self.mode, rng=ScriptedRandom(), retries=6,
                              newnym=lambda: sig.append(1))
        f.run()
        self.assertEqual(sig, [1, 1])

    def test_a_refused_connection_is_not_a_timeout(self):
        sig = []
        real = functools.partial(socks5.connect, ("127.0.0.1", self.socks.port))
        n = {"n": 0}

        def connect(host, port):
            n["n"] += 1
            if n["n"] <= 3:
                raise ConnectionRefusedError("no")
            return real(host, port)
        self.with_connect(connect, mode=self.mode, rng=ScriptedRandom(), newnym=lambda: sig.append(1)).run()
        self.assertEqual(sig, [])

    def test_fast_mode_does_not_use_the_recovery_rule(self):
        sig = []
        self.with_connect(self.flaky_connect({0, 1, 2}), newnym=lambda: sig.append(1)).run()
        self.assertEqual(sig, [])

    def test_a_failing_signal_does_not_break_the_download(self):
        def boom():
            raise RuntimeError("controller gone")
        res = self.with_connect(self.flaky_connect({0, 1, 2}), mode=self.mode, rng=ScriptedRandom(), newnym=boom).run()
        self.assertEqual(res.status, "imported")

    def test_a_read_timeout_is_classed_as_a_timeout(self):
        class R(object):
            status, length = 200, 10

            def getheader(self, n):
                return None

            def read(self, n):
                raise socket.timeout("timed out")
        with self.assertRaises(Timeout):
            Response(None, R()).read(5)
        self.assertTrue(issubclass(Timeout, NetworkError))

    # -- guard state --
    def test_a_run_leaves_the_tor_data_directory_alone(self):
        tor = os.path.join(self.lib, ".library", "tor")
        write(os.path.join(tor, "state"), b"guard data")
        write(os.path.join(tor, "cached-microdesc-consensus"), b"x" * 10)
        self.slow(ScriptedRandom(sizes=[1] * 5)).run()
        self.assertEqual(read(os.path.join(tor, "state")), b"guard data")
        self.assertTrue(os.path.isfile(os.path.join(tor, "cached-microdesc-consensus")))
        lib2 = self.env.lib()                                                # also after a failed run
        tor2 = os.path.join(lib2, ".library", "tor")
        write(os.path.join(tor2, "state"), b"guard data")
        self.onion.overrides[self.url] = flip(self.data, 5)
        res = self.slow(lib=lib2).run()
        self.assertEqual(res.failed, [self.h[:8]])
        self.assertEqual(read(os.path.join(tor2, "state")), b"guard data")


class Newnym(unittest.TestCase):
    def manager(self):
        self.now = [100.0]
        m = TorManager("tor", "data", clock=lambda: self.now[0])
        m.controller = FakeController([100])
        return m

    def test_signal_goes_through_the_controller(self):
        m = self.manager()
        self.assertTrue(m.newnym())
        self.assertEqual(m.controller.signals, ["NEWNYM"])

    def test_at_most_one_signal_per_ten_seconds(self):
        m = self.manager()
        self.assertTrue(m.newnym())
        self.now[0] += 9
        self.assertFalse(m.newnym())
        self.now[0] += 2
        self.assertTrue(m.newnym())
        self.assertEqual(m.controller.signals, ["NEWNYM", "NEWNYM"])

    def test_without_a_controller_nothing_happens(self):
        m = TorManager("tor", "data")
        self.assertFalse(m.newnym())


class Validation(unittest.TestCase):
    def test_bad_values_are_refused(self):
        for args in ((0, 2, 2, 30), (3, 2, 2, 30), (1, 2, 30, 2), (1, 2, -1, 5), (1.5, 2, 2, 30), (True, 2, 2, 30),
                     (1, 2, 2, 1000), (1, 1000, 2, 30)):
            with self.assertRaises(ValueError, msg=str(args)):
                DownloadMode(*args)

    def test_average_rate_follows_the_numbers(self):
        self.assertAlmostEqual(SLOW.average_rate() / (1 << 20), 3.2, places=3)                     # 32 MiB per 10 s
        self.assertAlmostEqual(DownloadMode(1, 4, 2, 30).average_rate() / (1 << 20), 5.0 / 16.0, places=3)


if __name__ == "__main__":
    unittest.main()
