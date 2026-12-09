"""The fetcher checks 2 MiB-style blocks as they arrive (tests use 64 KiB blocks) and falls back
silently to whole-file checking whenever the block list is missing or wrong."""
import hashlib
import os
import unittest

from tests.helpers import Env, NOW, read, sha, write
from libsync import build, check
from fetch.errors import HashMismatch
from .base import BIG, BIG_COL, Base
from .servers import FakeOnion, FakeSocks

BS = 65536
SIZE = 300000                       # 4 full blocks + a short one of 37856 bytes


def make_data(n, salt=0):
    return bytes(bytearray((i * 7 + (i >> 8) + salt) & 255 for i in range(n)))


def tags(data, bs=BS):
    return b"".join(hashlib.sha256(data[i:i + bs]).digest()[:16] for i in range(0, len(data), bs))


def flip(data, at):
    b = bytearray(data)
    b[at] ^= 1
    return bytes(b)


class Onion(FakeOnion):
    """FakeOnion plus: flaky {path: [times_left, bad_body]} serves a damaged body for that many requests."""

    def __init__(self, test, root):
        self.flaky = {}
        FakeOnion.__init__(self, test, root)

    def body_for(self, path):
        f = self.flaky.get(path)
        if f and f[0] > 0:
            f[0] -= 1
            return f[1]
        return FakeOnion.body_for(self, path)


