"""Consume-in-place imports and the public plan API (used by the online fetcher)."""
import os
import shutil
import unittest
from unittest import mock

from tests.helpers import Env, ATLAS, HIST, ROME, ALL_PATHS, BRIDGES_SIZE, write, read, snapshot
from libsync import importer, state
from libsync.errors import InsufficientSpace

TOTAL = 120 + 300 + 150 + 140 + 800 + 800 + 1500 + 2000 + 5000 + BRIDGES_SIZE
KW = dict(now=1700000000, reserve=0)


class Consume(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src = self.env.source()
        self.pack = self.env.build(source=self.src)

    def imp(self, lib, pack=None, **kw):
        kw = dict(KW, **kw)
        return importer.import_pack(lib, pack or self.pack, self.env.anchors, **kw)

    def test_consume_needs_no_extra_space_for_pack_files(self):
        lib = self.env.lib()
        pv = importer.preview_pack(lib, self.pack, self.env.anchors, free_bytes=0, consume=True, **KW)
        self.assertEqual(pv.need_bytes, 0)
        self.assertTrue(pv.fits)
        self.imp(lib, free_bytes=0, consume=True)
        self.assertEqual(sorted(state.load_state(lib)["have"]), sorted(ALL_PATHS))

    def test_default_still_needs_a_full_copy(self):
        lib = self.env.lib()
        with self.assertRaises(InsufficientSpace):
            self.imp(lib, free_bytes=TOTAL - 1)

    def test_consume_result_equals_copy_result(self):
        a, b = self.env.lib(), self.env.lib()
        self.imp(a)
        self.imp(b, consume=True)
        self.assertEqual(snapshot(a), snapshot(b))

    def test_files_are_not_corrupted_when_the_pack_is_deleted_afterwards(self):
        lib = self.env.lib()
        self.imp(lib, consume=True)
        want = snapshot(self.env.clone(lib))
        shutil.rmtree(self.pack)
        self.assertEqual(snapshot(lib), want)

    def test_falls_back_to_copying_when_links_are_unsupported(self):
        lib = self.env.lib()
        with mock.patch("os.link", side_effect=OSError("no links here")):
            with self.assertRaises(InsufficientSpace):
                self.imp(lib, free_bytes=0, consume=True)
            self.imp(lib, consume=True)
        self.assertEqual(sorted(state.load_state(lib)["have"]), sorted(ALL_PATHS))
        self.assertTrue(os.path.isdir(self.pack))                       # pack untouched

    def test_pack_survives_when_the_import_fails_before_the_journal(self):
        from libsync import faults

        class Boom(Exception):
            pass

        def hook(label):
            if label == "journal-tmp":
                raise Boom()
        self.addCleanup(faults.set_hook, None)
        lib = self.env.lib()
        before = sorted(os.listdir(os.path.join(self.pack, "store")))
        faults.set_hook(hook)
        with self.assertRaises(Boom):
            self.imp(lib, consume=True)
        faults.set_hook(None)
        importer.recover(lib)
        self.assertEqual(sorted(os.listdir(os.path.join(self.pack, "store"))), before)
        self.imp(lib, consume=True)
        self.assertEqual(sorted(state.load_state(lib)["have"]), sorted(ALL_PATHS))

    def test_local_duplicates_still_cost_space_in_consume_mode(self):
        lib, _ = self.env.installed(source=self.src)
        write(os.path.join(self.src, HIST, "modern", "ww2-copy.txt"), read(os.path.join(self.src, HIST, "modern", "ww2.txt")))
        v2 = self.env.build(source=self.src, version=2)
        shutil.rmtree(os.path.join(v2, "store"))
        pv = importer.preview_pack(lib, v2, self.env.anchors, free_bytes=10 ** 9, consume=True, **KW)
        self.assertEqual((pv.need_bytes, pv.missing_bytes), (len(read(os.path.join(self.src, HIST, "modern", "ww2.txt"))), 0))


class PlanApi(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src = self.env.source()

    def test_fresh_library_lists_every_file_to_fetch_in_priority_order(self):
        pack = self.env.build(source=self.src)
        shutil.rmtree(os.path.join(pack, "store"))
        pp = importer.plan_pack(self.env.lib(), pack, self.env.anchors, now=1700000000)
        self.assertTrue(pp.adopted)
        self.assertEqual(pp.version, 1)
        self.assertEqual(sum(s for _, s in pp.missing), TOTAL)
        self.assertEqual(pp.missing_bytes, TOTAL)
        self.assertEqual(len(set(h for h, _ in pp.missing)), len(pp.missing))
        types = [pp.manifest["collections"][c]["type"] for c in
                 [next(e["col"] for e in pp.manifest["files"] if e["h"] == h) for h, _ in pp.missing]]
        order = ["books", "data", "audio", "video"]
        self.assertEqual(types, sorted(types, key=order.index))

    def test_already_held_and_removed_files_are_not_listed(self):
        lib, _ = self.env.installed(source=self.src)
        write(os.path.join(self.src, HIST, "modern", "coldwar.txt"), "x" * 500)
        v2 = self.env.build(source=self.src, version=2)
        shutil.rmtree(os.path.join(v2, "store"))
        pp = importer.plan_pack(lib, v2, self.env.anchors, now=1700000000)
        self.assertEqual([s for _, s in pp.missing], [500])

    def test_older_pack_is_not_adopted(self):
        lib, _ = self.env.installed(source=self.src, version=2)
        old = self.env.build(source=self.src, version=1)
        pp = importer.plan_pack(lib, old, self.env.anchors, now=1700000000)
        self.assertFalse(pp.adopted)
        self.assertEqual(pp.version, 2)

    def test_deferred_atomic_collection_lists_only_what_is_not_held_locally(self):
        lib, _ = self.env.installed(source=self.src)
        write(os.path.join(self.src, ATLAS, "atlas-part1.bin"), "atlas one v2")
        v2 = self.env.build(source=self.src, version=2)
        shutil.rmtree(os.path.join(v2, "store"))
        pp = importer.plan_pack(lib, v2, self.env.anchors, now=1700000000)
        self.assertEqual(pp.deferred, [ATLAS])
        self.assertEqual([s for _, s in pp.missing], [len("atlas one v2")])      # part 2 is already here
        self.assertEqual(pp.missing_bytes, len("atlas one v2"))
        pv = importer.preview_pack(lib, v2, self.env.anchors, free_bytes=10 ** 9, **KW)
        self.assertEqual(pv.missing_bytes, len("atlas one v2"))


if __name__ == "__main__":
    unittest.main()
