"""The importer skips its verify read of a linked file the downloader already hash-verified in this run, and only
while the file's size, mtime_ns and inode still match what the downloader recorded (<pack>/.verified.json)."""
import hashlib
import json
import os
import shutil
import unittest
from unittest import mock

from tests.helpers import Env, ALL_PATHS, read, snapshot, tamper
from libsync import commit, importer, state

OLD_NS = 1500000000 * 10 ** 9          # a fixed old mtime: a later write always changes it, whatever the clock grain


def store_files(pack):
    d = os.path.join(pack, "store")
    return dict((n, os.path.join(d, n)) for n in sorted(os.listdir(d)))


def record(pack, only=None, man_bytes=None):
    """What the downloader writes: stat of each store file (after pinning an old mtime), bound to the manifest."""
    files = {}
    for h, path in store_files(pack).items():
        os.utime(path, ns=(OLD_NS, OLD_NS))
        s = os.lstat(path)
        files[h] = (s.st_size, s.st_mtime_ns, s.st_ino, s.st_dev)
    if only is not None:
        files = dict((h, t) for h, t in files.items() if h in only)
    if man_bytes is None:
        man_bytes = read(os.path.join(pack, "manifest.json"))
    importer.write_verified(pack, man_bytes, files)
    return files


class VerifiedSkip(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src = self.env.source()
        self.pack = self.env.build(source=self.src)

    def imp(self, lib, pack=None, **kw):
        """(result, number of files commit read back to verify them)"""
        calls = []
        real = commit.sha256_file

        def spy(path, on_chunk=None):
            calls.append(path)
            return real(path, on_chunk)
        kw.setdefault("consume", True)
        with mock.patch.object(commit, "sha256_file", spy):
            res = importer.import_pack(lib, pack or self.pack, self.env.anchors, now=1700000000, reserve=0, **kw)
        return res, len(calls)

    def entry_file(self, rel):
        return os.path.join(self.pack, "store", self.env.entry(self.pack, rel)["h"])

    def test_baseline_reads_every_linked_file(self):
        _res, n = self.imp(self.env.lib())
        self.assertEqual(n, len(ALL_PATHS))

    def test_fresh_record_skips_every_read(self):
        record(self.pack)
        lib = self.env.lib()
        res, n = self.imp(lib)
        self.assertEqual(n, 0)
        self.assertEqual(sorted(state.load_state(lib)["have"]), sorted(ALL_PATHS))
        self.assertEqual(res.missing, [])

    def test_result_is_identical_to_the_non_skipping_path(self):
        a, b = self.env.lib(), self.env.lib()
        pack_b = self.env.clone(self.pack)
        ra, na = self.imp(a)
        record(pack_b)
        rb, nb = self.imp(b, pack_b)
        self.assertEqual((na, nb), (len(ALL_PATHS), 0))
        self.assertEqual(snapshot(a), snapshot(b))
        for k in ("added", "moved", "retired", "replaced", "missing", "damaged", "version", "adopted_manifest"):
            self.assertEqual(getattr(ra, k), getattr(rb, k), k)

    def test_skip_still_reports_verify_progress(self):
        record(self.pack)
        ev = []
        self.imp(self.env.lib(), progress=lambda *a: ev.append(a))
        verify = [e for e in ev if e[0] == "verify"]
        self.assertTrue(verify)
        self.assertEqual(verify[-1][1], verify[-1][2])

    def test_only_the_recorded_files_are_skipped(self):
        files = record(self.pack)
        keep = sorted(files)[:2]
        record(self.pack, only=keep)
        _res, n = self.imp(self.env.lib())
        self.assertEqual(n, len(ALL_PATHS) - 2)

    def test_touched_mtime_forces_a_verify_read(self):
        record(self.pack)
        path = self.entry_file(ALL_PATHS[0])
        os.utime(path, ns=(OLD_NS + 10 ** 9, OLD_NS + 10 ** 9))
        res, n = self.imp(self.env.lib())
        self.assertEqual(n, 1)
        self.assertEqual(res.missing, [])             # content was fine: the verify passed

    def test_replaced_inode_forces_a_verify_read(self):
        record(self.pack)
        path = self.entry_file(ALL_PATHS[0])
        tmp = path + ".new"
        shutil.copyfile(path, tmp)                    # same bytes, size and (pinned) mtime, new inode
        os.utime(tmp, ns=(OLD_NS, OLD_NS))
        os.replace(tmp, path)
        res, n = self.imp(self.env.lib())
        self.assertEqual(n, 1)
        self.assertEqual(res.missing, [])

    def test_changed_size_forces_a_verify_read_and_the_file_is_dropped(self):
        record(self.pack)
        path = self.entry_file(ALL_PATHS[0])
        with open(path, "ab") as f:
            f.write(b"x")
        os.utime(path, ns=(OLD_NS, OLD_NS))           # even the old mtime back: the size differs
        lib = self.env.lib()
        res, _n = self.imp(lib)
        self.assertEqual(res.missing, [ALL_PATHS[0]])
        self.assertNotIn(ALL_PATHS[0], state.load_state(lib)["have"])

    def test_tampered_file_with_a_stale_record_still_fails(self):
        record(self.pack)
        victim = ALL_PATHS[1]
        tamper(self.entry_file(victim))               # same size and inode, new mtime
        lib = self.env.lib()
        res, n = self.imp(lib)
        self.assertEqual(n, 1)
        self.assertEqual(res.missing, [victim])
        self.assertNotIn(victim, state.load_state(lib)["have"])
        self.assertEqual(sorted(state.load_state(lib)["have"]), sorted(p for p in ALL_PATHS if p != victim))

    def test_missing_record_verifies_everything(self):
        _res, n = self.imp(self.env.lib())
        self.assertEqual(n, len(ALL_PATHS))

    def test_corrupt_records_verify_everything(self):
        record(self.pack)
        good = read(os.path.join(self.pack, importer.VERIFIED))
        h = sorted(store_files(self.pack))[0]
        bad = [b"", b"not json", b"[]", b'{"format": 1}', b'{"format": 2, "manifest": "x", "files": {}}',
               json.dumps({"format": 1, "manifest": json.loads(good)["manifest"], "files": {h: [1, 2, 3]}}).encode(),
               json.dumps({"format": 1, "manifest": json.loads(good)["manifest"], "files": {h: "abcd"}}).encode(),
               json.dumps({"format": 1, "manifest": json.loads(good)["manifest"], "files": [h]}).encode(),
               b"\xff\xfe"]
        for data in bad:
            with open(os.path.join(self.pack, importer.VERIFIED), "wb") as f:
                f.write(data)
            _res, n = self.imp(self.env.lib())
            self.assertEqual(n, len(ALL_PATHS), data)
            self.setUp()                              # the pack was consumed by the import: build a fresh one
            record(self.pack)

    def test_record_for_another_manifest_is_ignored(self):
        record(self.pack, man_bytes=b"some other manifest")
        _res, n = self.imp(self.env.lib())
        self.assertEqual(n, len(ALL_PATHS))

    def test_record_after_the_manifest_changed_is_ignored(self):
        record(self.pack)
        self.env.rewrite_manifest(self.pack, lambda m: m.update(version=m["version"] + 1))   # same files, other bytes
        _res, n = self.imp(self.env.lib())
        self.assertEqual(n, len(ALL_PATHS))

    def test_a_copy_import_never_uses_the_record(self):
        record(self.pack)
        with mock.patch.object(importer, "_trusted", side_effect=AssertionError("used")):
            self.imp(self.env.lib(), consume=False)

    def test_files_outside_the_pack_store_and_local_sources_are_never_trusted(self):
        h = "a" * 64
        elsewhere = os.path.join(self.env.path("elsewhere"), h)
        pack = self.env.path("p")
        os.makedirs(os.path.join(pack, "store"))
        with open(os.path.join(pack, "manifest.json"), "wb") as f:
            f.write(b"m")
        rec = {h: (5, 1, 2, 3)}
        importer.write_verified(pack, b"m", rec)

        class Plan(object):
            stage_hash = {"a": h, "b": h, "c": h}
            stage = [("a", elsewhere, 5, None, None),                              # outside the pack's store
                     ("b", os.path.join(pack, "store", h), 5, None, "Lib/x"),      # local duplicate
                     ("c", os.path.join(pack, "store", h), 6, None, None)]         # size differs from the record
        self.assertEqual(importer._trusted(pack, b"m", Plan), {})
        Plan.stage = [("a", os.path.join(pack, "store", h), 5, None, None)]
        self.assertEqual(importer._trusted(pack, b"m", Plan), {os.path.join(pack, "store", h): (5, 1, 2, 3)})

    def test_write_verified_with_nothing_removes_the_record(self):
        record(self.pack)
        importer.write_verified(self.pack, b"m", {})
        self.assertFalse(os.path.exists(os.path.join(self.pack, importer.VERIFIED)))


if __name__ == "__main__":
    unittest.main()