class Blocks(Base, unittest.TestCase):
    def setUp(self):
        env = Env(self)
        src = env.source()
        self.data = make_data(SIZE)
        write(os.path.join(src, BIG_COL, "big.mp4"), self.data)
        self.env = env
        self.src = src
        self.pack = self.make_pack(src)
        self.serve(self.pack)
        self.lib = env.lib()
        e = env.entry(self.pack, BIG)
        self.h, self.url, self.blk = e["h"], "/store/" + e["h"], "/blocks/" + e["h"]
        self.part = os.path.join(self.lib, ".library", "fetch", "partial", self.h + ".part")

    def make_pack(self, src, block_size=BS):
        out = self.env.uniq("pack")
        build.build_pack(self.env.spec(1), src, self.env.key["signing"], self.env.deleg, out, block_size=block_size)
        return out

    def serve(self, pack):
        self.onion = Onion(self, pack)
        self.socks = FakeSocks(self, self.onion.port)

    def ranges(self, url=None):
        return [h.get("range") for p, h in self.onion.requests if p == (url or self.url)]

    def blocks_requests(self):
        return [p for p in self.onion.paths() if p.startswith("/blocks/")]

    def everything(self):
        """Bytes of every file in the pack: what a clean first download transfers."""
        return sum(e["size"] for e in self.env.manifest(self.pack)["files"])

    def installed_ok(self):
        self.assertEqual(read(os.path.join(self.lib, *BIG.split("/"))), self.data)
        self.assertTrue(check.verify_library(self.lib, self.env.anchors).clean)

    # -- the good path --
    def test_clean_download_fetches_the_list_once_and_finishes(self):
        res = self.fetcher().run()
        self.assertEqual(res.status, "imported")
        self.assertEqual(self.blocks_requests(), [self.blk])
        self.assertEqual(self.ranges(), [None])
        self.installed_ok()

    # -- bad block in the middle --
    def test_bad_block_is_found_at_that_block_and_only_it_is_refetched(self):
        self.onion.flaky[self.url] = [1, flip(self.data, 2 * BS + 10)]
        f = self.fetcher()
        res = f.run()
        self.assertEqual(res.status, "imported")
        self.assertEqual(self.ranges(), [None, "bytes=%d-" % (2 * BS)])
        # first try read 2 good blocks and the bad one, then only the rest: one block extra in total
        self.assertEqual(res.downloaded_bytes, self.everything() + BS)
        self.installed_ok()

    def test_bad_block_in_the_last_short_block(self):
        self.onion.flaky[self.url] = [1, flip(self.data, SIZE - 1)]
        res = self.fetcher().run()
        self.assertEqual(self.ranges(), [None, "bytes=%d-" % (4 * BS)])
        self.assertEqual(res.downloaded_bytes, self.everything() + (SIZE - 4 * BS))
        self.installed_ok()

    def test_bad_block_in_the_first_block(self):
        self.onion.flaky[self.url] = [1, flip(self.data, 5)]
        res = self.fetcher().run()
        self.assertEqual(self.ranges(), [None, None])
        self.assertEqual(res.downloaded_bytes, self.everything() + BS)
        self.installed_ok()

    def test_server_that_keeps_a_bad_block_is_given_up_after_three_tries_keeping_the_good_prefix(self):
        self.onion.overrides[self.url] = flip(self.data, 2 * BS + 10)
        res = self.fetcher().run()                                         # the other files arrive; this one is reported
        self.assertEqual((res.status, res.failed), ("partial", [self.h[:8]]))
        self.assertEqual(self.ranges(), [None, "bytes=%d-" % (2 * BS), "bytes=%d-" % (2 * BS)])
        self.assertEqual(os.path.getsize(self.part), 2 * BS)               # good prefix kept for the next run
        self.assertEqual(read(self.part), self.data[:2 * BS])
        del self.onion.overrides[self.url]                                 # next run resumes after the prefix
        self.onion.requests[:] = []
        self.fetcher().run()
        self.assertEqual(self.ranges(), ["bytes=%d-" % (2 * BS)])
        self.installed_ok()

    def test_no_sleep_is_needed_for_a_block_retry_but_cancel_still_works(self):
        from fetch.errors import Cancelled
        self.onion.flaky[self.url] = [1, flip(self.data, 2 * BS + 10)]
        sleeps = []
        self.fetcher(sleep=sleeps.append).run()
        self.assertEqual(sleeps, [])
        self.onion.requests[:] = []
        lib2 = self.env.lib()
        with self.assertRaises(Cancelled):
            self.fetcher(lib=lib2, cancel=lambda: len(self.store_requests()) >= 1).run()

    # -- resume --
    def test_resume_with_a_damaged_part_truncates_to_the_last_good_block(self):
        f = self.fetcher()
        f.fetch_metadata()
        os.makedirs(os.path.dirname(self.part))
        write(self.part, flip(self.data[:200000], 70000))                  # damage in block 1
        f.download_one(self.h, SIZE)
        self.assertEqual(self.ranges(), ["bytes=%d-" % BS])
        self.assertEqual(f.transferred, SIZE - BS)
        self.assertEqual(read(os.path.join(f.store, self.h)), self.data)

    def test_resume_off_a_block_boundary_restarts_from_the_previous_boundary(self):
        f = self.fetcher()
        f.fetch_metadata()
        os.makedirs(os.path.dirname(self.part))
        write(self.part, self.data[:100000])                               # good bytes, ends mid block 1
        f.download_one(self.h, SIZE)
        self.assertEqual(self.ranges(), ["bytes=%d-" % BS])
        self.assertEqual(read(os.path.join(f.store, self.h)), self.data)

    def test_resume_with_a_good_prefix_on_a_boundary_keeps_all_of_it(self):
        f = self.fetcher()
        f.fetch_metadata()
        os.makedirs(os.path.dirname(self.part))
        write(self.part, self.data[:3 * BS])
        f.download_one(self.h, SIZE)
        self.assertEqual(self.ranges(), ["bytes=%d-" % (3 * BS)])
        self.assertEqual(f.transferred, SIZE - 3 * BS)

    def test_part_that_is_complete_but_has_a_bad_block_is_cut_back(self):
        f = self.fetcher()
        f.fetch_metadata()
        os.makedirs(os.path.dirname(self.part))
        write(self.part, flip(self.data, SIZE - 3))
        f.download_one(self.h, SIZE)
        self.assertEqual(self.ranges(), ["bytes=%d-" % (4 * BS)])
        self.assertEqual(read(os.path.join(f.store, self.h)), self.data)

    def test_interrupted_download_resumes_on_a_block_boundary(self):
        self.onion.cut[self.url] = 150000
        res = self.fetcher().run()
        self.assertEqual(res.status, "imported")
        self.assertEqual(self.ranges(), [None, "bytes=%d-" % (2 * BS)])
        self.installed_ok()

    def test_server_that_ignores_range_is_handled_with_blocks_on(self):
        f = self.fetcher()
        f.fetch_metadata()
        os.makedirs(os.path.dirname(self.part))
        write(self.part, self.data[:2 * BS])
        self.onion.no_range = True
        f.download_one(self.h, SIZE)
        self.assertEqual(read(os.path.join(f.store, self.h)), self.data)

    # -- fallbacks: every one still updates, whole-file checking only --
    def assert_falls_back(self):
        res = self.fetcher().run()
        self.assertEqual(res.status, "imported")
        self.assertEqual(self.ranges(), [None])
        self.installed_ok()

    def test_missing_list_404(self):
        self.onion.missing.add(self.blk)
        self.assert_falls_back()

    def test_tampered_list(self):
        lst = read(os.path.join(self.pack, "blocks", self.h))
        self.onion.overrides[self.blk] = flip(lst, 3)
        self.assert_falls_back()

    def test_truncated_list(self):
        lst = read(os.path.join(self.pack, "blocks", self.h))
        self.onion.overrides[self.blk] = lst[:-16]
        self.assert_falls_back()

    def test_list_of_the_wrong_length(self):
        lst = read(os.path.join(self.pack, "blocks", self.h))
        self.onion.overrides[self.blk] = lst + b"\0" * 16
        self.assert_falls_back()

    def test_empty_list_and_junk_answer(self):
        self.onion.overrides[self.blk] = b""
        self.assert_falls_back()

    def test_wrong_bh_in_the_signed_manifest(self):
        self.env.rewrite_manifest(self.pack, lambda m: [f.update({"bh": "0" * 64}) for f in m["files"] if "bh" in f])
        self.assert_falls_back()

    def test_malformed_fields_in_the_signed_manifest(self):
        for bs, bh in ((0, "0" * 64), (-5, "0" * 64), ("x", "0" * 64), (True, "0" * 64), (BS, "zz"), (BS, 5), (BS, None)):
            lib = self.env.lib()
            pack = self.env.clone(self.pack)
            self.env.rewrite_manifest(pack, lambda m: [f.update({"bs": bs, "bh": bh}) for f in m["files"] if "bh" in f])
            self.serve(pack)
            res = self.fetcher(lib=lib).run()
            self.assertEqual(res.status, "imported", (bs, bh))
            self.assertEqual(read(os.path.join(lib, *BIG.split("/"))), self.data)

    def test_fallback_with_a_bad_file_still_ends_in_the_old_hash_mismatch(self):
        self.onion.missing.add(self.blk)
        self.onion.overrides[self.url] = flip(self.data, 5)
        res = self.fetcher().run()
        self.assertEqual((res.status, res.failed), ("partial", [self.h[:8]]))
        self.assertEqual(len(self.ranges()), 3)                            # 1 try + refetches=2, as before

    def test_a_list_for_a_file_without_fields_is_never_requested(self):
        self.fetcher().run()
        self.assertEqual(self.blocks_requests(), [self.blk])               # the small sample files have no list

    # -- the whole-file hash stays the authority --
    def test_list_built_wrongly_but_matching_the_bad_file_is_rejected_by_the_whole_file_hash(self):
        bad = flip(self.data, 100000)
        lst = tags(bad)
        self.onion.overrides[self.url] = bad
        self.onion.overrides[self.blk] = lst
        self.env.rewrite_manifest(self.pack, lambda m: [f.update({"bh": sha(lst)}) for f in m["files"] if "bh" in f])
        res = self.fetcher().run()
        self.assertEqual((res.status, res.failed), ("partial", [self.h[:8]]))
        self.assertEqual(len(self.ranges()), 3)                            # all blocks passed; the end check failed
        self.assertFalse(os.path.exists(self.part))

    # -- sizes around the block edge, end to end --
    def test_edge_sizes_end_to_end(self):
        env = Env(self)
        src = env.source()
        sizes = {"a0.bin": 0, "a1.bin": 1, "exact.bin": BS, "plus1.bin": BS + 1, "multi.bin": 3 * BS,
                 "multi1.bin": 3 * BS + 1}
        want = {}
        for name, n in sizes.items():
            want[name] = make_data(n, salt=n % 11)
            write(os.path.join(src, BIG_COL, name), want[name])
        self.env = env
        pack = self.make_pack(src)
        self.serve(pack)
        lib = env.lib()
        res = self.fetcher(lib=lib).run()
        self.assertEqual(res.status, "imported")
        for name, data in want.items():
            self.assertEqual(read(os.path.join(lib, "Video", "480p", name)), data, name)
        self.assertEqual(sorted(self.blocks_requests()),
                         sorted("/blocks/" + env.entry(pack, "Video/480p/" + n)["h"]
                                for n in ("plus1.bin", "multi.bin", "multi1.bin")))
        self.assertTrue(check.verify_library(lib, env.anchors).clean)

    # -- older publishers --
    def test_pack_built_without_block_fields_behaves_exactly_as_before(self):
        pack = self.make_pack(self.src, block_size=None)
        self.serve(pack)
        self.onion.cut[self.url] = 100000
        res = self.fetcher().run()
        self.assertEqual(res.status, "imported")
        self.assertEqual(self.blocks_requests(), [])
        self.assertEqual(self.ranges(), [None, "bytes=100000-"])
        self.installed_ok()
