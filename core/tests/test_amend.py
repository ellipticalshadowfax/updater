"""Libsync amend: add collections and files to a signed manifest and sign it again, keeping the delegation."""
import json
import os
import unittest

from tests.helpers import Env, NOW, YEAR, ROME, content_files, read, tamper, write
from libsync import amend, cli, manifest
from libsync.errors import InvalidSpec, KeyMismatch, LibsyncError

NOTE = "System-notes/readme.txt"
NEW_COL = {"title": {"en": "Notes"}, "type": "data", "lang": "en", "dest": "System-notes"}


class Amend(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.pack = self.env.build()
        self.extra = self.env.uniq("extra")
        write(os.path.join(self.extra, "readme.txt"), "hello notice")
        self.add = {"collections": {"notes": dict(NEW_COL)},
                    "files": [{"col": "notes", "path": NOTE, "from": "readme.txt"}]}

    def amend(self, add=None, key="signing", out=None, pack=None, **kw):
        kw.setdefault("now", NOW)
        return amend.amend_pack(pack or self.pack, add if add is not None else self.add, self.extra,
                                self.env.key[key], out or self.env.uniq("amended"), self.env.anchors, **kw)

    def verified(self, out):
        return manifest.load_verified(out, self.env.anchors, now=NOW)

    def test_adds_collection_and_file_and_verifies(self):
        out = self.env.uniq("amended")
        man = self.amend(out=out)
        old = self.env.manifest(self.pack)
        v = self.verified(out)                         # signature chain, parse and paths all pass
        self.assertEqual(v.man, man)
        self.assertEqual(man["version"], old["version"] + 1)
        self.assertEqual(len(man["files"]), len(old["files"]) + 1)
        self.assertEqual(self.env.entry(out, NOTE)["col"], "notes")
        self.assertEqual(man["collections"]["notes"]["version"], 1)
        self.assertEqual(man["collections"]["notes"]["atomic"], False)
        old_by_path = dict((e["path"], e) for e in old["files"])
        for e in man["files"]:
            if e["path"] != NOTE:
                self.assertEqual(e, old_by_path[e["path"]])

    def test_keeps_delegation_byte_for_byte(self):
        out = self.env.uniq("amended")
        self.amend(out=out)
        for name in ("delegation.json", "delegation.json.sig"):
            self.assertEqual(read(os.path.join(out, name)), read(os.path.join(self.pack, name)))

    def test_store_holds_only_the_added_file(self):
        out = self.env.uniq("amended")
        self.amend(out=out)
        self.assertEqual(os.listdir(os.path.join(out, "store")), [self.env.entry(out, NOTE)["h"]])
        self.assertEqual(read(os.path.join(out, "store", self.env.entry(out, NOTE)["h"])), b"hello notice")

    def test_input_pack_is_untouched(self):
        before = content_files(self.pack)
        self.amend()
        self.assertEqual(content_files(self.pack), before)

    def test_adding_to_an_existing_collection_raises_its_version(self):
        cols = self.env.manifest(self.pack)["collections"]
        hist = [c for c in cols if cols[c]["dest"] == "Books/History"][0]
        add = {"files": [{"col": hist, "path": "Books/History/extra.txt", "from": "readme.txt"}]}
        man = self.amend(add)
        self.assertEqual(man["collections"][hist]["version"], cols[hist]["version"] + 1)
        for c in cols:
            if c != hist:
                self.assertEqual(man["collections"][c], cols[c])

    def test_large_file_gets_block_fields_and_list(self):
        write(os.path.join(self.extra, "big.bin"), b"x" * 20)
        out = self.env.uniq("amended")
        add = {"collections": {"notes": dict(NEW_COL)},
               "files": [{"col": "notes", "path": "System-notes/big.bin", "from": "big.bin"}]}
        self.amend(add, out=out, block_size=8)
        e = self.env.entry(out, "System-notes/big.bin")
        self.assertEqual(e["bs"], 8)
        self.assertEqual(os.listdir(os.path.join(out, "blocks")), [e["h"]])
        self.verified(out)

    def test_amended_pack_installs_over_the_old_release(self):
        lib, _ = self.env.installed()
        out = self.env.uniq("amended")
        self.amend(out=out)
        self.env.do_import(lib, out)
        self.assertEqual(read(os.path.join(lib, "System-notes", "readme.txt")), b"hello notice")
        self.assertTrue(os.path.exists(os.path.join(lib, *ROME.split("/"))))

    def test_refuses_existing_collection_and_existing_path(self):
        existing = list(self.env.manifest(self.pack)["collections"])[0]
        with self.assertRaises(InvalidSpec):
            self.amend({"collections": {existing: dict(NEW_COL)}})
        with self.assertRaises(InvalidSpec):
            self.amend({"files": [{"col": existing, "path": ROME, "from": "readme.txt"}]})
        dup = {"collections": {"notes": dict(NEW_COL)},
               "files": [{"col": "notes", "path": NOTE, "from": "readme.txt"},
                         {"col": "notes", "path": NOTE, "from": "readme.txt"}]}
        with self.assertRaises(InvalidSpec):
            self.amend(dup)

    def test_refuses_bad_additions(self):
        bad = [
            {"files": [{"col": "nope", "path": "x/y.txt", "from": "readme.txt"}]},                        # unknown collection
            {"collections": {"notes": dict(NEW_COL)},
             "files": [{"col": "notes", "path": "System-notes/../a.txt", "from": "readme.txt"}]},         # bad path
            {"collections": {"notes": dict(NEW_COL)},
             "files": [{"col": "notes", "path": "Elsewhere/a.txt", "from": "readme.txt"}]},               # outside dest
            {"collections": {"notes": dict(NEW_COL)},
             "files": [{"col": "notes", "path": NOTE, "from": "../readme.txt"}]},                         # outside source
            {"collections": {"notes": dict(NEW_COL)},
             "files": [{"col": "notes", "path": NOTE, "from": "missing.txt"}]},                           # no such file
            {"collections": {"notes": dict(NEW_COL, type="bogus")}},                                      # bad type
            {"collections": {"notes": dict(NEW_COL)}, "files": [{"col": "notes", "path": NOTE}]},         # no 'from'
            {"collections": {"notes": dict(NEW_COL)},
             "files": [{"col": "notes", "path": NOTE, "from": "readme.txt", "prio": "high"}]},            # bad prio
        ]
        for add in bad:
            out = self.env.uniq("amended")
            with self.assertRaises(LibsyncError, msg=json.dumps(add)):
                self.amend(add, out=out)
            self.assertFalse(os.path.exists(out), "nothing may be written on a refusal: %s" % json.dumps(add))
        with self.assertRaises(InvalidSpec):
            self.amend([])

    def test_refuses_a_non_empty_output_folder(self):
        out = self.env.uniq("amended")
        write(os.path.join(out, "keep.txt"), "x")
        with self.assertRaises(InvalidSpec):
            self.amend(out=out)
        self.assertEqual(os.listdir(out), ["keep.txt"])

    def test_refuses_a_key_that_is_not_the_delegated_one(self):
        out = self.env.uniq("amended")
        with self.assertRaises(KeyMismatch):
            self.amend(key="rogue", out=out)
        self.assertFalse(os.path.exists(out))

    def test_verifies_the_input_before_amending(self):
        bad = self.env.clone(self.pack)
        tamper(os.path.join(bad, "manifest.json"))
        with self.assertRaises(LibsyncError):
            self.amend(pack=bad)
        sig_bad = self.env.clone(self.pack)
        tamper(os.path.join(sig_bad, "manifest.json.sig"))
        with self.assertRaises(LibsyncError):
            self.amend(pack=sig_bad)

    def test_refuses_an_expired_delegation(self):
        with self.assertRaises(LibsyncError):
            self.amend(now=NOW + 2 * YEAR)

    def test_cli(self):
        addf = self.env.path("add.json")
        write(addf, json.dumps(self.add))
        trust = self.env.path("trust.json")
        self.env.anchors.save(trust)
        out = self.env.uniq("amended")
        args = ["amend", "--pack", self.pack, "--add", addf, "--source", self.extra,
                "--key", self.env.key["signing"], "--trust", trust, "--out", out, "--now", str(NOW)]
        self.assertEqual(cli.main(args), 0)
        self.assertEqual(self.verified(out).man["version"], self.env.manifest(self.pack)["version"] + 1)
        self.assertEqual(cli.main(args), 1)             # output folder now in use: reported, not a traceback


if __name__ == "__main__":
    unittest.main()
