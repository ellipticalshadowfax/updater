"""Manifest-only builds and adopt: describe a folder that already holds its files; later updates fetch only the change."""
import json
import os
import shutil
import unittest

from tests.helpers import Env, NOW, ALL_PATHS, ROME, WW2, TALK, SAMPLES, content_files, read, write
from libsync import adopt, build, check, importer, state
from libsync.errors import InvalidSpec, LibsyncError


class ManifestOnly(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src = self.env.source()

    def build_mo(self, spec=None, source=None, version=1, **kw):
        spec = spec or self.env.spec(version)
        out = self.env.uniq("mo")
        build.build_pack(spec, source or self.src, self.env.key["signing"], self.env.deleg, out, store=False, **kw)
        return out

    def test_no_files_copied_and_same_manifest(self):
        mo, full = self.build_mo(), self.env.build(source=self.src)
        self.assertEqual(os.listdir(os.path.join(mo, "store")), [])
        self.assertEqual(read(os.path.join(mo, "manifest.json")), read(os.path.join(full, "manifest.json")))
        self.assertEqual(sorted(os.listdir(mo)), ["delegation.json", "delegation.json.sig", "manifest.json",
                                                  "manifest.json.sig", "store"])

    def test_exclude_patterns_dirs_and_paths(self):
        write(os.path.join(self.src, "placeholder-history-en", "metadata.db"), b"db")
        write(os.path.join(self.src, "placeholder-history-en", "ancient", "x.sync-conflict-20231223-1-AB.txt"), b"c")
        write(os.path.join(self.src, "placeholder-history-en", ".caltrash", "t.txt"), b"t")
        write(os.path.join(self.src, "placeholder-history-en", "ancient", "keep-out.txt"), b"k")
        spec = self.env.spec()
        spec.update({"exclude": ["METADATA.DB", "*.sync-conflict-*"], "exclude_dirs": [".CalTrash"],
                     "exclude_paths": ["Books/History/ancient/keep-out.txt"]})
        got = sorted(e["path"] for e in json.loads(read(os.path.join(self.build_mo(spec), "manifest.json")))["files"])
        self.assertEqual(got, sorted(ALL_PATHS))

    def test_src_names_a_folder_other_than_the_id(self):
        spec = self.env.spec()
        spec["collections"]["placeholder-atlas"]["src"] = "elsewhere"
        shutil.move(os.path.join(self.src, "placeholder-atlas"), os.path.join(self.src, "elsewhere"))
        man = json.loads(read(os.path.join(self.build_mo(spec), "manifest.json")))
        self.assertEqual(sorted(e["path"] for e in man["files"]), sorted(ALL_PATHS))
        self.assertNotIn("src", man["collections"]["placeholder-atlas"])

    def test_correct_known_hashes_and_several_workers_give_the_same_manifest(self):
        full = json.loads(read(os.path.join(self.env.build(source=self.src), "manifest.json")))
        known = dict((e["path"], e["h"]) for e in full["files"])
        mo = self.build_mo(known_hashes=known, workers=4)
        self.assertEqual(read(os.path.join(mo, "manifest.json")), read(os.path.join(self.build_mo(workers=1), "manifest.json")))

    def test_wrong_known_hash_is_what_gets_published(self):
        full = json.loads(read(os.path.join(self.env.build(source=self.src), "manifest.json")))
        known = {ROME: "0" * 64}
        man = json.loads(read(os.path.join(self.build_mo(known_hashes=known), "manifest.json")))
        self.assertEqual([e["h"] for e in man["files"] if e["path"] == ROME], ["0" * 64])

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "needs POSIX permissions, and root can read anything")
    def test_unreadable_folder_stops_the_build(self):
        d = os.path.join(self.src, "placeholder-history-en", "ancient")
        os.chmod(d, 0)
        self.addCleanup(os.chmod, d, 0o755)
        with self.assertRaises(InvalidSpec):
            self.build_mo()

    def test_bad_src_is_refused(self):
        for bad in ("../x", "/abs", ""):
            spec = self.env.spec()
            spec["collections"]["placeholder-atlas"]["src"] = bad
            with self.assertRaises(InvalidSpec):
                self.build_mo(spec)

    def test_bad_exclude_lists_are_refused(self):
        for key, val in (("exclude", "x"), ("exclude_dirs", [1]), ("exclude_paths", {"a": 1})):
            spec = self.env.spec()
            spec[key] = val
            with self.assertRaises(InvalidSpec):
                self.build_mo(spec)


