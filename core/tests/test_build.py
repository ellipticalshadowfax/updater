import os
import unittest

from tests.helpers import (Env, HIST, ATLAS, ROME, GREECE, WW2, ALL_PATHS, sha, read, write,
                           can_symlink)
from libsync import build
from libsync.errors import InvalidSpec, KeyMismatch, UnsafePath


class Build(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.pack = self.env.build()
        self.man = self.env.manifest(self.pack)

    def test_pack_files(self):
        for n in ("manifest.json", "manifest.json.sig", "delegation.json", "delegation.json.sig"):
            self.assertTrue(os.path.isfile(os.path.join(self.pack, n)), n)
        self.assertTrue(os.path.isdir(os.path.join(self.pack, "store")))

    def test_manifest_shape(self):
        self.assertEqual(self.man["format"], 1)
        self.assertEqual(self.man["version"], 1)
        self.assertEqual(sorted(self.man["files"][0]), ["col", "h", "path", "prio", "size"])
        self.assertEqual(sorted(p["path"] for p in self.man["files"]), sorted(ALL_PATHS))
        self.assertEqual(self.man["collections"][ATLAS]["atomic"], True)
        self.assertEqual(self.man["collections"][HIST]["dest"], "Books/History")

    def test_files_are_content_addressed(self):
        for e in self.man["files"]:
            data = read(os.path.join(self.pack, "store", e["h"]))
            self.assertEqual(sha(data), e["h"])
            self.assertEqual(len(data), e["size"])
        self.assertEqual(len(os.listdir(os.path.join(self.pack, "store"))), len(ALL_PATHS))

    def test_priority_file_is_applied_and_not_shipped(self):
        prio = {e["path"]: e["prio"] for e in self.man["files"]}
        self.assertEqual((prio[ROME], prio[GREECE], prio[WW2]), (10, 20, 100))
        self.assertFalse(any("_priority" in e["path"] for e in self.man["files"]))

    def test_identical_content_is_stored_once(self):
        src = self.env.source()
        write(os.path.join(src, HIST, "modern", "ww2-copy.txt"), read(os.path.join(src, HIST, "modern", "ww2.txt")))
        pack = self.env.build(source=src)
        self.assertEqual(len(self.env.manifest(pack)["files"]), len(ALL_PATHS) + 1)
        self.assertEqual(len(os.listdir(os.path.join(pack, "store"))), len(ALL_PATHS))

    def test_build_is_deterministic(self):
        again = self.env.build()
        self.assertEqual(read(os.path.join(again, "manifest.json")), read(os.path.join(self.pack, "manifest.json")))

    def test_key_must_match_delegation(self):
        with self.assertRaises(KeyMismatch):
            self.env.build(signing="rogue")

    def test_bad_spec_values(self):
        cases = {
            "type": lambda s: s["collections"][HIST].update(type="movies"),
            "version zero": lambda s: s.update(version=0),
            "version str": lambda s: s.update(version="1"),
            "version bool": lambda s: s.update(version=True),
            "id traversal": lambda s: s["collections"].update({"../x": s["collections"][HIST]}),
            "id empty": lambda s: s["collections"].update({"": s["collections"][HIST]}),
            "no collections": lambda s: s.update(collections={}),
            "atomic not bool": lambda s: s["collections"][ATLAS].update(atomic="yes"),
            "title": lambda s: s["collections"][HIST].update(title="plain string"),
            "lang": lambda s: s["collections"][HIST].update(lang=3),
        }
        for name, edit in sorted(cases.items()):
            with self.subTest(name):
                spec = self.env.spec()
                edit(spec)
                with self.assertRaises(InvalidSpec):
                    self.env.build(spec=spec, version=spec["version"])

    def test_hostile_dest_rejected(self):
        for dest in ("../x", "C:/x", "Books/CON", "/abs", "a\\b", ".library/x", "Books/x."):
            with self.subTest(dest=dest):
                spec = self.env.spec()
                spec["collections"][HIST]["dest"] = dest
                with self.assertRaises(UnsafePath):
                    self.env.build(spec=spec)

    def test_hostile_source_filename_rejected(self):
        for name in ("aux.txt", "a:b.txt", "q?.txt", "x.yours", "tab\there.txt"):
            with self.subTest(name=name):
                src = self.env.source()
                try:
                    write(os.path.join(src, HIST, name), "x")
                except (OSError, ValueError):
                    continue
                with self.assertRaises(UnsafePath):
                    self.env.build(source=src)

    def test_case_collision_across_collections(self):
        src = self.env.source()
        spec = self.env.spec()
        spec["collections"][HIST]["dest"] = spec["collections"]["placeholder-history-es"]["dest"]
        write(os.path.join(src, HIST, "Antigua", "ROMA.txt"), "x")
        with self.assertRaises(UnsafePath):
            self.env.build(source=src, spec=spec)

    def test_overlong_path_rejected(self):
        src = self.env.source()
        write(os.path.join(src, HIST, "d" * 100, "e" * 100, "f.txt"), "x")
        with self.assertRaises(UnsafePath):
            self.env.build(source=src)

    def test_missing_source_directory(self):
        src = self.env.source()
        os.rename(os.path.join(src, ATLAS), os.path.join(src, "elsewhere"))
        with self.assertRaises(InvalidSpec):
            self.env.build(source=src)

    def test_symlink_in_source_rejected(self):
        if not can_symlink(self.env.tmp):
            self.skipTest("no symlinks")
        src = self.env.source()
        os.symlink(os.path.join(src, HIST, "ancient", "rome.txt"), os.path.join(src, HIST, "link.txt"))
        with self.assertRaises(InvalidSpec):
            self.env.build(source=src)


if __name__ == "__main__":
    unittest.main()
