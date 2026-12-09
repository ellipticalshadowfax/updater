"""The downloader records what it hash-verified (<pack>/.verified.json); the import then skips re-reading exactly
those files, and only while they are untouched."""
import json
import os
import unittest
from unittest import mock

from tests.helpers import ALL_PATHS, NOW, ROME, read, snapshot, tamper
from libsync import check, commit, importer, state
from .base import Base


class Verified(Base, unittest.TestCase):
    def setUp(self):
        self.setup_world()

    def reads(self):
        calls = []
        real = commit.sha256_file

        def spy(path, on_chunk=None):
            calls.append(path)
            return real(path, on_chunk)
        return calls, mock.patch.object(commit, "sha256_file", spy)

    def downloaded(self, **kw):
        """Metadata, preview, download (as the launcher adapter does); returns (fetcher, record or None)."""
        f = self.fetcher(**kw)
        f.fetch_metadata()
        f.stage_metadata()
        pv = importer.preview_pack(self.lib, f.pack, self.env.anchors, now=NOW, free_bytes=10 ** 9, reserve=0,
                                   consume=True)
        pp = importer.plan_pack(self.lib, f.meta, self.env.anchors, now=NOW)
        f.download_needed(pp.missing, pv, man=pp.manifest)
        path = os.path.join(f.pack, importer.VERIFIED)
        return f, (json.loads(read(path).decode("utf-8")) if os.path.exists(path) else None)

    def import_it(self, f):
        return importer.import_pack(self.lib, f.pack, self.env.anchors, now=NOW, free_bytes=10 ** 9, reserve=0,
                                    consume=True)

    def test_record_lists_each_downloaded_file_with_its_stat(self):
        f, rec = self.downloaded()
        names = sorted(os.listdir(f.store))
        self.assertEqual(sorted(rec["files"]), names)
        for h in names:
            s = os.lstat(os.path.join(f.store, h))
            self.assertEqual(rec["files"][h], [s.st_size, s.st_mtime_ns, s.st_ino, s.st_dev])

    def test_the_import_skips_the_verify_read_and_matches_the_full_path(self):
        f, _rec = self.downloaded()
        calls, patch = self.reads()
        with patch:
            res = self.import_it(f)
        self.assertEqual(calls, [])
        self.assertEqual(res.missing, [])
        self.assertTrue(check.verify_library(self.lib, self.env.anchors).clean)   # the full check stays the safety net
        # the same download imported without the record reads every file and gives the same library
        other = self.env.lib()
        g = self.fetcher(lib=other)
        g.fetch_metadata()
        g.stage_metadata()
        pv = importer.preview_pack(other, g.pack, self.env.anchors, now=NOW, free_bytes=10 ** 9, reserve=0, consume=True)
        g.download_needed(importer.plan_pack(other, g.meta, self.env.anchors, now=NOW).missing, pv)
        os.remove(os.path.join(g.pack, importer.VERIFIED))
        calls, patch = self.reads()
        with patch:
            importer.import_pack(other, g.pack, self.env.anchors, now=NOW, free_bytes=10 ** 9, reserve=0, consume=True)
        self.assertEqual(len(calls), len(ALL_PATHS))
        keep = lambda lib: dict((k, v) for k, v in snapshot(lib).items() if not k.startswith(".library/fetch"))
        self.assertEqual(keep(self.lib), keep(other))

    def test_run_imports_without_re_reading(self):
        calls, patch = self.reads()
        with patch:
            res = self.fetcher().run()
        self.assertEqual(res.status, "imported")
        self.assertEqual(calls, [])
        self.assertEqual(sorted(state.load_state(self.lib)["have"]), sorted(ALL_PATHS))
        self.assertTrue(check.verify_library(self.lib, self.env.anchors).clean)

    def test_a_file_touched_after_download_is_verified_and_a_bad_one_fails(self):
        f, _rec = self.downloaded()
        h = self.env.entry(self.pack, ROME)["h"]
        tamper(os.path.join(f.store, h))
        calls, patch = self.reads()
        with patch:
            res = self.import_it(f)
        self.assertEqual(len(calls), 1)
        self.assertEqual(res.missing, [ROME])
        self.assertNotIn(ROME, state.load_state(self.lib)["have"])

    def test_files_kept_from_an_earlier_run_count_only_after_this_run_re_hashed_them(self):
        f, _rec = self.downloaded()
        h = self.env.entry(self.pack, ROME)["h"]
        tamper(os.path.join(f.store, h))                      # damaged while the work folder waited
        g = self.fetcher()                                    # the next run: re-hashes, refetches the damaged one
        g.fetch_metadata()
        g.stage_metadata()
        self.assertFalse(os.path.exists(os.path.join(g.pack, importer.VERIFIED)))   # the old run's record is gone
        pv = importer.preview_pack(self.lib, g.pack, self.env.anchors, now=NOW, free_bytes=10 ** 9, reserve=0, consume=True)
        g.download_needed(importer.plan_pack(self.lib, g.meta, self.env.anchors, now=NOW).missing, pv)
        rec = json.loads(read(os.path.join(g.pack, importer.VERIFIED)).decode("utf-8"))
        self.assertEqual(sorted(rec["files"]), sorted(os.listdir(g.store)))
        calls, patch = self.reads()
        with patch:
            res = importer.import_pack(self.lib, g.pack, self.env.anchors, now=NOW, free_bytes=10 ** 9, reserve=0,
                                       consume=True)
        self.assertEqual((calls, res.missing), ([], []))
        self.assertTrue(check.verify_library(self.lib, self.env.anchors).clean)

    def test_a_new_metadata_stage_clears_an_old_record(self):
        f, _rec = self.downloaded()
        f2 = self.fetcher()
        f2.fetch_metadata()
        f2.stage_metadata()
        self.assertFalse(os.path.exists(os.path.join(f.pack, importer.VERIFIED)))
        calls, patch = self.reads()
        with patch:
            self.import_it(f2)
        self.assertEqual(len(calls), len(ALL_PATHS))


if __name__ == "__main__":
    unittest.main()
