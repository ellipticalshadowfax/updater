"""Optional manifest fields `default` (collection) and `with` (file), sidecar linking, collection split."""
import json
import os
import unittest

from tests.helpers import Env, read, write
from libsync import build, manifest
from libsync.errors import InvalidManifest, InvalidSpec

SIDE = {"exts": [".opf", ".jpg", ".png", ".xmp"], "rules": ["calibre-folder", "same-stem"]}


def col(dest, **kw):
    c = {"title": {"en": dest}, "type": "books", "lang": "en", "dest": dest}
    c.update(kw)
    return c


class World(object):
    def __init__(self, test, files, collections, **spec):
        self.env = Env(test)
        self.src = self.env.uniq("tree")
        for rel, data in files.items():
            write(os.path.join(self.src, rel), data)
        self.spec = dict(spec, version=1, collections=collections)
        self.stats = {}

    def build(self):
        out = self.env.uniq("pack")
        build.build_pack(self.spec, self.src, self.env.key["signing"], self.env.deleg, out, stats=self.stats)
        self.pack = out
        self.man = self.env.manifest(out)
        return self.man

    def links(self):
        return dict((e["path"], e["with"]) for e in self.man["files"] if "with" in e)


CALIBRE = {
    "Lib/Author/Book (1)/Book - Author.epub": b"epub",
    "Lib/Author/Book (1)/Book - Author.pdf": b"pdf",
    "Lib/Author/Book (1)/cover.jpg": b"cover",
    "Lib/Author/Book (1)/metadata.opf": b"opf",
}


class Linking(unittest.TestCase):
    def test_calibre_folder_two_formats_two_sidecars(self):
        w = World(self, CALIBRE, {"c": col("Lib", src="Lib")}, sidecars=SIDE)
        w.build()
        # both sidecars follow the first main file by name
        main = "Lib/Author/Book (1)/Book - Author.epub"
        self.assertEqual(w.links(), {"Lib/Author/Book (1)/cover.jpg": main, "Lib/Author/Book (1)/metadata.opf": main})
        self.assertEqual((w.stats["sidecars_linked"], w.stats["sidecars_unlinked"]), (2, 0))

    def test_flat_same_stem(self):
        w = World(self, {"c/a/Book.pdf": b"1", "c/a/Book.jpg": b"2", "c/a/Other.pdf": b"3"}, {"c": col("C")}, sidecars=SIDE)
        w.build()
        self.assertEqual(w.links(), {"C/a/Book.jpg": "C/a/Book.pdf"})

    def test_unmatched_sidecar_stays_unlinked(self):
        w = World(self, {"c/a/Book.pdf": b"1", "c/a/Poster.jpg": b"2", "c/img/lone.png": b"3"}, {"c": col("C")}, sidecars=SIDE)
        w.build()
        self.assertEqual(w.links(), {})
        self.assertEqual((w.stats["sidecars_linked"], w.stats["sidecars_unlinked"]), (0, 2))

    def test_images_with_no_book_are_not_chained_to_each_other(self):
        w = World(self, {"c/a/x.jpg": b"1", "c/a/x.png": b"2", "c/a/metadata.opf": b"3"}, {"c": col("C")}, sidecars=SIDE)
        w.build()
        self.assertEqual(w.links(), {})

    def test_no_sidecars_key_links_nothing(self):
        w = World(self, CALIBRE, {"c": col("Lib", src="Lib")})
        w.build()
        self.assertEqual(w.links(), {})
        self.assertEqual(w.stats["sidecars_linked"], 0)

    def test_rule_set_is_a_parameter(self):
        files = {"c/a/Book.pdf": b"1", "c/a/Book.jpg": b"2", "c/b/Book.pdf": b"3", "c/b/cover.jpg": b"4", "c/b/metadata.opf": b"5"}
        w = World(self, files, {"c": col("C")}, sidecars={"exts": [".jpg", ".opf"], "rules": ["same-stem"]})
        self.assertEqual(w.build() and w.links(), {"C/a/Book.jpg": "C/a/Book.pdf"})
        w = World(self, files, {"c": col("C")}, sidecars={"exts": [".jpg", ".opf"], "rules": ["calibre-folder"]})
        w.build()
        self.assertEqual(w.links(), {"C/b/cover.jpg": "C/b/Book.pdf", "C/b/metadata.opf": "C/b/Book.pdf"})

    def test_collection_can_switch_linking_off(self):
        w = World(self, {"c/Book.pdf": b"1", "c/Book.jpg": b"2"}, {"c": col("C", sidecars=None)}, sidecars=SIDE)
        w.build()
        self.assertEqual(w.links(), {})
        self.assertNotIn("sidecars", w.man["collections"]["c"])

    def test_bad_sidecar_config_is_refused(self):
        for bad in ({"exts": ["jpg"], "rules": ["same-stem"]}, {"exts": [".jpg"], "rules": ["guess"]}, {"exts": [".jpg"]}, []):
            w = World(self, {"c/a.pdf": b"1"}, {"c": col("C")}, sidecars=bad)
            with self.assertRaises(InvalidSpec):
                w.build()


