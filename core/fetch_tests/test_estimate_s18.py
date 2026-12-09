"""What the preview may say about an unfinished download: which bytes of the partial files a download would keep,
and the transfer speed the time estimate assumes."""
import os
import unittest

from tests.helpers import Env, read, write
from fetch.downloader import FLOOR_RATE, RATE_SAMPLE_MIN
from libsync import build
from .base import BIG, BIG_COL, Base
from .servers import FakeSocks
from .test_blocks_s11b import BS, SIZE, Onion, flip, make_data


class PartialBytes(Base, unittest.TestCase):
    def setUp(self):
        env = Env(self)
        src = env.source()
        self.data = make_data(SIZE)                                  # 4 full 64 KiB blocks and a short one
        write(os.path.join(src, BIG_COL, "big.mp4"), self.data)
        self.env, self.src = env, src
        self.pack = env.uniq("pack")
        build.build_pack(env.spec(1), src, env.key["signing"], env.deleg, self.pack, block_size=BS)
        self.onion = Onion(self, self.pack)
        self.socks = FakeSocks(self, self.onion.port)
        self.lib = env.lib()
        self.h = env.entry(self.pack, BIG)["h"]
        self.part = os.path.join(self.lib, ".library", "fetch", "partial", self.h + ".part")
        self.f = self.fetcher()
        self.f.fetch_metadata()

    def hold(self, data):
        os.makedirs(os.path.dirname(self.part), exist_ok=True)
        write(self.part, data)

    def counted(self):
        return self.f.partial_bytes([(self.h, SIZE)])

    def test_no_partial_file_counts_nothing(self):
        self.assertEqual(self.counted(), 0)
        self.assertEqual(self.f.partial_bytes([]), 0)

    def test_whole_good_blocks_count_and_the_tail_of_a_block_does_not(self):
        self.hold(self.data[:3 * BS])
        self.assertEqual(self.counted(), 3 * BS)
        self.hold(self.data[:100000])                                # ends in the middle of block 1
        self.assertEqual(self.counted(), BS)

    def test_less_than_one_block_counts_nothing(self):
        self.hold(self.data[:BS - 1])
        self.assertEqual(self.counted(), 0)

    def test_a_damaged_block_ends_the_count_there(self):
        self.hold(flip(self.data[:200000], 70000))                   # damage in block 1
        self.assertEqual(self.counted(), BS)
        self.hold(flip(self.data[:200000], 10))                      # damage in block 0
        self.assertEqual(self.counted(), 0)

    def test_a_partial_longer_than_its_file_restarts_so_counts_nothing(self):
        self.hold(self.data + b"x")
        self.assertEqual(self.counted(), 0)

    def test_a_complete_partial_counts_all_of_it(self):
        self.hold(self.data)
        self.assertEqual(self.counted(), SIZE)

    def test_counting_changes_nothing_on_disk_and_twice_gives_the_same(self):
        self.hold(flip(self.data[:200000], 70000))
        self.assertEqual((self.counted(), self.counted()), (BS, BS))
        self.assertEqual(os.path.getsize(self.part), 200000)         # not cut back: only the download does that

    def test_the_download_then_transfers_exactly_what_was_not_counted(self):
        for held in (self.data[:3 * BS], self.data[:100000], flip(self.data[:200000], 70000), self.data[:5]):
            f = self.fetcher()
            f.fetch_metadata()
            self.hold(held)
            kept = f.partial_bytes([(self.h, SIZE)])
            f.download_one(self.h, SIZE)
            self.assertEqual(f.transferred, SIZE - kept)
            self.assertEqual(read(os.path.join(f.store, self.h)), self.data)
            os.remove(os.path.join(f.store, self.h))

    def test_without_a_block_list_the_whole_partial_is_kept_as_the_download_does(self):
        self.onion.overrides["/blocks/" + self.h] = b"junk"
        self.hold(self.data[:100000])
        kept = self.counted()
        self.f.download_one(self.h, SIZE)
        self.assertEqual((kept, self.f.transferred), (100000, SIZE - 100000))


class Rate(Base, unittest.TestCase):
    def setUp(self):
        self.setup_world()

    def measured(self, step, size):
        ticks = iter(range(0, 10 ** 6, step))
        f = self.fetcher(clock=lambda: next(ticks))
        f._get_small = lambda name, limit: b"x" * size
        f.fetch_metadata()
        return f

    def test_without_a_measurement_it_is_the_floor(self):
        self.assertEqual(self.fetcher().transfer_rate(), FLOOR_RATE)
        self.assertEqual(FLOOR_RATE, 100 * 1024)

    def test_a_real_manifest_fetch_is_too_small_to_measure_from(self):
        f = self.fetcher()
        f.fetch_metadata()
        self.assertLess(os.path.getsize(os.path.join(f.meta, "manifest.json")), RATE_SAMPLE_MIN)
        self.assertEqual(f.transfer_rate(), FLOOR_RATE)

    def test_a_slower_measured_speed_wins(self):
        f = self.measured(step=10, size=RATE_SAMPLE_MIN)             # 10 s for the manifest: 25.6 KiB/s
        self.assertAlmostEqual(f.transfer_rate(), RATE_SAMPLE_MIN / 10.0)

    def test_a_faster_measured_speed_never_beats_the_floor(self):
        self.assertEqual(self.measured(step=1, size=RATE_SAMPLE_MIN * 8).transfer_rate(), FLOOR_RATE)

    def test_a_small_sample_is_ignored(self):
        self.assertEqual(self.measured(step=100, size=RATE_SAMPLE_MIN - 1).transfer_rate(), FLOOR_RATE)


if __name__ == "__main__":
    unittest.main()
