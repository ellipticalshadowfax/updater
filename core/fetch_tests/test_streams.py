"""Parallel streams (fast mode only): a worker pool over one ordered queue, each worker with its own connection and its
own SOCKS credentials, against the fake onion and the fake SOCKS proxy. Every run is bounded by a timeout so a
deadlock fails the test instead of hanging the suite."""
import collections
import errno
import hashlib
import os
import threading
import unittest
from unittest import mock

from tests.helpers import Env, NOW, content_files, write
from fetch import downloader, socks5
from fetch.downloader import Fetcher, MAX_STREAMS, SLOW, clamp_streams, _Pool
from fetch.errors import Cancelled, NetworkError
from libsync import endpoints as ep
from libsync import importer
from .base import BIG_COL, ONION, Base
from .servers import FakeSocks
from .servers_s12 import RangeOnion
from .test_scale_s16 import Rearm

FILES = 8
SIZE = 40000


def many_source(env):
    src = env.source()
    datas = {}
    for i in range(FILES):
        data = bytes(bytearray(((i + 1) * 31 + j * 7 + (j >> 8)) & 255 for j in range(SIZE + i * 1000)))
        write(os.path.join(src, BIG_COL, "f%d.mp4" % i), data)
        datas[i] = data
    return src, datas


class GateOnion(Rearm):
    """The first `gate` store requests wait for each other (so N workers really run at once), whatever the speed."""

    def __init__(self, test, root):
        self.gate, self.seen, self.barrier = 0, 0, None
        Rearm.__init__(self, test, root)

    def arm(self, n):
        self.gate, self.seen, self.barrier = n, 0, threading.Barrier(n)

    def handle(self, h):
        if self.barrier is not None and h.path.startswith("/store/"):
            with self.lock:
                self.seen += 1
                wait = self.seen <= self.gate
            if wait:
                try:
                    self.barrier.wait(10)
                except threading.BrokenBarrierError:
                    pass
        Rearm.handle(self, h)


def bounded(test, fn, timeout=30):
    """fn() in a thread; (result, exception). Fails the test when it does not finish: a deadlock."""
    out = {}

    def go():
        try:
            out["r"] = fn()
        except BaseException as e:
            out["e"] = e
    t = threading.Thread(target=go)
    t.daemon = True
    t.start()
    t.join(timeout)
    test.assertFalse(t.is_alive(), "the download did not finish (deadlock?)")
    return out.get("r"), out.get("e")


def streams_alive():
    return [t for t in threading.enumerate() if t.name.startswith("fetch-stream")]


