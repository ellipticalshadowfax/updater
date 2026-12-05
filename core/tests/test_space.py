import os
import shutil
import unittest

from tests.helpers import Env, HIST, ROME, GREECE, WW2, INTRO, LESSON, ALL_PATHS, BRIDGES_SIZE, write, read, snapshot
from libsync import importer, library, state
from libsync.errors import InsufficientSpace

TOTAL = 120 + 300 + 150 + 140 + 800 + 800 + 1500 + 2000 + 5000 + BRIDGES_SIZE


class Preview(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src = self.env.source()
        self.pack = self.env.build(source=self.src)

    def prev(self, lib, pack=None, **kw):
        kw.setdefault("now", 1700000000)
        kw.setdefault("free_bytes", 10 ** 9)
        kw.setdefault("reserve", 0)
        return importer.preview_pack(lib, pack or self.pack, self.env.anchors, **kw)

    def test_fresh_drive(self):
        lib = self.env.lib()
        pv = self.prev(lib, free_bytes=TOTAL + 10)
        self.assertEqual((pv.need_bytes, pv.missing_bytes, pv.free_bytes), (TOTAL, 0, TOTAL + 10))
        self.assertTrue(pv.fits)
        self.assertEqual(pv.shortfall, 0)

    def test_manifest_only_pack_previews_the_download_size(self):
        shutil.rmtree(os.path.join(self.pack, "store"))
        pv = self.prev(self.env.lib())
        self.assertEqual((pv.need_bytes, pv.missing_bytes), (0, TOTAL))
        self.assertEqual(pv.download_bytes, TOTAL)

    def test_preview_changes_nothing(self):
        lib = self.env.lib()
        self.prev(lib)
        self.assertEqual(os.listdir(lib), [])
        lib2, _ = self.env.installed(source=self.src)
        before = snapshot(lib2)
        self.prev(lib2)
        self.assertEqual(snapshot(lib2), before)

    def test_already_present_files_cost_nothing(self):
        lib, _ = self.env.installed(source=self.src)
        write(os.path.join(self.src, HIST, "modern", "coldwar.txt"), "x" * 500)
        pv = self.prev(lib, self.env.build(source=self.src, version=2))
        self.assertEqual(pv.need_bytes, 500)

    def test_renames_cost_nothing(self):
        lib, _ = self.env.installed(source=self.src)
        os.rename(os.path.join(self.src, HIST, "modern", "ww2.txt"), os.path.join(self.src, HIST, "ww2.txt"))
        v2 = self.env.build(source=self.src, version=2)
        shutil.rmtree(os.path.join(v2, "store"))
        pv = self.prev(lib, v2)
        self.assertEqual((pv.need_bytes, pv.missing_bytes), (0, 0))

    def test_duplicates_cost_their_size(self):
        lib, _ = self.env.installed(source=self.src)
        write(os.path.join(self.src, HIST, "modern", "ww2-again.txt"), read(os.path.join(self.src, HIST, "modern", "ww2.txt")))
        v2 = self.env.build(source=self.src, version=2)
        shutil.rmtree(os.path.join(v2, "store"))
        self.assertEqual(self.prev(lib, v2).need_bytes, 150)

    def test_removed_files_are_not_counted(self):
        lib, _ = self.env.installed(source=self.src)
        library.remove_files(lib, [LESSON])
        self.assertEqual(self.prev(lib).need_bytes, 0)
        shutil.rmtree(lib)
        os.makedirs(lib)
        self.assertEqual(self.prev(lib).need_bytes, TOTAL)

    def test_default_free_space_is_read_from_the_disk(self):
        pv = importer.preview_pack(self.env.lib(), self.pack, self.env.anchors, now=1700000000)
        self.assertGreater(pv.free_bytes, 0)
        self.assertIsInstance(pv.free_bytes, int)


class Blocking(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.pack = self.env.build()
        self.lib = self.env.lib()

    def test_not_enough_space_changes_nothing(self):
        with self.assertRaises(InsufficientSpace) as cm:
            self.env.do_import(self.lib, self.pack, free_bytes=TOTAL - 1, reserve=0)
        self.assertEqual((cm.exception.needed, cm.exception.free, cm.exception.shortfall), (TOTAL, TOTAL - 1, 1))
        self.assertIn("free", str(cm.exception))
        self.assertEqual(os.listdir(self.lib), [])                     # not even a staging folder

    def test_exact_fit_is_allowed(self):
        self.env.do_import(self.lib, self.pack, free_bytes=TOTAL, reserve=0)
        self.assertEqual(sorted(state.load_state(self.lib)["have"]), sorted(ALL_PATHS))

    def test_reserve_is_enforced(self):
        with self.assertRaises(InsufficientSpace):
            self.env.do_import(self.lib, self.pack, free_bytes=TOTAL, reserve=1)

    def test_free_space_can_be_a_callable(self):
        self.env.do_import(self.lib, self.pack, free_bytes=lambda path: TOTAL, reserve=0)

    def test_import_fits_after_freeing_space(self):
        lib, _ = self.env.installed()
        os.remove(os.path.join(lib, *LESSON.split("/")))               # lost outside the program
        with self.assertRaises(InsufficientSpace):
            self.env.do_import(lib, self.pack, free_bytes=4999, reserve=0)
        library.remove_files(lib, [LESSON])                           # user chooses to drop it
        self.env.do_import(lib, self.pack, free_bytes=0, reserve=0)    # tombstoned: needs nothing


if __name__ == "__main__":
    unittest.main()