class Fields(unittest.TestCase):
    def test_default_flag_reaches_manifest(self):
        w = World(self, {"a/x.pdf": b"1", "b/y.pdf": b"2", "c/z.pdf": b"3"},
                  {"a": col("A", default=True), "b": col("B", default=False), "c": col("C")})
        cols = w.build()["collections"]
        self.assertIs(cols["a"]["default"], True)
        self.assertIs(cols["b"]["default"], False)
        self.assertNotIn("default", cols["c"])
        self.assertTrue(manifest.collection_default(cols["a"]))
        self.assertFalse(manifest.collection_default(cols["b"]))
        self.assertFalse(manifest.collection_default(cols["c"]))

    def test_non_boolean_default_refused_at_build(self):
        w = World(self, {"a/x.pdf": b"1"}, {"a": col("A", default="yes")})
        with self.assertRaises(InvalidSpec):
            w.build()

    def test_link_to_missing_path_refused(self):
        files = [{"path": "C/a.jpg", "col": "c", "with": "C/gone.pdf"}]
        with self.assertRaises(InvalidSpec):
            manifest.valid_links(files, strict=InvalidSpec)
        self.assertEqual(manifest.valid_links(files), {})

    def test_cycle_self_sidecar_to_sidecar_cross_collection_and_non_text_refused(self):
        bad = ([{"path": "C/a", "col": "c", "with": "C/b"}, {"path": "C/b", "col": "c", "with": "C/a"}],
               [{"path": "C/a", "col": "c", "with": "C/a"}],
               [{"path": "C/a", "col": "c", "with": "C/b"}, {"path": "C/b", "col": "c", "with": "C/m"}, {"path": "C/m", "col": "c"}],
               [{"path": "C/a", "col": "c", "with": "C/m"}, {"path": "C/m", "col": "d"}],
               [{"path": "C/a", "col": "c", "with": 5}])
        for files in bad:
            with self.assertRaises(InvalidSpec):
                manifest.valid_links(files, strict=InvalidSpec)
            self.assertNotIn("C/a", manifest.valid_links(files))     # the reader never trusts it

    def test_parser_ignores_bad_optional_values(self):
        w = World(self, {"c/Book.pdf": b"1", "c/Book.jpg": b"2"}, {"c": col("C", default=True)}, sidecars=SIDE)
        man = w.build()
        man["collections"]["c"]["default"] = "maybe"
        for e in man["files"]:
            if e["path"] == "C/Book.jpg":
                e["with"] = "C/nope.pdf"
        got = manifest.parse_manifest(json.dumps(man).encode("utf-8"))
        self.assertNotIn("default", got["collections"]["c"])
        self.assertTrue(all("with" not in e for e in got["files"]))

    def test_valid_link_survives_parse_and_verified_load(self):
        w = World(self, {"c/Book.pdf": b"1", "c/Book.jpg": b"2"}, {"c": col("C", default=True)}, sidecars=SIDE)
        w.build()
        v = manifest.load_verified(w.pack, w.env.anchors, now=None, check_expiry=False)
        self.assertEqual(dict((e["path"], e.get("with")) for e in v.man["files"]), {"C/Book.jpg": "C/Book.pdf", "C/Book.pdf": None})
        self.assertIs(v.man["collections"]["c"]["default"], True)

    def test_old_parser_accepts_new_fields(self):
        """Frozen copy of the pre-SESSION-3 checks: a manifest carrying `default` and `with` passes them unchanged,
        so nothing requires or rejects the new fields (old launchers ignore them)."""
        w = World(self, {"c/Book.pdf": b"1", "c/Book.jpg": b"2"}, {"c": col("C", default=True)}, sidecars=SIDE)
        man = w.build()
        self.assertIn("with", json.dumps(man))
        # old check_collection, verbatim apart from the error class
        for cid, c in man["collections"].items():
            assert isinstance(c["title"], dict) and c["type"] in manifest.TYPES and isinstance(c["lang"], str)
            assert isinstance(c["dest"], str) and type(c["atomic"]) is bool and type(c["version"]) is int
        # old per-file checks read only these keys
        for e in man["files"]:
            assert set(("h", "size", "prio", "col", "path")) <= set(e)
        # and today's parser with the raw bytes also accepts it
        manifest.parse_manifest(read(os.path.join(w.pack, "manifest.json")))

    def test_check_collection_strictness_is_publisher_only(self):
        c = dict(col("X"), atomic=False, version=1, default=1)
        manifest.check_collection("x", c)                       # reader: ignores
        with self.assertRaises(InvalidSpec):
            manifest.check_collection("x", c, InvalidSpec, strict=True)


