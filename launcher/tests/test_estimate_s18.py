"""The preview after an interrupted download counts only what is still to fetch (bytes already held in partial files the
download would resume are left out of the size and of the space needed), and never less than that."""
import os
import unittest

from launcher.tests import test_modes_s12 as modes
from libsync import importer
from launcher.tests.support import H

MIB, SIZE = modes.MIB, modes.SIZE


class Harness(object):
    """Flow's drive, fake onion and launcher, without Flow's own tests."""
    setUp, launcher, ranges = modes.Flow.setUp, modes.Flow.launcher, modes.Flow.ranges


class Interrupted(Harness, unittest.TestCase):
    def part_path(self):
        return os.path.join(self.L.config.library, ".library", "fetch", "partial", self.h + ".part")

    def setUp(self):
        modes.Flow.setUp(self)
        self.L = self.launcher()
        self.full = self.L.online_preview().value             # nothing held yet

    def hold(self, data):
        os.makedirs(os.path.dirname(self.part_path()), exist_ok=True)
        H.write(self.part_path(), data)

    def preview(self):
        r = self.L.online_preview()
        self.assertTrue(r.ok, r.error and r.error.detail)
        return r.value

    def test_the_first_preview_counts_everything(self):
        self.assertGreaterEqual(self.full.view.missing_bytes, SIZE)

    def test_only_the_remainder_is_shown_after_an_interruption(self):
        self.hold(self.data[:3 * MIB + 1000])                   # one whole 2 MiB block held, the next one cut short
        plan = self.preview()
        self.assertEqual(plan.view.missing_bytes, self.full.view.missing_bytes - 2 * MIB)
        self.assertIn(self.L.t.size(plan.view.missing_bytes), plan.view.lines[0])
        self.assertNotIn(self.L.t.size(self.full.view.missing_bytes), plan.view.lines[0])

    def test_a_corrupt_partial_counts_in_full(self):
        bad = bytearray(self.data[:3 * MIB])
        bad[10] ^= 1                                            # the first block is damaged: restarts from zero
        self.hold(bytes(bad))
        self.assertEqual(self.preview().view.missing_bytes, self.full.view.missing_bytes)

    def test_a_partial_longer_than_its_file_counts_in_full(self):
        self.hold(self.data + b"x")
        self.assertEqual(self.preview().view.missing_bytes, self.full.view.missing_bytes)

    def test_less_than_a_block_is_not_subtracted(self):
        self.hold(self.data[:2 * MIB - 1])
        self.assertEqual(self.preview().view.missing_bytes, self.full.view.missing_bytes)

    def test_previewing_twice_does_not_subtract_twice(self):
        self.hold(self.data[:3 * MIB + 1000])
        first = self.preview().view.missing_bytes
        self.assertEqual(self.preview().view.missing_bytes, first)

    def test_the_slow_estimate_uses_the_remainder_too(self):
        from fetch.downloader import FLOOR_RATE
        from launcher.model import duration_text
        self.fetcher.slow_rate = lambda: 1000.0                 # slow enough that the one-minute floor hides nothing
        before = self.preview()
        self.hold(self.data[:4 * MIB + 5])
        plan = self.preview()
        rest = before.view.missing_bytes - 4 * MIB
        self.assertEqual(plan.view.missing_bytes, rest)
        self.assertIn(duration_text(rest / 1000.0 + rest / float(FLOOR_RATE)), plan.slow_text)
        self.assertNotEqual(plan.slow_text, before.slow_text)

    def fit_at(self, free):
        self.L._free = free
        return self.preview()

    def test_the_space_check_uses_the_remainder_but_still_fails_when_it_should(self):
        tight = self.full.view.need_bytes + self.full.view.missing_bytes + importer.DEFAULT_RESERVE - 1     # one byte short of the whole download
        self.assertFalse(self.fit_at(tight).view.fits)
        self.hold(self.data[:3 * MIB + 1000])                   # 2 MiB of it is on the drive already
        plan = self.fit_at(tight)
        self.assertTrue(plan.view.fits)
        self.assertEqual(plan.view.shortfall, 0)
        short = self.full.view.need_bytes + self.full.view.missing_bytes - 2 * MIB + importer.DEFAULT_RESERVE - 1
        again = self.fit_at(short)
        self.assertFalse(again.view.fits)
        self.assertEqual(again.view.shortfall, 1)

    def test_a_partial_that_restarts_gets_no_credit_in_the_space_check(self):
        tight = self.full.view.need_bytes + self.full.view.missing_bytes + importer.DEFAULT_RESERVE - 1
        bad = bytearray(self.data[:3 * MIB])
        bad[10] ^= 1
        self.hold(bytes(bad))
        plan = self.fit_at(tight)
        self.assertFalse(plan.view.fits)
        self.assertEqual(plan.view.shortfall, 1)

    def test_the_download_still_works_and_the_authoritative_check_is_unchanged(self):
        self.hold(self.data[:3 * MIB + 1000])
        plan = self.preview()
        done = self.L.online_apply(plan)
        self.assertTrue(done.ok, done.error and done.error.detail)
        with open(os.path.join(self.L.config.library, "Video", "480p", "big.mp4"), "rb") as f:
            self.assertEqual(f.read(), self.data)
        self.assertEqual(self.ranges()[0], "bytes=%d-" % (2 * MIB))


class SlowLine(Harness, unittest.TestCase):
    def test_the_preview_line_adds_transfer_time_to_the_pauses(self):
        from fetch.downloader import SLOW
        from launcher.model import duration_text
        L = self.launcher({"mode": "slow"})
        self.fetcher.fetcher_kwargs = {}
        r = L.online_preview()
        miss = r.value.view.missing_bytes
        want = miss / SLOW.average_rate() + miss / float(self.fetcher.transfer_rate())
        self.assertIn(duration_text(want), r.value.slow_text)
        self.assertGreater(want, miss / SLOW.average_rate())

    def test_the_estimate_follows_a_lower_measured_speed(self):
        L = self.launcher()
        r = L.online_preview()
        miss = r.value.view.missing_bytes
        self.fetcher.fetcher._measured = 1000.0
        L._offer_modes(r.value, type("P", (), {"missing_bytes": miss})(), miss)
        from launcher.model import duration_text
        self.assertIn(duration_text(miss / self.fetcher.slow_rate() + miss / 1000.0), r.value.slow_text)


if __name__ == "__main__":
    unittest.main()