class Streams(Base, unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src, self.datas = many_source(self.env)
        self.pack = self.env.build(source=self.src, version=1)
        self.onion = GateOnion(self, self.pack)
        self.socks = FakeSocks(self, self.onion.port)
        self.lib = self.env.lib()
        self.hashes = [hashlib.sha256(self.datas[i]).hexdigest() for i in range(FILES)]

    def tearDown(self):
        self.assertEqual(streams_alive(), [])

    def auths(self):
        return [a for a in self.socks.auths if a is not None]


class Setting(unittest.TestCase):
    def test_streams_are_clamped_and_validated(self):
        self.assertEqual([clamp_streams(v) for v in (-3, 0, 1, 2, 4, 5, 99)], [1, 1, 1, 2, 4, 4, 4])
        self.assertEqual(MAX_STREAMS, 4)
        for bad in (True, "2", 1.5, None):
            with self.assertRaises(ValueError):
                clamp_streams(bad)

    def test_the_default_is_one_and_the_constructor_clamps(self):
        a = Fetcher("/nonexistent", None, None, ONION)
        self.assertEqual(a.streams, 1)
        self.assertEqual(Fetcher("/nonexistent", None, None, ONION, streams=9).streams, 4)
        with self.assertRaises(ValueError):
            Fetcher("/nonexistent", None, None, ONION, streams="3")

    def test_slow_mode_and_one_file_never_use_more_than_one(self):
        f = Fetcher("/nonexistent", None, None, ONION, streams=4, mode=SLOW)
        self.assertEqual(f._stream_count(100), 1)
        g = Fetcher("/nonexistent", None, None, ONION, streams=4)
        self.assertEqual((g._stream_count(100), g._stream_count(2), g._stream_count(0)), (4, 2, 1))


class SocksAuth(Base, unittest.TestCase):
    def setUp(self):
        self.setup_world()

    def test_credentials_reach_the_proxy_and_are_optional(self):
        for auth in (("user", "secret"), None):
            s = socks5.connect(("127.0.0.1", self.socks.port), ONION, 80, auth=auth)
            s.close()
        for _ in range(100):
            if len(self.socks.auths) == 2:
                break
            threading.Event().wait(0.02)
        self.assertEqual(sorted(self.socks.auths, key=str), sorted([("user", "secret"), None], key=str))


class Parallel(Streams):
    def test_four_streams_use_four_connections_with_four_credentials(self):
        self.onion.arm(4)
        f = self.fetcher(streams=4)
        res, err = bounded(self, f.run)
        self.assertIsNone(err)
        self.assertEqual(res.status, "imported")
        au = self.auths()
        self.assertEqual(len(au), 4, self.socks.auths)
        self.assertEqual(len(set(u for u, _ in au)), 4)
        self.assertEqual(len(set(p for _, p in au)), 4)
        self.assertEqual(len([a for a in self.socks.auths if a is None]), 1)      # the list of files: one plain connection
        for fh in self.hashes:
            self.assertEqual(self.store_requests().count("/store/" + fh), 1)         # no file given out twice

    def test_the_library_is_identical_to_a_single_stream(self):
        lib1, lib4 = self.env.lib(), self.lib
        r1, e1 = bounded(self, self.fetcher(lib=lib1, streams=1).run)
        self.onion.arm(4)
        r4, e4 = bounded(self, self.fetcher(lib=lib4, streams=4).run)
        self.assertIsNone(e1)
        self.assertIsNone(e4)
        self.assertEqual(content_files(lib1), content_files(lib4))
        self.assertEqual((r1.status, r1.needed_files, r1.downloaded_bytes), (r4.status, r4.needed_files, r4.downloaded_bytes))
        self.assertEqual(r1.failed, r4.failed)

    def test_one_stream_is_one_plain_connection_as_before(self):
        f = self.fetcher(streams=1)
        res, err = bounded(self, f.run)
        self.assertIsNone(err)
        self.assertEqual(self.auths(), [])

    def test_progress_is_the_aggregate_and_never_goes_back(self):
        self.onion.arm(4)
        got = []
        lock = threading.Lock()

        def progress(phase, done, total):
            if phase == "download":
                with lock:
                    got.append((done, total))
        with mock.patch.object(downloader, "PROGRESS_INTERVAL", 0):
            f = self.fetcher(streams=4, progress=progress)
            res, err = bounded(self, f.run)
        self.assertIsNone(err)
        done = [d for d, _t in got]
        self.assertGreater(len(done), 8)
        self.assertEqual(done, sorted(done))
        self.assertEqual(done[-1], f.transferred)
        self.assertEqual(f.transferred, res.downloaded_bytes)
        self.assertEqual(len(set(t for _d, t in got)), 1)
        self.assertEqual(done[-1], got[-1][1])                                         # every needed byte was counted once

    def test_the_verified_record_covers_the_files_of_all_workers(self):
        self.onion.arm(4)
        f = self.fetcher(streams=4)
        f.fetch_metadata()
        f.stage_metadata()
        pv = importer.preview_pack(self.lib, f.pack, self.env.anchors, now=NOW, free_bytes=10 ** 9, reserve=0, consume=True)
        pp = importer.plan_pack(self.lib, f.meta, self.env.anchors, now=NOW)
        _r, err = bounded(self, lambda: f.download_needed(pp.missing, pv, man=pp.manifest))
        self.assertIsNone(err)
        want = set(h for h, _s in pp.missing)
        self.assertEqual(set(f._verified), want)
        self.assertGreaterEqual(len(want), FILES)
        self.assertTrue(os.path.isfile(os.path.join(f.pack, importer.VERIFIED)))
        res = importer.import_pack(self.lib, f.pack, self.env.anchors, now=NOW, free_bytes=10 ** 9, reserve=0, consume=True)
        self.assertTrue(res)

    def test_a_flaky_files_retry_does_not_hold_up_the_others(self):
        self.onion.arm(4)
        self.onion.cut_at["/store/" + self.hashes[1]] = 10000                    # one answer dies half way, once
        f = self.fetcher(streams=4)
        res, err = bounded(self, f.run)
        self.assertIsNone(err)
        self.assertEqual((res.status, res.failed), ("imported", []))
        self.assertGreater(self.store_requests().count("/store/" + self.hashes[1]), 1)
        for i in range(FILES):
            with open(os.path.join(self.lib, "Video", "480p", "f%d.mp4" % i), "rb") as fh:
                self.assertEqual(fh.read(), self.datas[i])

    def test_the_failed_list_is_the_same_as_with_one_stream(self):
        bad = [self.hashes[6], self.hashes[2]]
        for h in bad:
            self.onion.always_cut["/store/" + h] = 0
        out = []
        for n in (1, 4):
            lib = self.env.lib()
            f = self.fetcher(lib=lib, streams=n, retries=0)
            res, err = bounded(self, f.run)
            self.assertIsNone(err)
            out.append((res.status, res.failed, f.failed, type(f.failure)))
        self.assertEqual(out[0], out[1])
        self.assertEqual(len(out[0][1]), 2)
        self.assertEqual(out[0][0], "partial")

    def test_a_run_of_failed_files_stops_everything_with_that_files_error(self):
        for h in self.hashes:
            self.onion.always_cut["/store/" + h] = 0
        f = self.fetcher(streams=4, retries=0)
        f.fetch_metadata()
        f.stage_metadata()
        pv = importer.preview_pack(self.lib, f.pack, self.env.anchors, now=NOW, free_bytes=10 ** 9, reserve=0, consume=True)
        pp = importer.plan_pack(self.lib, f.meta, self.env.anchors, now=NOW)
        _r, err = bounded(self, lambda: f.download_needed(pp.missing, pv, man=pp.manifest))
        self.assertIsInstance(err, NetworkError)
        self.assertGreaterEqual(len(f.failed), downloader.MAX_FAILED_STREAK)
        self.assertIs(f.failure.__class__, err.__class__)
        order = [h[:8] for h, _s in pp.missing]
        self.assertEqual(f.failed, sorted(f.failed, key=order.index))               # in the order of the file list

    def test_unavailable_files_are_reported_in_manifest_order(self):
        self.onion.missing.update("/store/" + self.hashes[i] for i in (5, 1))
        got = []
        for n in (1, 4):
            lib = self.env.lib()
            f = self.fetcher(lib=lib, streams=n)
            f.fetch_metadata()
            f.stage_metadata()
            pv = importer.preview_pack(lib, f.pack, self.env.anchors, now=NOW, free_bytes=10 ** 9, reserve=0, consume=True)
            pp = importer.plan_pack(lib, f.meta, self.env.anchors, now=NOW)
            un, err = bounded(self, lambda: f.download_needed(pp.missing, pv, man=pp.manifest))
            self.assertIsNone(err)
            got.append(un)
        self.assertEqual(got[0], got[1])
        self.assertEqual(sorted(got[0]), sorted(self.hashes[i][:8] for i in (5, 1)))

    def test_cancel_stops_all_workers_and_the_next_run_resumes(self):
        self.onion.arm(4)
        stop = threading.Event()
        f = self.fetcher(streams=4, cancel=stop.is_set)
        orig = f._transfer.__func__

        def transfer(self_, h, size, part, have, end, hasher, tags, bs):
            if len(self.store_requests()) >= 6:
                stop.set()
            return orig(self_, h, size, part, have, end, hasher, tags, bs)
        with mock.patch.object(Fetcher, "_transfer", transfer):
            _r, err = bounded(self, f.run)
        self.assertIsInstance(err, Cancelled)
        self.assertEqual(streams_alive(), [])
        res, err = bounded(self, self.fetcher(streams=1).run)                    # what arrived is kept and resumed
        self.assertIsNone(err)
        self.assertEqual(res.status, "imported")
        fresh, err = bounded(self, self.fetcher(lib=self.env.lib(), streams=1).run)
        self.assertLess(res.downloaded_bytes, fresh.downloaded_bytes)

    def test_a_full_disk_stops_everyone_and_raises_the_same_error(self):
        errs = []
        for n in (1, 4):
            calls, lock = [0], threading.Lock()
            orig = Fetcher._transfer

            def transfer(self_, *a, **k):
                with lock:
                    calls[0] += 1
                    n_ = calls[0]
                if n_ >= 3:
                    raise OSError(errno.ENOSPC, "No space left on device")
                return orig(self_, *a, **k)
            with mock.patch.object(Fetcher, "_transfer", transfer):
                _r, err = bounded(self, self.fetcher(lib=self.env.lib(), streams=n).run)
            errs.append(err)
            self.assertEqual(streams_alive(), [])
        self.assertIsInstance(errs[0], OSError)
        self.assertEqual((type(errs[0]), errs[0].errno), (type(errs[1]), errs[1].errno))

    def test_a_bug_in_one_worker_does_not_deadlock_the_rest(self):
        orig = Fetcher._download_one

        def boom(self_, h, size):
            if h == self.hashes[3]:
                raise RuntimeError("boom")
            return orig(self_, h, size)
        with mock.patch.object(Fetcher, "_download_one", boom):
            _r, err = bounded(self, self.fetcher(streams=4).run)
        self.assertIsInstance(err, RuntimeError)


class SlowStaysSingle(Streams):
    def test_slow_mode_with_four_streams_is_one_plain_connection(self):
        f = self.fetcher(streams=4, mode=SLOW, rng=__import__("fetch_tests.servers_s12", fromlist=["x"]).ScriptedRandom(
            sizes=[1] * 50, delays=[0] * 50))
        res, err = bounded(self, f.run)
        self.assertIsNone(err)
        self.assertEqual(res.status, "imported")
        self.assertEqual(self.auths(), [])
        self.assertEqual(f._pool, None)
        self.assertEqual(streams_alive(), [])


class EndpointMoves(Streams):
    def test_a_switch_applies_to_all_workers_and_does_not_race_ahead(self):
        eps = [ep.Endpoint(ep.ONION, "%s%d.onion" % ("a" * 55, i), 80) for i in range(3)]
        f = self.fetcher(endpoints=eps)
        pool = _Pool(f, [])
        w1, w2 = f._worker(pool), f._worker(pool)
        self.assertTrue(w1._switch())                           # the first connection: endpoint 0
        self.assertTrue(w2._switch())                           # joins it, does not move on
        self.assertEqual((w1._i, w2._i, pool.i), (0, 0, 0))
        self.assertTrue(w1._switch())                           # endpoint 0 failed for w1: everyone goes to 1
        self.assertEqual((w1._i, pool.i), (1, 1))
        self.assertTrue(w2._switch())                           # w2 failed on 0 too, a moment later: follows, not 2
        self.assertEqual((w2._i, pool.i), (1, 1))
        self.assertTrue(w2._switch())                           # failing on 1 as well: now it is the one that moves on
        self.assertEqual((w2._i, pool.i), (2, 2))
        self.assertFalse(w2._switch())                          # nothing left
        self.assertEqual(pool.i, 2)

    def test_each_worker_has_its_own_credentials_and_counters(self):
        f = self.fetcher()
        pool = _Pool(f, [])
        a, b = f._worker(pool), f._worker(pool)
        self.assertIsNot(a._connect, b._connect)
        self.assertIsNot(a._verified, b._verified)
        self.assertEqual((a._moved, a._timeouts), (0, 0))
        a._count(10)
        b._count(5)
        self.assertEqual(pool.transferred, 15)


if __name__ == "__main__":
    unittest.main()