class Adopt(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src = self.env.source()
        self.mo = self.env.uniq("mo")
        build.build_pack(self.env.spec(), self.src, self.env.key["signing"], self.env.deleg, self.mo, store=False)
        # a drive that already holds the files, laid out as the manifest says
        full = self.env.build(source=self.src)
        self.drive = self.env.lib()
        self.env.do_import(self.drive, full)
        shutil.rmtree(os.path.join(self.drive, ".library"))
        self.before = content_files(self.drive)

    def adopt(self, lib=None, pack=None, **kw):
        kw.setdefault("now", NOW)
        return adopt.adopt_library(lib or self.drive, pack or self.mo, self.env.anchors, **kw)

    def test_adopt_writes_records_and_touches_no_content(self):
        self.assertEqual(self.adopt(), len(ALL_PATHS))
        self.assertEqual(content_files(self.drive), self.before)
        st = state.load_state(self.drive)
        self.assertEqual((st["version"], st["delegation_serial"], sorted(st["have"])), (1, 1, sorted(ALL_PATHS)))
        self.assertTrue(check.verify_library(self.drive, self.env.anchors).clean)

    def test_adopt_with_verify(self):
        self.assertEqual(self.adopt(verify=True), len(ALL_PATHS))

    def test_verify_catches_a_changed_file_of_the_same_size(self):
        p = os.path.join(self.drive, *ROME.split("/"))
        data = bytearray(read(p))
        data[0] ^= 1
        write(p, bytes(data))
        self.adopt()          # size-only mode cannot see this, and says so in the docs
        shutil.rmtree(os.path.join(self.drive, ".library"))
        with self.assertRaises(LibsyncError) as cm:
            self.adopt(verify=True)
        self.assertIn(ROME, str(cm.exception))
        self.assertFalse(os.path.exists(os.path.join(self.drive, ".library", "state.json")))

    def test_missing_or_wrong_size_file_means_nothing_is_written(self):
        os.remove(os.path.join(self.drive, *TALK.split("/")))
        write(os.path.join(self.drive, *WW2.split("/")), b"short")
        with self.assertRaises(LibsyncError) as cm:
            self.adopt()
        self.assertIn(TALK, str(cm.exception))
        self.assertFalse(os.path.exists(os.path.join(self.drive, ".library")))

    def test_extra_files_are_left_alone_and_unmanaged(self):
        write(os.path.join(self.drive, "notes", "mine.txt"), b"mine")
        self.adopt()
        self.assertEqual(read(os.path.join(self.drive, "notes", "mine.txt")), b"mine")
        self.assertNotIn("notes/mine.txt", state.load_state(self.drive)["have"])

    def test_refuses_a_library_that_already_has_records(self):
        self.adopt()
        with self.assertRaises(LibsyncError):
            self.adopt()

    def test_bad_signature_is_refused(self):
        write(os.path.join(self.mo, "manifest.json.sig"), b"\0" * 64)
        with self.assertRaises(LibsyncError):
            self.adopt()
        self.assertFalse(os.path.exists(os.path.join(self.drive, ".library")))

    def test_update_after_adopt_fetches_only_the_change(self):
        self.adopt()
        write(os.path.join(self.src, "placeholder-history-en", "modern", "new.txt"), b"a new book")
        spec = self.env.spec(2)
        spec["collections"]["placeholder-history-en"]["version"] = 2
        v2 = self.env.build(source=self.src, spec=spec, version=2)
        thin = self.env.clone(v2)                       # what the server shows: the manifest, no bytes
        shutil.rmtree(os.path.join(thin, "store"))
        os.makedirs(os.path.join(thin, "store"))
        pp = importer.plan_pack(self.drive, thin, self.env.anchors, now=NOW)
        self.assertEqual(len(pp.missing), 1)
        self.assertEqual(pp.missing_bytes, len(b"a new book"))
        r = self.env.do_import(self.drive, v2)
        self.assertEqual((r.added, r.moved, len(r.missing)), (1, 0, 0))
        self.assertEqual(read(os.path.join(self.drive, "Books", "History", "modern", "new.txt")), b"a new book")

    def _v2(self, mutate):
        """A newer manifest-only pack for the same drive, after mutate(src, spec) has changed files and/or the spec."""
        spec = self.env.spec(2)
        mutate(self.src, spec)
        mo = self.env.uniq("mo2")
        build.build_pack(spec, self.src, self.env.key["signing"], self.env.deleg, mo, store=False)
        return mo

    def test_refresh_adopts_hand_changes_and_keeps_tombstones(self):
        from libsync import library
        self.adopt()
        library.remove_files(self.drive, [WW2])                        # the user removed a book: a tombstone
        st0 = state.load_state(self.drive)
        self.assertTrue(st0["removed"])
        newbook = os.path.join("placeholder-history-en", "modern", "new.txt")

        def mutate(src, spec):
            write(os.path.join(src, newbook), b"hand copied")
            spec["collections"]["placeholder-history-en"]["version"] = 2
        mo = self._v2(mutate)
        with self.assertRaises(LibsyncError):                          # the file is not on the drive yet
            self.adopt(pack=mo, refresh=True)
        write(os.path.join(self.drive, "Books", "History", "modern", "new.txt"), b"hand copied")
        self.assertGreater(self.adopt(pack=mo, refresh=True), 0)
        st = state.load_state(self.drive)
        self.assertEqual(st["version"], 2)
        self.assertIn("Books/History/modern/new.txt", st["have"])
        self.assertEqual(st["removed"], st0["removed"])
        self.assertNotIn(WW2, st["have"])
        self.assertTrue(check.verify_library(self.drive, self.env.anchors).clean)

    def test_refresh_refuses_an_older_or_equal_release_and_plain_adopt_refuses_records(self):
        self.adopt()
        with self.assertRaises(LibsyncError):
            self.adopt(refresh=True)                                  # same version
        with self.assertRaises(LibsyncError):
            self.adopt(pack=self._v2(lambda s, sp: None))             # records exist, no --refresh

    def test_rename_after_adopt_moves_without_bytes(self):
        self.adopt()
        spec = self.env.spec(2)
        spec["collections"]["placeholder-history-en"]["dest"] = "Books/World History"
        spec["collections"]["placeholder-history-en"]["version"] = 2
        v2 = self.env.build(source=self.src, spec=spec, version=2)
        shutil.rmtree(os.path.join(v2, "store"))
        os.makedirs(os.path.join(v2, "store"))
        r = self.env.do_import(self.drive, v2)
        self.assertEqual((r.moved, len(r.missing)), (3, 0))
        self.assertTrue(os.path.isfile(os.path.join(self.drive, "Books", "World History", "ancient", "rome.txt")))


if __name__ == "__main__":
    unittest.main()