class Split(unittest.TestCase):
    def test_collections_sharing_one_dest_and_folder(self):
        files = {"T/a.epub": b"1", "T/b.epub": b"2", "T/a.pdf": b"3", "T/index.csv": b"4"}
        cols = {"t-epub": col("T", src="T", include=["*.epub"]), "t-pdf": col("T", src="T", include=["*.pdf"]),
                "t-index": col("T", src="T", include=["*.csv"], default=True)}
        w = World(self, files, cols)
        man = w.build()
        got = dict((e["path"], e["col"]) for e in man["files"])
        self.assertEqual(got, {"T/a.epub": "t-epub", "T/b.epub": "t-epub", "T/a.pdf": "t-pdf", "T/index.csv": "t-index"})
        self.assertEqual(set(man["collections"]), set(cols))
        self.assertNotIn("include", man["collections"]["t-epub"])
        self.assertNotIn("src", man["collections"]["t-epub"])
        manifest.parse_manifest(read(os.path.join(w.pack, "manifest.json")))

    def test_overlapping_includes_are_refused(self):
        cols = {"x": col("T", src="T", include=["*.epub"]), "y": col("T", src="T", include=["*"])}
        with self.assertRaises(Exception):
            World(self, {"T/a.epub": b"1"}, cols).build()

    def test_bad_include_refused(self):
        with self.assertRaises(InvalidSpec):
            World(self, {"T/a.epub": b"1"}, {"x": col("T", src="T", include=[])}).build()


class SpecExample(unittest.TestCase):
    def test_samples_spec_example_is_well_formed(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "samples", "spec-example.json")
        if not os.path.exists(path):
            self.skipTest("samples/ is not part of this checkout")
        with open(path, "rb") as f:
            spec = json.loads(f.read().decode("utf-8"))
        cols = build._spec_collections(spec)
        build._excluder(spec)
        self.assertEqual(spec["version"], 5)
        self.assertIsNotNone(build._sidecar_config(spec["sidecars"], "spec"))
        self.assertIn(".thumbnails", spec["exclude_dirs"])
        self.assertTrue(cols["example-favorites"]["default"] and cols["example-system"]["default"])
        self.assertEqual([c for c, v in cols.items() if v.get("default")], ["example-favorites", "example-system"])
        for cid in ("example-manuals-epub", "example-manuals-pdf", "example-manuals-index"):
            self.assertEqual(cols[cid]["dest"], "Example Manuals")
            build._include_patterns(cid, spec["collections"][cid])
        self.assertIn("example-library", cols)
        self.assertNotIn("example-manuals", cols)


if __name__ == "__main__":
    unittest.main()
