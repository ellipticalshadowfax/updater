import json
import os
import shutil
import unittest

from tests.helpers import (Env, NOW, nothing_retired, HIST, HIST_ES, ATLAS, ROME, GREECE, WW2, ROMA, ATLAS1, ATLAS2,
                           TALK, INTRO, LESSON, ALL_PATHS, sha, read, write, snapshot, content_files,
                           tamper, can_symlink)
from libsync import importer, state
from libsync.errors import (BadSignature, ExpiredKey, ImportConflict, InvalidManifest, KeyRevoked,
                            UnsafePath, UnsupportedFormat)


def p(lib, rel):
    return os.path.join(lib, *rel.split("/"))


class Basics(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.pack = self.env.build()
        self.lib = self.env.lib()

    def test_fresh_import(self):
        res = self.env.do_import(self.lib, self.pack)
        for e in self.env.manifest(self.pack)["files"]:
            self.assertEqual(read(p(self.lib, e["path"])), read(os.path.join(self.pack, "store", e["h"])))
        self.assertEqual((res.added, res.moved, res.retired, res.missing), (len(ALL_PATHS), 0, 0, []))
        st = state.load_state(self.lib)
        self.assertEqual((st["version"], st["delegation_serial"]), (1, 1))
        self.assertEqual(sorted(st["have"]), sorted(ALL_PATHS))
        self.assertEqual(st["have"][ROME][2], HIST)
        self.assertEqual(st["removed"], [])

    def test_only_expected_top_level_entries(self):
        self.env.do_import(self.lib, self.pack)
        self.assertEqual(sorted(os.listdir(self.lib)), [".library", "Audio", "Books", "Data", "Libros", "System", "Video"])
        self.assertEqual(sorted(os.listdir(p(self.lib, ".library"))),
                         ["delegation.json", "delegation.json.sig", "manifest.json", "manifest.json.sig", "state.json"])

    def test_reimport_is_a_no_op(self):
        self.env.do_import(self.lib, self.pack)
        before = snapshot(self.lib)
        res = self.env.do_import(self.lib, self.pack)
        self.assertEqual((res.added, res.moved, res.retired), (0, 0, 0))
        self.assertEqual(snapshot(self.lib), before)

    def test_extra_junk_in_pack_store_is_ignored(self):
        write(os.path.join(self.pack, "store", "notahash"), "x")
        write(os.path.join(self.pack, "store", "A" * 64), "x")
        os.makedirs(os.path.join(self.pack, "store", "b" * 64))
        res = self.env.do_import(self.lib, self.pack)
        self.assertEqual(res.added, len(ALL_PATHS))

    def test_older_pack_never_rolls_back(self):
        src = self.env.source()
        v1 = self.env.build(source=src)
        os.remove(os.path.join(src, HIST, "ancient", "greece.txt"))
        write(os.path.join(src, HIST, "modern", "coldwar.txt"), "cold war")
        v2 = self.env.build(source=src, version=2)
        self.env.do_import(self.lib, v2)
        before = snapshot(self.lib)
        res = self.env.do_import(self.lib, v1)
        self.assertFalse(res.adopted_manifest)
        self.assertEqual(snapshot(self.lib), before)   # greece stays retired, coldwar stays
        self.assertEqual(state.load_state(self.lib)["version"], 2)
        self.assertFalse(os.path.exists(p(self.lib, GREECE)))

    def test_older_pack_still_supplies_files_the_newer_manifest_wants(self):
        src = self.env.source()
        v1 = self.env.build(source=src)
        write(os.path.join(src, HIST, "modern", "coldwar.txt"), "cold war")
        v2 = self.env.build(source=src, version=2)
        self.env.do_import(self.lib, v2)
        os.remove(p(self.lib, ROME))               # lost outside the program
        res = self.env.do_import(self.lib, v1)
        self.assertEqual(read(p(self.lib, ROME)), read(os.path.join(src, HIST, "ancient", "rome.txt")))
        self.assertEqual(res.added, 1)
        self.assertEqual(state.load_state(self.lib)["version"], 2)

    def test_newer_pack_upgrades_version(self):
        self.env.do_import(self.lib, self.pack)
        res = self.env.do_import(self.lib, self.env.build(version=7, deleg=self.env.issue(serial=3)))
        self.assertTrue(res.adopted_manifest)
        st = state.load_state(self.lib)
        self.assertEqual((st["version"], st["delegation_serial"]), (7, 3))


class UpdateScenarios(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src = self.env.source()
        self.v1 = self.env.build(source=self.src)
        self.lib = self.env.lib()
        self.env.do_import(self.lib, self.v1)

    def build2(self, strip_store=False):
        v2 = self.env.build(source=self.src, version=2)
        if strip_store:
            shutil.rmtree(os.path.join(v2, "store"))
        return v2

    def test_add_change_and_publisher_removal(self):
        hist = os.path.join(self.src, HIST)
        os.remove(os.path.join(hist, "ancient", "greece.txt"))
        write(os.path.join(hist, "modern", "ww2.txt"), "a corrected edition of ww2")
        write(os.path.join(hist, "modern", "coldwar.txt"), "cold war")
        res = self.env.do_import(self.lib, self.build2(), delete_removed={GREECE})   # deletion is ticked
        self.assertEqual(read(p(self.lib, WW2)), b"a corrected edition of ww2")
        self.assertEqual(read(p(self.lib, "Books/History/modern/coldwar.txt")), b"cold war")
        self.assertFalse(os.path.exists(p(self.lib, GREECE)))
        self.assertTrue(os.path.isfile(p(self.lib, "_Removed/" + GREECE)))   # kept, not deleted
        self.assertEqual((res.added, res.retired), (2, 1))
        self.assertNotIn(GREECE, state.load_state(self.lib)["have"])

    def test_rename_inside_collection_needs_no_pack_bytes(self):
        hist = os.path.join(self.src, HIST)
        os.makedirs(os.path.join(hist, "rome"))
        os.rename(os.path.join(hist, "ancient", "rome.txt"), os.path.join(hist, "rome", "rome.txt"))
        res = self.env.do_import(self.lib, self.build2(strip_store=True))
        self.assertEqual((res.moved, res.added, res.missing), (1, 0, []))
        self.assertTrue(os.path.isfile(p(self.lib, "Books/History/rome/rome.txt")))
        self.assertFalse(os.path.exists(p(self.lib, ROME)))
        self.assertTrue(nothing_retired(self.lib))       # moved, not retired
        self.assertIn("Books/History/rome/rome.txt", state.load_state(self.lib)["have"])

    def test_move_between_collections_and_dest_rename(self):
        spec = self.env.spec(2)
        spec["collections"][ATLAS]["dest"] = "Reference/World Atlas"
        v2 = self.env.build(source=self.src, spec=spec, version=2)
        shutil.rmtree(os.path.join(v2, "store"))
        res = self.env.do_import(self.lib, v2)
        self.assertEqual((res.moved, res.added), (2, 0))
        self.assertTrue(os.path.isfile(p(self.lib, "Reference/World Atlas/atlas-part1.bin")))
        self.assertFalse(os.path.exists(p(self.lib, "Data")))             # emptied folder tidied

    def test_case_only_rename(self):
        hist = os.path.join(self.src, HIST)
        os.rename(os.path.join(hist, "modern", "ww2.txt"), os.path.join(hist, "modern", "WW2.txt"))
        res = self.env.do_import(self.lib, self.build2(strip_store=True))
        self.assertEqual(res.moved, 1)
        self.assertEqual(sorted(os.listdir(p(self.lib, "Books/History/modern"))), ["WW2.txt"])

    def test_swap_of_two_files(self):
        hist = os.path.join(self.src, HIST, "ancient")
        a, b = os.path.join(hist, "rome.txt"), os.path.join(hist, "greece.txt")
        da, db = read(a), read(b)
        write(a, db)
        write(b, da)
        res = self.env.do_import(self.lib, self.build2(strip_store=True))
        self.assertEqual(read(p(self.lib, ROME)), db)
        self.assertEqual(read(p(self.lib, GREECE)), da)
        self.assertEqual(res.missing, [])

    def test_duplicate_target_copied_from_local_file(self):
        write(os.path.join(self.src, HIST, "modern", "ww2-again.txt"),
              read(os.path.join(self.src, HIST, "modern", "ww2.txt")))
        res = self.env.do_import(self.lib, self.build2(strip_store=True))
        self.assertEqual((res.added, res.missing), (1, []))
        self.assertEqual(read(p(self.lib, "Books/History/modern/ww2-again.txt")), read(p(self.lib, WW2)))

    def test_user_files_are_never_touched(self):
        write(p(self.lib, "notes/mine.txt"), "mine")
        write(p(self.lib, "Books/History/my-own.txt"), "mine too")
        os.makedirs(p(self.lib, "Books/MyEmptyFolder"))
        os.remove(os.path.join(self.src, HIST, "ancient", "greece.txt"))
        os.remove(os.path.join(self.src, HIST, "ancient", "rome.txt"))
        self.env.do_import(self.lib, self.build2(), delete_removed={GREECE, ROME})   # ticked for deletion
        self.assertEqual(read(p(self.lib, "notes/mine.txt")), b"mine")
        self.assertEqual(read(p(self.lib, "Books/History/my-own.txt")), b"mine too")
        self.assertTrue(os.path.isdir(p(self.lib, "Books/MyEmptyFolder")))
        self.assertFalse(os.path.exists(p(self.lib, "Books/History/ancient")))   # our emptied folder only

    def test_user_file_in_the_way_is_kept_as_yours(self):
        write(os.path.join(self.src, HIST, "modern", "coldwar.txt"), "cold war")
        write(p(self.lib, "Books/History/modern/coldwar.txt"), "my notes")
        self.env.do_import(self.lib, self.build2())
        self.assertEqual(read(p(self.lib, "Books/History/modern/coldwar.txt")), b"cold war")
        self.assertEqual(read(p(self.lib, "Books/History/modern/coldwar.txt.yours")), b"my notes")

    def test_user_edited_managed_file_is_kept_as_yours(self):
        write(p(self.lib, WW2), "my annotated copy of ww2, longer than before")
        write(os.path.join(self.src, HIST, "modern", "ww2.txt"), "official second edition")
        self.env.do_import(self.lib, self.build2())
        self.assertEqual(read(p(self.lib, WW2)), b"official second edition")
        self.assertEqual(read(p(self.lib, WW2 + ".yours")), b"my annotated copy of ww2, longer than before")

    def test_missing_files_are_reported_and_later_completed(self):
        write(os.path.join(self.src, HIST, "modern", "coldwar.txt"), "cold war")
        write(os.path.join(self.src, HIST, "modern", "vietnam.txt"), "vietnam")
        v2 = self.build2()
        os.remove(os.path.join(v2, "store", self.env.entry(v2, "Books/History/modern/vietnam.txt")["h"]))
        res = self.env.do_import(self.lib, v2)
        self.assertEqual(res.missing, ["Books/History/modern/vietnam.txt"])
        self.assertEqual((res.added, state.load_state(self.lib)["version"]), (1, 2))
        self.assertNotIn("Books/History/modern/vietnam.txt", state.load_state(self.lib)["have"])
        res = self.env.do_import(self.lib, self.build2())
        self.assertEqual((res.added, res.missing), (1, []))

    def test_missing_replacement_keeps_old_file_managed(self):
        write(os.path.join(self.src, HIST, "modern", "ww2.txt"), "second edition")
        v2 = self.build2()
        os.remove(os.path.join(v2, "store", self.env.entry(v2, WW2)["h"]))
        old = read(p(self.lib, WW2))
        res = self.env.do_import(self.lib, v2)
        self.assertEqual(res.missing, [WW2])
        self.assertEqual(read(p(self.lib, WW2)), old)
        self.assertEqual(state.load_state(self.lib)["have"][WW2][0], sha(old))

    def test_damaged_store_file_is_skipped(self):
        write(os.path.join(self.src, HIST, "modern", "coldwar.txt"), "cold war")
        v2 = self.build2()
        e = self.env.entry(v2, "Books/History/modern/coldwar.txt")
        tamper(os.path.join(v2, "store", e["h"]))
        res = self.env.do_import(self.lib, v2)
        self.assertEqual(res.damaged, [e["h"][:8]])
        self.assertEqual(res.missing, [e["path"]])
        self.assertFalse(os.path.exists(p(self.lib, e["path"])))

    def test_truncated_store_file_is_skipped(self):
        write(os.path.join(self.src, HIST, "modern", "coldwar.txt"), "cold war")
        v2 = self.build2()
        e = self.env.entry(v2, "Books/History/modern/coldwar.txt")
        write(os.path.join(v2, "store", e["h"]), b"cold")
        res = self.env.do_import(self.lib, v2)
        self.assertEqual(res.missing, [e["path"]])

    def test_symlinked_store_file_is_ignored(self):
        if not can_symlink(self.env.tmp):
            self.skipTest("no symlinks")
        write(os.path.join(self.src, HIST, "modern", "coldwar.txt"), "cold war")
        v2 = self.build2()
        e = self.env.entry(v2, "Books/History/modern/coldwar.txt")
        real = self.env.path("outside.txt")
        write(real, "cold war")
        os.remove(os.path.join(v2, "store", e["h"]))
        os.symlink(real, os.path.join(v2, "store", e["h"]))
        res = self.env.do_import(self.lib, v2)
        self.assertEqual(res.missing, [e["path"]])


class AtomicCollections(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src = self.env.source()
        self.pack = self.env.build(source=self.src)

    def test_incomplete_atomic_collection_is_not_installed(self):
        os.remove(os.path.join(self.pack, "store", self.env.entry(self.pack, ATLAS2)["h"]))
        lib = self.env.lib()
        res = self.env.do_import(lib, self.pack)
        self.assertEqual(res.deferred, [ATLAS])
        self.assertFalse(os.path.exists(p(lib, ATLAS1)))               # no half an atlas
        self.assertFalse(os.path.exists(p(lib, ATLAS2)))
        self.assertTrue(os.path.isfile(p(lib, ROME)))                  # everything else installed
        self.assertEqual(sorted(k for k in state.load_state(lib)["have"] if k.startswith("Data/")), [])

    def test_failed_atomic_update_keeps_old_version_intact(self):
        lib = self.env.lib()
        self.env.do_import(lib, self.pack)
        old1, old2 = read(p(lib, ATLAS1)), read(p(lib, ATLAS2))
        write(os.path.join(self.src, ATLAS, "atlas-part1.bin"), "new atlas 1")
        write(os.path.join(self.src, ATLAS, "atlas-part2.bin"), "new atlas 2")
        v2 = self.env.build(source=self.src, version=2)
        os.remove(os.path.join(v2, "store", self.env.entry(v2, ATLAS2)["h"]))
        res = self.env.do_import(lib, v2)
        self.assertEqual(res.deferred, [ATLAS])
        self.assertEqual((read(p(lib, ATLAS1)), read(p(lib, ATLAS2))), (old1, old2))
        have = state.load_state(lib)["have"]
        self.assertEqual((have[ATLAS1][0], have[ATLAS2][0]), (sha(old1), sha(old2)))
        # the complete pack later brings both parts together
        res = self.env.do_import(lib, self.env.build(source=self.src, version=2))
        self.assertEqual(res.deferred, [])
        self.assertEqual((read(p(lib, ATLAS1)), read(p(lib, ATLAS2))), (b"new atlas 1", b"new atlas 2"))

    def test_complete_atomic_collection_installs(self):
        lib = self.env.lib()
        res = self.env.do_import(lib, self.pack)
        self.assertEqual(res.deferred, [])
        self.assertTrue(os.path.isfile(p(lib, ATLAS1)) and os.path.isfile(p(lib, ATLAS2)))


class Rejections(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src = self.env.source()
        self.lib, self.v1 = self.env.installed(source=self.src)

    def assertRejected(self, exc, pack, lib=None, **kw):
        lib = lib or self.lib
        before = snapshot(lib)
        with self.assertRaises(exc) as cm:
            self.env.do_import(lib, pack, **kw)
        self.assertEqual(snapshot(lib), before)
        return cm.exception

    def v2(self, **kw):
        write(os.path.join(self.src, HIST, "modern", "coldwar.txt"), "cold war")
        return self.env.build(source=self.src, version=2, **kw)

    def test_bad_signature_changes_nothing(self):
        v2 = self.v2()
        tamper(os.path.join(v2, "manifest.json"))
        e = self.assertRejected(BadSignature, v2)
        self.assertIn("Nothing was changed", str(e))

    def test_bad_signature_on_fresh_drive_creates_nothing(self):
        v2 = self.v2()
        tamper(os.path.join(v2, "manifest.json.sig"))
        lib = self.env.lib()
        self.assertRejected(BadSignature, v2, lib=lib)
        self.assertEqual(os.listdir(lib), [])

    def test_foreign_root_rejected(self):
        self.assertRejected(BadSignature, self.v2(deleg=self.env.issue(signer="rogue_root")))

    def test_expired_delegation_rejected(self):
        self.assertRejected(ExpiredKey, self.v2(deleg=self.env.issue(expires=NOW - 5)))

    def test_old_delegation_rejected_after_rotation(self):
        self.env.do_import(self.lib, self.env.build(source=self.src, version=2, signing="rogue",
                                                    deleg=self.env.issue(signing="rogue", serial=2)))
        # compromised old key (serial 1) now publishes a "newer" manifest
        write(os.path.join(self.src, HIST, "modern", "evil.txt"), "evil")
        self.assertRejected(KeyRevoked, self.env.build(source=self.src, version=9))

    def test_newer_format_rejected(self):
        v2 = self.v2()
        self.env.rewrite_manifest(v2, lambda m: m.update(format=2))
        self.assertRejected(UnsupportedFormat, v2)

    def test_hostile_paths_in_a_correctly_signed_manifest(self):
        hostile = ["../evil.txt", "Books/../../evil.txt", "/abs/evil.txt", "C:/evil.txt", "C:evil.txt",
                   "\\\\server\\share\\evil", "Books\\x.txt", ".library/state.json", ".LIBRARY/manifest.json",
                   "_Removed/x", "Books/CON", "Books/aux.txt", "Books/x.", "Books/x ", "Books/a:b",
                   "Books/q?.txt", "Books/\u202etxt.exe", "x" * 300, "Books//x", ""]
        for path in hostile:
            with self.subTest(path=path):
                v2 = self.v2()

                def edit(m, path=path):
                    m["files"][0]["path"] = path
                self.env.rewrite_manifest(v2, edit)
                self.assertRejected(UnsafePath, v2)
                for dp, _, fns in os.walk(self.env.tmp):
                    self.assertNotIn("evil.txt", fns, dp)

    def test_case_colliding_paths_in_manifest(self):
        v2 = self.v2()

        def edit(m):
            m["files"][0]["path"] = "Books/History/Same.txt"
            m["files"][1]["path"] = "books/history/same.txt"
        self.env.rewrite_manifest(v2, edit)
        self.assertRejected(UnsafePath, v2)

    def test_malformed_manifests(self):
        cases = {
            "files not list": lambda m: m.update(files={}),
            "hash short": lambda m: m["files"][0].update(h="abc"),
            "hash upper": lambda m: m["files"][0].update(h=m["files"][0]["h"].upper()),
            "negative size": lambda m: m["files"][0].update(size=-1),
            "float size": lambda m: m["files"][0].update(size=1.5),
            "unknown collection": lambda m: m["files"][0].update(col="nope"),
            "prio str": lambda m: m["files"][0].update(prio="1"),
            "duplicate path": lambda m: m["files"][1].update(path=m["files"][0]["path"]),
            "no version": lambda m: m.pop("version"),
            "version bool": lambda m: m.update(version=True),
            "bad type": lambda m: m["collections"][HIST].update(type="exe"),
            "collections list": lambda m: m.update(collections=[]),
            "entry not dict": lambda m: m["files"].append("x"),
        }
        for name, edit in sorted(cases.items()):
            with self.subTest(name):
                v2 = self.v2()
                self.env.rewrite_manifest(v2, edit)
                self.assertRejected(InvalidManifest, v2)

    def test_symlinked_directory_in_library_is_refused(self):
        if not can_symlink(self.env.tmp):
            self.skipTest("no symlinks")
        lib = self.env.lib()
        outside = self.env.path("outside-dir")
        os.makedirs(outside)
        os.symlink(outside, os.path.join(lib, "Books"))
        self.assertRejected(UnsafePath, self.v1, lib=lib)
        self.assertEqual(os.listdir(outside), [])

    def test_file_where_a_folder_is_needed_is_refused(self):
        lib = self.env.lib()
        write(os.path.join(lib, "Books"), "I am a file")
        self.assertRejected(ImportConflict, self.v1, lib=lib)

    def test_library_root_too_deep_for_windows_paths(self):
        deep = self.env.path("d" * 100, "e" * 100, "f" * 60)
        os.makedirs(deep)
        self.assertRejected(UnsafePath, self.v1, lib=deep)


if __name__ == "__main__":
    unittest.main()
