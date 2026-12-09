"""library.py at scale: one manifest parse and one state save per call (estimate_freed, batch remove)."""
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from tests import helpers, synth                  # noqa: F401  (helpers puts core/ on the path)
from libsync import library, manifest, state
from libsync.errors import AtomicCollectionError, LibsyncError


class Scale(unittest.TestCase):
    def setUp(self):
        self.lib = tempfile.mkdtemp(prefix="scale-")
        self.addCleanup(shutil.rmtree, self.lib, True)

    def build(self, **kw):
        return synth.build(self.lib, **kw)

    def exists(self, rel):
        return os.path.exists(os.path.join(self.lib, *rel.split("/")))

    def test_estimate_parses_the_manifest_once_however_many_collections(self):
        info = self.build(n_files=400, n_cols=20)
        with mock.patch.object(manifest, "parse_manifest", wraps=manifest.parse_manifest) as parse:
            library.estimate_freed(self.lib, (), info["cols"])
        self.assertEqual(parse.call_count, 1)

    def test_estimate_equals_what_the_batch_remove_frees(self):
        info = self.build(n_files=300, n_cols=10, dup_every=7)
        want = library.estimate_freed(self.lib, [info["paths"]["col-001"][0]], ["col-002", "col-003"])
        freed = library.remove_batch(self.lib, [info["paths"]["col-001"][0]], ["col-002", "col-003"])
        self.assertEqual(freed, want)
        self.assertGreater(freed, 0)

    def test_batch_remove_saves_state_once_and_parses_once(self):
        info = self.build(n_files=400, n_cols=20)
        with mock.patch.object(state, "save_state", wraps=state.save_state) as save, \
                mock.patch.object(manifest, "parse_manifest", wraps=manifest.parse_manifest) as parse:
            library.remove_collections(self.lib, info["cols"][:10])
        self.assertEqual(save.call_count, 1)
        self.assertEqual(parse.call_count, 1)
        for cid in info["cols"][:10]:
            self.assertFalse(any(self.exists(p) for p in info["paths"][cid]))
        for cid in info["cols"][10:]:
            self.assertTrue(all(self.exists(p) for p in info["paths"][cid]))
        st = state.load_state(self.lib)
        self.assertEqual(len(st["have"]), 200)
        self.assertEqual(len(st["removed"]), 200)

    def test_remove_collection_and_remove_files_still_work(self):
        info = self.build(n_files=60, n_cols=3)
        a, b = info["paths"]["col-000"], info["paths"]["col-001"]
        size = lambda rels: sum(os.path.getsize(os.path.join(self.lib, *p.split("/"))) for p in rels)
        want_a, want_b = size(a), size(b[:2])
        self.assertEqual(library.remove_collection(self.lib, "col-000"), want_a)
        self.assertEqual(library.remove_files(self.lib, b[:2]), want_b)
        self.assertFalse(any(self.exists(p) for p in a))
        self.assertFalse(self.exists(b[0]))
        self.assertTrue(self.exists(b[2]))

    def test_batch_with_files_and_collections_together(self):
        info = self.build(n_files=60, n_cols=3)
        freed = library.remove_batch(self.lib, info["paths"]["col-001"][:3], ["col-000"])
        self.assertGreater(freed, 0)
        self.assertFalse(self.exists(info["paths"]["col-000"][0]))
        self.assertFalse(self.exists(info["paths"]["col-001"][0]))
        self.assertTrue(self.exists(info["paths"]["col-001"][3]))

    def test_atomic_rules_and_all_or_nothing(self):
        info = self.build(n_files=60, n_cols=3, atomic_every=3)          # col-000 is atomic
        with self.assertRaises(AtomicCollectionError):
            library.remove_files(self.lib, info["paths"]["col-000"][:1])
        with self.assertRaises(AtomicCollectionError):
            library.estimate_freed(self.lib, info["paths"]["col-000"][:1])
        before = state.load_state(self.lib)
        with self.assertRaises(AtomicCollectionError):
            library.remove_batch(self.lib, info["paths"]["col-000"][:1], ["col-001"])
        self.assertEqual(state.load_state(self.lib), before)            # nothing was deleted
        self.assertTrue(self.exists(info["paths"]["col-001"][0]))
        self.assertGreater(library.remove_collections(self.lib, ["col-000", "col-001"]), 0)   # whole is fine

    def test_restore_collections_reads_once_and_clears_all_their_tombstones(self):
        info = self.build(n_files=120, n_cols=6)
        library.remove_collections(self.lib, info["cols"][:4])
        self.assertEqual(len(state.load_state(self.lib)["removed"]), 80)
        with mock.patch.object(manifest, "parse_manifest", wraps=manifest.parse_manifest) as parse:
            library.restore_collections(self.lib, info["cols"][:3])
        self.assertEqual(parse.call_count, 1)
        self.assertEqual(len(state.load_state(self.lib)["removed"]), 20)
        library.restore_collection(self.lib, info["cols"][3])
        self.assertEqual(state.load_state(self.lib)["removed"], [])
        with self.assertRaises(LibsyncError):
            library.restore_collections(self.lib, ["nope"])

    def test_unknown_collection_and_unmanaged_file(self):
        info = self.build(n_files=30, n_cols=3)
        with self.assertRaises(LibsyncError):
            library.remove_collections(self.lib, ["col-000", "nope"])
        with self.assertRaises(LibsyncError):
            library.estimate_freed(self.lib, (), ["nope"])
        with self.assertRaises(LibsyncError):
            library.remove_files(self.lib, ["Col000/not-there.bin"])
        self.assertTrue(self.exists(info["paths"]["col-000"][0]))

    def test_same_contents_elsewhere_goes_with_it(self):
        self.build(n_files=40, n_cols=4, dup_every=5)
        by_hash = {}
        for p, e in state.load_state(self.lib)["have"].items():
            by_hash.setdefault(e[0], []).append(p)
        pair = [v for v in by_hash.values() if len(v) > 1][0]
        self.assertEqual(library.estimate_freed(self.lib, pair[:1]),
                         library.remove_files(self.lib, pair[:1]))
        self.assertFalse(any(self.exists(p) for p in pair))

    def test_timing_at_ten_thousand_files(self):
        info = self.build(n_files=10000, n_cols=100)
        t = time.time()
        est = library.estimate_freed(self.lib, (), info["cols"])
        t_est = time.time() - t
        self.assertLess(t_est, 2.0, "estimate_freed took %.2fs (target < 0.5 s; slack for slow CI)" % t_est)
        t = time.time()
        freed = library.remove_collections(self.lib, info["cols"])
        t_rm = time.time() - t
        self.assertEqual(freed, est)
        self.assertLess(t_rm, 6.0, "remove of 100 collections took %.2fs (target < 2 s)" % t_rm)


if __name__ == "__main__":
    unittest.main()
