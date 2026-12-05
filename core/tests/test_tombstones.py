import json
import os
import re
import unittest

from tests.helpers import (Env, HIST, ATLAS, VIDEO, ROME, GREECE, WW2, ROMA, ATLAS1, ATLAS2, TALK, INTRO,
                           LESSON, ALL_PATHS, sha, read, write, snapshot)
from libsync import fill, importer, library, request, state
from libsync.errors import AtomicCollectionError, LibsyncError, UnsafePath
from tests.helpers import NOW


def p(lib, rel):
    return os.path.join(lib, *rel.split("/"))


class Tombstones(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src = self.env.source()
        self.lib, self.pack = self.env.installed(source=self.src)
        self.h = {e["path"]: e["h"] for e in self.env.manifest(self.pack)["files"]}

    def test_remove_file_frees_space_and_records_hash_only(self):
        freed = library.remove_files(self.lib, [LESSON])
        self.assertEqual(freed, 5000)
        self.assertFalse(os.path.exists(p(self.lib, LESSON)))
        st = state.load_state(self.lib)
        self.assertEqual(st["removed"], [self.h[LESSON]])
        self.assertNotIn(LESSON, st["have"])
        raw = read(p(self.lib, ".library/state.json")).decode()
        self.assertEqual(len(re.findall(r"Video/480p/lesson", raw)), 0)      # no path leaks into tombstones
        self.assertTrue(all(re.match(r"^[0-9a-f]{64}$", x) for x in st["removed"]))

    def test_removed_file_is_not_redownloaded_by_the_same_pack(self):
        library.remove_files(self.lib, [LESSON])
        res = self.env.do_import(self.lib, self.pack)
        self.assertFalse(os.path.exists(p(self.lib, LESSON)))
        self.assertEqual((res.added, res.skipped_removed, res.missing), (0, 1, []))

    def test_removed_file_is_not_redownloaded_by_an_update(self):
        library.remove_files(self.lib, [LESSON])
        write(os.path.join(self.src, HIST, "modern", "coldwar.txt"), "cold war")
        res = self.env.do_import(self.lib, self.env.build(source=self.src, version=2))
        self.assertEqual((res.added, res.skipped_removed), (1, 1))
        self.assertFalse(os.path.exists(p(self.lib, LESSON)))

    def test_removed_file_stays_removed_across_a_rename(self):
        library.remove_files(self.lib, [LESSON])
        os.rename(os.path.join(self.src, VIDEO, "lesson.mp4"), os.path.join(self.src, VIDEO, "lesson-1.mp4"))
        res = self.env.do_import(self.lib, self.env.build(source=self.src, version=2))
        self.assertFalse(os.path.exists(p(self.lib, "Video/480p/lesson-1.mp4")))
        self.assertEqual(res.skipped_removed, 1)

    def test_request_lists_removed_hashes_as_had(self):
        library.remove_files(self.lib, [LESSON])
        r = request.make_request(self.lib, max_bytes=1)
        self.assertIn(self.h[LESSON][:16], r["have"])
        self.assertEqual(len(r["have"]), len(ALL_PATHS))

    def test_donor_does_not_send_what_recipient_removed(self):
        recip = self.env.lib()
        self.env.do_import(recip, self.pack)
        library.remove_files(recip, [LESSON, INTRO])
        req = self.env.path("r.json")
        request.write_request(recip, req, types=["video"], max_bytes=10 ** 9)
        out = self.env.uniq("fp")
        rep = fill.fill_pack(self.lib, req, out, self.env.anchors, now=NOW)
        self.assertEqual(rep[VIDEO]["status"], "complete")
        self.assertEqual(os.listdir(os.path.join(out, "store")) if os.path.isdir(os.path.join(out, "store")) else [], [])

    def test_restore_brings_the_file_back_on_next_import(self):
        library.remove_files(self.lib, [LESSON])
        library.restore_files(self.lib, [LESSON])
        self.assertEqual(state.load_state(self.lib)["removed"], [])
        self.assertFalse(os.path.exists(p(self.lib, LESSON)))                 # restore only queues it
        res = self.env.do_import(self.lib, self.pack)
        self.assertEqual(res.added, 1)
        self.assertEqual(sha(read(p(self.lib, LESSON))), self.h[LESSON])

    def test_restore_after_the_manifest_dropped_nothing_else(self):
        library.remove_files(self.lib, [LESSON, INTRO])
        library.restore_files(self.lib, [INTRO])
        self.assertEqual(state.load_state(self.lib)["removed"], [self.h[LESSON]])

    def test_remove_all_copies_of_the_same_content(self):
        write(os.path.join(self.src, VIDEO, "intro-copy.mp4"), read(os.path.join(self.src, VIDEO, "intro.mp4")))
        lib, _ = self.env.installed(source=self.src)
        freed = library.remove_files(lib, [INTRO])
        self.assertEqual(freed, 4000)
        self.assertFalse(os.path.exists(p(lib, "Video/480p/intro-copy.mp4")))
        self.assertEqual(len(state.load_state(lib)["removed"]), 1)

    def test_estimate_counts_every_same_hash_copy_and_matches_what_is_freed(self):
        write(os.path.join(self.src, VIDEO, "intro-copy.mp4"), read(os.path.join(self.src, VIDEO, "intro.mp4")))
        lib, _ = self.env.installed(source=self.src)
        before = snapshot(lib)
        est = library.estimate_freed(lib, [INTRO])
        self.assertEqual(est, 4000)                        # both copies go (2000 each)
        self.assertEqual(snapshot(lib), before)            # estimating changes nothing
        self.assertEqual(library.remove_files(lib, [INTRO]), est)

    def test_estimate_for_collection_and_atomic_rules(self):
        self.assertEqual(library.estimate_freed(self.lib, collections=[ATLAS]), 1600)
        self.assertEqual(library.estimate_freed(self.lib, [LESSON]), 5000)
        with self.assertRaises(AtomicCollectionError):
            library.estimate_freed(self.lib, [ATLAS1])
        with self.assertRaises(LibsyncError):
            library.estimate_freed(self.lib, ["Books/nope.txt"])

    def test_remove_collection_atomic_whole(self):
        freed = library.remove_collection(self.lib, ATLAS)
        self.assertEqual(freed, 1600)
        self.assertFalse(os.path.exists(p(self.lib, "Data")))
        self.assertEqual(sorted(state.load_state(self.lib)["removed"]), sorted([self.h[ATLAS1], self.h[ATLAS2]]))

    def test_partial_removal_from_atomic_collection_is_refused(self):
        before = snapshot(self.lib)
        with self.assertRaises(AtomicCollectionError):
            library.remove_files(self.lib, [ATLAS1])
        self.assertEqual(snapshot(self.lib), before)

    def test_restore_collection(self):
        library.remove_collection(self.lib, ATLAS)
        library.restore_collection(self.lib, ATLAS)
        self.assertEqual(state.load_state(self.lib)["removed"], [])
        res = self.env.do_import(self.lib, self.pack)
        self.assertEqual(res.added, 2)

    def test_unmanaged_file_is_not_deletable_through_the_library_api(self):
        write(p(self.lib, "Books/History/mine.txt"), "mine")
        with self.assertRaises(LibsyncError):
            library.remove_files(self.lib, ["Books/History/mine.txt"])
        self.assertTrue(os.path.exists(p(self.lib, "Books/History/mine.txt")))

    def test_traversal_in_remove_argument(self):
        outside = self.env.path("victim.txt")
        write(outside, "x")
        for bad in ("../victim.txt", "/etc/hosts", ".library/state.json"):
            with self.subTest(bad=bad):
                with self.assertRaises(UnsafePath):
                    library.remove_files(self.lib, [bad])
        self.assertTrue(os.path.exists(outside))

    def test_file_already_deleted_outside_still_gets_a_tombstone(self):
        os.remove(p(self.lib, TALK))
        freed = library.remove_files(self.lib, [TALK])
        self.assertEqual(freed, 0)
        self.assertEqual(state.load_state(self.lib)["removed"], [self.h[TALK]])

    def test_emptied_folders_are_pruned(self):
        library.remove_files(self.lib, [ROMA])
        self.assertFalse(os.path.exists(p(self.lib, "Libros")))

    def test_removal_is_all_or_nothing_on_bad_argument(self):
        before = snapshot(self.lib)
        with self.assertRaises(LibsyncError):
            library.remove_files(self.lib, [ROME, "nope/not-managed.txt"])
        self.assertEqual(snapshot(self.lib), before)


class Status(unittest.TestCase):
    def test_statuses_and_totals(self):
        env = Env(self)
        lib, pack = env.installed()
        library.remove_files(lib, [LESSON])
        os.remove(p(lib, TALK))                       # missing from disk, not removed by the user
        st = library.library_status(lib)
        files = {f["path"]: f["status"] for c in st.values() for f in c["files"]}
        self.assertEqual(files[LESSON], "removed")
        self.assertEqual(files[TALK], "not_downloaded")
        self.assertEqual(files[ROME], "have")
        v = st[VIDEO]
        self.assertEqual((v["total_bytes"], v["have_bytes"], v["removed_bytes"]), (7000, 2000, 5000))
        self.assertEqual((st[ATLAS]["atomic"], st[ATLAS]["type"]), (True, "data"))


if __name__ == "__main__":
    unittest.main()
