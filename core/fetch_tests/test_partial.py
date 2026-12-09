"""A network failure imports what has fully arrived; atomic collections stay whole-or-nothing."""
import os
import shutil
import unittest
from unittest import mock

from tests.helpers import (ALL_PATHS, ATLAS, ATLAS1, ATLAS2, LESSON, ROME, GREECE, WW2, NOW, content_files, read,
                           tamper, write)
from libsync import check, importer, state
from libsync.errors import BadSignature
from fetch.errors import Cancelled, NetworkError
from .base import BIG, BIG_COL, Base, big_source


def p(lib, rel):
    return os.path.join(lib, *rel.split("/"))


class Partial(Base, unittest.TestCase):
    def setUp(self):
        from tests.helpers import Env
        env = Env(self)
        src, self.data = big_source(env)
        self.setup_world(source=src)
        self.big_url = "/store/" + self.env.entry(self.pack, BIG)["h"]

    def cut(self, url, at=100):
        self.onion.cut[url] = at

    def url(self, rel, pack=None):
        return "/store/" + self.env.entry(pack or self.pack, rel)["h"]

    def run_cut(self, url, at=100, **kw):
        self.cut(url, at)
        return self.fetcher(retries=0, **kw).run()

    def test_completed_files_are_imported_and_the_rest_resumes(self):
        res = self.run_cut(self.big_url, 100000)
        self.assertEqual(res.status, "partial")
        self.assertIn(BIG, res.import_result.missing)
        self.assertTrue(os.path.isfile(p(self.lib, ROME)))
        self.assertFalse(os.path.exists(p(self.lib, BIG)))
        part = os.path.join(self.lib, ".library", "fetch", "partial", self.big_url[7:] + ".part")
        self.assertEqual(os.path.getsize(part), 100000)
        self.onion.requests[:] = []
        res2 = self.fetcher().run()
        self.assertEqual(res2.status, "imported")
        self.assertEqual(sorted(self.store_requests()),                    # only what had not arrived
                         sorted(self.url(r) for r in res.import_result.missing))
        self.assertEqual([h.get("range") for u, h in self.onion.requests if u == self.big_url], ["bytes=100000-"])
        self.assertEqual(read(p(self.lib, BIG)), self.data)
        self.assertTrue(check.verify_library(self.lib, self.env.anchors).clean)
        self.assertFalse(os.path.exists(os.path.join(self.lib, ".library", "fetch")))

    def test_imported_files_are_independent_of_the_removed_work_files(self):
        self.run_cut(self.big_url)
        self.assertTrue(check.verify_library(self.lib, self.env.anchors).clean)
        self.assertEqual(os.stat(p(self.lib, ROME)).st_nlink, 1)

    def test_nothing_complete_imports_nothing_and_raises(self):
        for e in self.env.manifest(self.pack)["files"]:                  # every file drops after one byte
            self.cut("/store/" + e["h"], 1)
        with self.assertRaises(NetworkError):
            self.fetcher(retries=0).run()
        self.assertEqual(content_files(self.lib), {})
        self.assertFalse(os.path.exists(os.path.join(self.lib, ".library", "state.json")))

    def test_failure_before_metadata_verifies_imports_nothing(self):
        self.onion.overrides["/manifest.json.sig"] = b"\0" * 64
        with self.assertRaises(BadSignature):
            self.fetcher().run()
        self.onion.overrides.clear()
        self.cut("/delegation.json", 3)
        with self.assertRaises(NetworkError):
            self.fetcher(retries=0).run()
        self.assertEqual(content_files(self.lib), {})

    def test_cancel_still_changes_nothing(self):
        seen = []
        with self.assertRaises(Cancelled):
            self.fetcher(cancel=lambda: len(self.store_requests()) >= 3).run()
        self.assertEqual(content_files(self.lib), {})

    def test_atomic_collection_with_one_file_missing_is_deferred_whole(self):
        res = self.run_cut(self.url(ATLAS2))
        self.assertEqual(res.status, "partial")
        self.assertIn(ATLAS, res.import_result.deferred)
        self.assertFalse(os.path.exists(p(self.lib, ATLAS1)))
        self.assertTrue(os.path.isfile(p(self.lib, ROME)))
        kept = os.path.join(self.lib, ".library", "fetch", "pack", "store", self.url(ATLAS1)[7:])
        self.assertTrue(os.path.isfile(kept))                            # arrived but not installable yet
        self.onion.requests[:] = []
        self.fetcher().run()
        self.assertNotIn(self.url(ATLAS1), self.store_requests())
        self.assertTrue(os.path.isfile(p(self.lib, ATLAS1)))
        self.assertTrue(os.path.isfile(p(self.lib, ATLAS2)))

    def test_only_part_of_an_atomic_update_arrives_old_version_untouched(self):
        self.fetcher().run()
        write(os.path.join(self.src, "placeholder-atlas", "atlas-part1.bin"), "atlas one v2")
        write(os.path.join(self.src, "placeholder-atlas", "atlas-part2.bin"), "atlas two v2")
        v2 = self.env.build(source=self.src, version=2)
        self.serve(v2)
        old = (read(p(self.lib, ATLAS1)), read(p(self.lib, ATLAS2)))
        with self.assertRaises(NetworkError):                            # nothing installable arrived
            self.run_cut(self.url(ATLAS2, v2), 1)
        self.assertEqual((read(p(self.lib, ATLAS1)), read(p(self.lib, ATLAS2))), old)
        self.assertEqual(state.load_state(self.lib)["version"], 1)

    def test_old_files_are_not_retired_until_the_update_is_complete(self):
        self.fetcher().run()
        hist = os.path.join(self.src, "placeholder-history-en")
        os.remove(os.path.join(hist, "ancient", "greece.txt"))
        write(os.path.join(hist, "ancient", "greece-2nd-edition.txt"), "g" * 400)      # replaces greece
        write(os.path.join(hist, "ancient", "new.txt"), "n" * 50)
        v2 = self.env.build(source=self.src, version=2)
        self.serve(v2)
        new = "Books/History/ancient/new.txt"
        edition = "Books/History/ancient/greece-2nd-edition.txt"
        man = self.env.manifest(v2)
        order = sorted((new, edition), key=lambda r: (self.env.entry(v2, r)["prio"], r))
        res = self.run_cut(self.url(order[1], v2), 1)
        self.assertEqual(res.status, "partial")
        self.assertTrue(os.path.isfile(p(self.lib, order[0])))
        self.assertTrue(os.path.isfile(p(self.lib, GREECE)), "old edition must survive until the update completes")
        self.assertIn(GREECE, state.load_state(self.lib)["have"])
        self.assertTrue(check.verify_library(self.lib, self.env.anchors).clean)
        self.fetcher(delete_removed={GREECE}).run()   # the deletion is ticked; otherwise greece stays
        self.assertFalse(os.path.exists(p(self.lib, GREECE)))
        self.assertTrue(os.path.isfile(p(self.lib, "_Removed/" + GREECE)))
        self.assertTrue(os.path.isfile(p(self.lib, edition)))

    def test_no_hard_links_and_no_room_for_copies_raises_the_network_error(self):
        self.cut(self.big_url)
        rome = os.path.join(self.lib, ".library", "fetch", "pack", "store", self.url(ROME)[7:])
        free = lambda lib: 10 if os.path.exists(rome) else 10 ** 9      # the drive filled up while downloading
        with mock.patch("os.link", side_effect=OSError("no links")):
            with self.assertRaises(NetworkError):
                self.fetcher(retries=0, free_bytes=free).run()
        self.assertEqual(content_files(self.lib), {})


if __name__ == "__main__":
    unittest.main()
