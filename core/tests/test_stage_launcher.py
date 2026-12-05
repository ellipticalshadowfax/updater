"""Tools/stage_launcher_folder.py: the first-hop helper. Scratch trees and throwaway test keys only."""
import hashlib
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout

from tests.helpers import Env, read, write
from libsync import build, cli, launcher_release, manifest

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools")
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)
import release_v5 as helper  # noqa: E402
import stage_launcher_folder as stager  # noqa: E402

REPO = os.path.dirname(TOOLS)
SPEC_EXAMPLE = os.path.join(REPO, "samples", "spec-example.json")
INPUTS = os.path.join(REPO, "samples", "release-inputs")
COLLECTION = "launcher-update"


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Stage(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.folder = self.env.path("Launcher")
        write(os.path.join(self.folder, "Launcher.exe"), "program one")
        write(os.path.join(self.folder, "_internal", "base.dll"), "dll")
        write(os.path.join(self.folder, "Tor", "pluggable_transports", "lyrebird.exe"), "pt")
        write(os.path.join(self.folder, "Tor", "same.bin"), "dll")          # same bytes as base.dll
        self.src = self.env.path("src")
        os.makedirs(self.src)

    def stage(self, **kw):
        return stager.stage(self.folder, self.src, **kw)

    def test_copies_the_folder_and_writes_sums_in_sha256sum_layout(self):
        got = self.stage()
        dest = os.path.join(self.src, "Launcher update")
        self.assertEqual(got.dest, dest)
        for f in got.files:
            self.assertEqual(sha(read(os.path.join(dest, *f.path.split("/")))), f.sha256)
        sums = read(os.path.join(dest, "SHA256SUMS.txt"))
        lines = sums.decode().split("\n")
        self.assertEqual(lines[-1], "")
        self.assertIn("%s  Launcher.exe" % sha(b"program one"), lines)
        self.assertIn("%s  Tor/pluggable_transports/lyrebird.exe" % sha(b"pt"), lines)
        self.assertEqual(sorted(l.partition("  ")[2] for l in lines[:-1]), [f.path for f in got.files])
        self.assertEqual(got.sums_sha256, sha(sums))                         # the value a notice names
        self.assertNotIn(b"\r", sums)

    def test_the_list_is_the_one_launcher_release_issue_would_sign(self):
        got = self.stage()
        listed = [(f.path, f.sha256, f.size) for f in launcher_release.scan_folder(self.folder)]
        self.assertEqual([(f.path, f.sha256, f.size) for f in got.files], listed)

    def test_store_gets_each_content_once_under_its_hash(self):
        store = self.env.path("pack", "store")
        os.makedirs(store)
        got = self.stage(store=store)
        names = sorted(os.listdir(store))
        want = sorted(set(f.sha256 for f in got.files) | {got.sums_sha256})
        self.assertEqual(names, want)
        self.assertEqual(len(names), 4 + 1 - 1)                              # base.dll and same.bin share one file
        for n in names:
            self.assertEqual(sha(read(os.path.join(store, n))), n)

    def test_known_hashes_lines_are_what_build_reads_and_cover_every_file(self):
        out = self.env.path("known.txt")
        got = self.stage(known_hashes_out=out)
        parsed = cli._read_known_hashes(out)
        self.assertEqual(parsed["Launcher update/Launcher.exe"], sha(b"program one"))
        self.assertEqual(parsed["Launcher update/SHA256SUMS.txt"], got.sums_sha256)
        self.assertEqual(len(parsed), len(got.files) + 1)

    def test_what_a_release_may_never_name_stops_everything_and_leaves_nothing(self):
        for bad in ("trust.json", "online.json", os.path.join("ClientAuth", "a.auth_private"), "signing.key"):
            write(os.path.join(self.folder, bad), "x")
            with self.assertRaises(stager.StageError):
                self.stage()
            self.assertEqual(os.listdir(self.src), [])
            os.remove(os.path.join(self.folder, bad))

    def test_a_link_in_the_folder_is_refused(self):
        try:
            os.symlink(os.path.join(self.folder, "Launcher.exe"), os.path.join(self.folder, "ln"))
        except (OSError, NotImplementedError, AttributeError):
            self.skipTest("no symlinks here")
        with self.assertRaises(stager.StageError):
            self.stage()
        self.assertEqual(os.listdir(self.src), [])

    def test_it_never_merges_or_overwrites(self):
        os.makedirs(os.path.join(self.src, "Launcher update"))
        with self.assertRaises(stager.StageError):
            self.stage()
        os.rmdir(os.path.join(self.src, "Launcher update"))
        known = self.env.path("k.txt")
        write(known, "mine")
        with self.assertRaises(stager.StageError):
            self.stage(known_hashes_out=known)
        self.assertEqual(read(known), b"mine")
        self.assertEqual(os.listdir(self.src), [])

    def test_a_name_that_is_a_path_is_refused(self):
        for name in ("", "..", "a/b", "a\\b", "C:x"):
            with self.assertRaises(stager.StageError):
                self.stage(name=name)

    def test_missing_folders_are_refused(self):
        with self.assertRaises(stager.StageError):
            stager.stage(self.folder, self.env.path("nope"))
        with self.assertRaises(stager.StageError):
            self.stage(store=self.env.path("nostore"))
        with self.assertRaises(stager.StageError):
            stager.stage(self.env.path("nofolder"), self.src)

    def test_a_folder_with_its_own_sums_file_is_refused(self):
        write(os.path.join(self.folder, "SHA256SUMS.txt"), "x")
        with self.assertRaises(stager.StageError):
            self.stage()

    def test_main_prints_the_hash_and_returns_zero_or_one(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = stager.main([self.folder, "--source", self.src])
        self.assertEqual(rc, 0)
        self.assertEqual(out.getvalue().split()[-1], sha(read(os.path.join(self.src, "Launcher update", "SHA256SUMS.txt"))))
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            self.assertEqual(stager.main([self.folder, "--source", self.src]), 1)       # already staged
        self.assertIn("Nothing was staged", err.getvalue())

    def test_the_staged_folder_builds_as_a_collection_without_sidecar_links(self):
        write(os.path.join(self.folder, "Tk", "logo.png"), "png")                       # would link under same-stem...
        write(os.path.join(self.folder, "Tk", "logo.txt"), "text")                      # ...to this main file
        self.stage()
        spec = {"version": 5, "sidecars": {"exts": [".png"], "rules": ["same-stem"]}, "collections": {
            COLLECTION: {"title": {"en": "Launcher update"}, "type": "data", "lang": "en", "dest": "Launcher update",
                         "src": "Launcher update", "atomic": False, "version": 1, "default": False, "sidecars": None}}}
        pack = self.env.path("pack5")
        build.build_pack(spec, self.src, self.env.key["signing"], self.env.deleg, pack, store=False)
        man = manifest.load_verified(pack, self.env.anchors, now=1700000000).man
        paths = [e["path"] for e in man["files"]]
        self.assertIn("Launcher update/Launcher.exe", paths)
        self.assertIn("Launcher update/SHA256SUMS.txt", paths)
        self.assertEqual(len(paths), 6 + 1)
        self.assertFalse([e for e in man["files"] if e.get("with")])


class SpecExampleWithTheLauncherCollection(unittest.TestCase):
    """Samples/spec-example.json plus samples/release-inputs/launcher-collection.json, on a scratch tree."""

    def setUp(self):
        self.env = Env(self)
        with open(SPEC_EXAMPLE) as f:
            self.spec = json.load(f)
        with open(os.path.join(INPUTS, "launcher-collection.json")) as f:
            self.extra = json.load(f)

    def test_the_draft_collection_is_one_new_optional_collection_with_no_sidecars(self):
        self.assertEqual(list(self.extra), ["collections"])
        (cid, col), = self.extra["collections"].items()
        self.assertNotIn(cid, self.spec["collections"])
        self.assertIs(col["default"], False)
        self.assertIsNone(col["sidecars"])
        self.assertEqual(col["dest"], "Launcher update")
        self.assertEqual(col["src"], "Launcher update")

    def test_the_example_spec_has_two_defaults_and_a_three_way_split(self):
        cols = self.spec["collections"]
        self.assertEqual(sorted(c for c, v in cols.items() if v.get("default")), ["example-favorites", "example-system"])
        split = dict((c, v) for c, v in cols.items() if v["dest"] == "Example Manuals")
        self.assertEqual(sorted(sum((v["include"] for v in split.values()), [])), ["*.csv", "*.epub", "*.pdf"])
        self.assertEqual(len(set(v["src"] for v in split.values())), 1)
        self.assertIn(".thumbnails", self.spec["exclude_dirs"])
        self.assertEqual(cols["example-system"]["dest"], "System")

    def test_the_merged_spec_builds_over_a_scratch_tree_with_every_collection_non_empty(self):
        spec = json.loads(json.dumps(self.spec))
        spec["collections"].update(self.extra["collections"])
        src = self.env.path("src")
        for cid, col in spec["collections"].items():
            d = os.path.join(src, col.get("src", cid))
            if col["dest"] == "Example Manuals":
                for ext in ("epub", "pdf", "csv"):
                    write(os.path.join(d, "a.%s" % ext), cid + ext)
            else:
                write(os.path.join(d, "f.txt"), cid)
        write(os.path.join(src, "Example Favorites", ".thumbnails", "junk.jpg"), "junk")
        pack = self.env.path("pack")
        build.build_pack(spec, src, self.env.key["signing"], self.env.deleg, pack, store=False)
        man = manifest.load_verified(pack, self.env.anchors, now=1700000000).man
        paths = [e["path"] for e in man["files"]]
        self.assertFalse([p for p in paths if ".thumbnails" in p])
        self.assertEqual(len(paths), len(set(paths)))
        self.assertEqual(sorted(set(e["col"] for e in man["files"])), sorted(spec["collections"]))


class BridgeDrafts(unittest.TestCase):
    """Samples/release-inputs/bridges.json and online-bridges-snippet.json must be what the client code accepts."""

    def load(self, name):
        with open(os.path.join(INPUTS, name), "rb") as f:
            return f.read()

    def test_the_system_file_parses_and_every_line_makes_a_torrc(self):
        from fetch import bridges, torrc
        got = bridges.parse_bridges(self.load("bridges.json"))
        self.assertTrue(got["obfs4"] and got["snowflake"])
        self.assertEqual(got["webtunnel"], [])
        for t, lines in got.items():
            for ln in lines:
                text = torrc.build_torrc("/d", 9050, 9051, transport=t, bridge_lines=[ln], pt_paths={t: "/p/lyrebird"})
                self.assertIn("Bridge " + ln, text)

    def test_the_online_json_snippet_carries_the_same_lines(self):
        from fetch import bridges
        snip = json.loads(self.load("online-bridges-snippet.json").decode("utf-8"))
        self.assertEqual(list(snip), ["bridges"])
        merged = bridges.merge(snip["bridges"], {})
        got = bridges.parse_bridges(self.load("bridges.json"))
        self.assertEqual(merged["obfs4"], got["obfs4"])
        self.assertEqual(merged["snowflake"], got["snowflake"])
        self.assertNotIn("onion", snip)                       # the address never goes into a draft in the repo


class NoticeDrafts(unittest.TestCase):
    """Samples/release-inputs/notice-first-hop-*.txt through the real notice code, with throwaway keys."""

    def setUp(self):
        self.env = Env(self)

    def text(self, lang, sums="ab" * 32):
        with open(os.path.join(INPUTS, "notice-first-hop-%s.txt" % lang), "rb") as f:
            raw = f.read().decode("utf-8")
        self.assertEqual(raw.count("@SUMS_SHA256@"), 1)
        return raw.replace("@SUMS_SHA256@", sums).rstrip("\n")

    def issue(self, **kw):
        from libsync import notices, release
        add = {"id": "launcher-first-hop", "date": "2026-12-10",
               "title": {"en": "New program version: install it by hand", "es": "Nueva versión: instálela a mano"},
               "text": {"en": self.text("en"), "es": self.text("es")}}
        return notices.issue_notices(self.env.path("n"), add=add, identifiers=release.default_identifiers(),
                                     scan=release.scan_bytes, **kw)

    def test_both_languages_fit_the_limits_and_name_the_hash_once(self):
        from libsync import notices
        for lang in ("en", "es"):
            t = self.text(lang)
            self.assertLessEqual(len(t), notices.MAX_TEXT)
            self.assertIn("ab" * 32, t)
            self.assertNotIn("@", t)

    def test_it_needs_the_root_and_a_signing_key_alone_cannot_do_it(self):
        from libsync.errors import LibsyncError
        with self.assertRaises(LibsyncError):
            self.issue()                                                           # an address in it, no root key
        with self.assertRaises(LibsyncError):
            self.issue(anchors=self.env.anchors, root_key_path=self.env.key["signing"])
        got = self.issue(anchors=self.env.anchors, root_key_path=self.env.key["root"])
        self.assertTrue(got.signer)
        self.assertTrue(os.path.isfile(self.env.path("n", "notices.json.sig")))


class V5Helpers(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.draft = INPUTS

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = helper.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_merge_spec_adds_the_collection_and_never_overwrites(self):
        out = self.env.path("merged.json")
        rc, text, _ = self.run_main("merge-spec", "--spec", SPEC_EXAMPLE,
                                    "--add", os.path.join(self.draft, "launcher-collection.json"), "--out", out)
        self.assertEqual(rc, 0)
        with open(out) as f:
            merged = json.load(f)
        with open(SPEC_EXAMPLE) as f:
            orig = json.load(f)
        self.assertEqual(sorted(set(merged["collections"]) - set(orig["collections"])), ["launcher-update"])
        merged["collections"].pop("launcher-update")
        self.assertEqual(merged, orig)
        rc, _, err = self.run_main("merge-spec", "--spec", out, "--add", os.path.join(self.draft, "launcher-collection.json"),
                                   "--out", self.env.path("again.json"))
        self.assertEqual(rc, 1)                                  # id already there
        self.assertFalse(os.path.exists(self.env.path("again.json")))
        rc, _, _ = self.run_main("merge-spec", "--spec", out, "--add", os.path.join(self.draft, "launcher-collection.json"), "--out", out)
        self.assertEqual(rc, 1)

    def test_online_bridges_keeps_the_other_settings_and_prints_none_of_them(self):
        online = self.env.path("online.json")
        secret = "a" * 56 + ".onion"
        write(online, json.dumps({"onion": secret, "download": {"mode": "slow"}}))
        rc, text, err = self.run_main("online-bridges", "--online", online, "--bridges", os.path.join(self.draft, "online-bridges-snippet.json"))
        self.assertEqual(rc, 0)
        self.assertNotIn(secret, text + err)
        with open(online) as f:
            got = json.load(f)
        self.assertEqual(got["onion"], secret)
        self.assertEqual(got["download"], {"mode": "slow"})
        with open(os.path.join(self.draft, "online-bridges-snippet.json")) as f:
            self.assertEqual(got["bridges"], json.load(f)["bridges"])
        self.assertFalse(os.path.exists(online + ".tmp"))

    def test_online_bridges_refuses_a_bad_snippet_and_changes_nothing(self):
        online = self.env.path("online.json")
        write(online, json.dumps({"onion": "x"}))
        for bad in ({"bridges": {"obfs4": ["snowflake 1.2.3.4:1 X"]}}, {"bridges": {"meek": ["meek_lite 1.2.3.4:1"]}}, {"nope": 1}):
            snip = self.env.uniq("snip")
            write(snip, json.dumps(bad))
            self.assertEqual(self.run_main("online-bridges", "--online", online, "--bridges", snip)[0], 1)
        self.assertEqual(json.loads(read(online).decode()), {"onion": "x"})

    def test_summary_counts_and_flags_thumbnails(self):
        man = {"version": 5, "collections": {"a": {"default": True, "dest": "A"}, "b": {"dest": "B"}},
               "files": [{"col": "a", "path": "A/x.epub"}, {"col": "a", "path": "A/x.jpg", "with": "A/x.epub"},
                         {"col": "b", "path": "B/.thumbnails/t.jpg"}]}
        path = self.env.path("m.json")
        write(path, json.dumps(man))
        rc, text, _ = self.run_main("summary", path)
        self.assertEqual(rc, 1)
        self.assertIn("thumbnails left: 1", text)
        self.assertIn("1 with a sidecar link", text)
        man["files"].pop()
        write(path, json.dumps(man))
        rc, text, _ = self.run_main("summary", path)
        self.assertEqual(rc, 0)
        self.assertIn("default", text)

    def test_leak_scan_finds_a_forbidden_name_case_insensitively(self):
        f = self.env.path("m.txt")
        write(f, "built by Zebediah on a laptop")
        self.assertEqual(self.run_main("leak-scan", f, "--forbid", "zebediah")[0], 1)
        self.assertEqual(self.run_main("leak-scan", f, "--forbid", "quentin")[0], 0)


if __name__ == "__main__":
    unittest.main()
