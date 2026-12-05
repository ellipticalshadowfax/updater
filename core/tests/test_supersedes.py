"""Optional manifest fields `supersedes` and `notes`: lenient parser, strict publisher-side validation."""
import contextlib
import copy
import io
import json
import os
import shutil
import unittest
from unittest import mock

from tests.helpers import Env, NOW, ROME, SAMPLES, read, sha, snapshot, write
from libsync import amend, build, check, cli, faults, importer, manifest, pairs, release, report, selection, state, supersedes
from libsync import plan as planmod
from libsync.errors import InvalidManifest, InvalidSpec


class Boom(Exception):
    pass

H1, H2 = sha(b"one"), sha(b"two")


def man_dict(**extra):
    files = [{"path": "Lib/Author/X.pdf", "h": sha(b"x"), "size": 1, "prio": 0, "col": "c"},
             {"path": "Lib/Author/Y.pdf", "h": sha(b"y"), "size": 1, "prio": 0, "col": "c"}]
    man = {"format": 1, "version": 2,
           "collections": {"c": {"title": {"en": "C"}, "type": "books", "lang": "en", "dest": "Lib",
                                 "atomic": False, "version": 1}},
           "files": files}
    man.update(extra)
    return man


def entry(old="Lib/A/x.pdf", by="Lib/Author/X.pdf", h=H1, **kw):
    e = {"old": old, "h": h, "by": by}
    e.update(kw)
    return e


def parse(man):
    return manifest.parse_manifest(json.dumps(man).encode("utf-8"))


class ManifestFieldsTests(unittest.TestCase):
    def test_valid_entries_kept(self):
        ents = [entry("Lib/A/x.pdf", "Lib/Author/X.pdf", H1), entry("Lib/B/y.pdf", "Lib/Author/X.pdf", H2)]
        man = man_dict(supersedes=ents)
        self.assertEqual(manifest.valid_supersedes(man), ents)
        self.assertEqual(manifest.valid_supersedes(man, strict=InvalidManifest), ents)
        self.assertEqual(parse(man)["supersedes"], ents)

    def bad_cases(self):
        return [
            ("Lib/Author/X.pdf", entry(old="Lib/Author/X.pdf", by="Lib/Author/Y.pdf")),   # old also listed
            ("lib/author/x.PDF", entry(old="lib/author/x.PDF", by="Lib/Author/Y.pdf")),   # case only
            ("Lib/D/d.pdf", entry(old="Lib/D/d.pdf", by="Lib/Missing.pdf")),              # by not listed
            ("Lib/E/e.pdf", entry(old="Lib/E/e.pdf", h="abc")),                           # h not 64 hex
            ("Lib/F/f.pdf", entry(old="Lib/F/f.pdf", h=H1.upper())),                      # h not lowercase
            ("Lib/G/g.pdf", entry(old="Lib/G/g.pdf", h=H1 + "\n")),                       # trailing newline
            ("Lib/H/h.pdf", {"old": "Lib/H/h.pdf", "h": 5, "by": "Lib/Author/X.pdf"}),   # non-string field
            ("Lib/I/i.pdf", {"old": "Lib/I/i.pdf", "h": H1, "by": ["Lib/Author/X.pdf"]}),
            ("../escape.pdf", entry(old="../escape.pdf")),                                # invalid path
        ]

    def test_bad_entries_dropped(self):
        good = entry("Lib/A/x.pdf", "Lib/Author/X.pdf", H1)
        keep = entry("Lib/K/k.pdf", "Lib/Author/Y.pdf", H2, extra="ignored")
        dup = entry("Lib/A/x.pdf", "Lib/Author/Y.pdf", H2)
        for name, bad in self.bad_cases() + [("duplicate old", dup)]:
            man = man_dict(supersedes=[good, bad, keep])
            got = manifest.valid_supersedes(man)
            self.assertEqual(got, [good, {"old": "Lib/K/k.pdf", "h": H2, "by": "Lib/Author/Y.pdf"}], name)
        self.assertEqual(manifest.valid_supersedes(man_dict(supersedes=[good, {"old": 1}, "text", None])), [good])

    def test_duplicate_old_differing_by_case(self):
        a, b = entry("Lib/A/x.pdf"), entry("Lib/a/X.PDF")
        self.assertEqual(manifest.valid_supersedes(man_dict(supersedes=[a, b])), [a])

    def test_extra_key_kept_entry_ignored_key(self):
        got = manifest.valid_supersedes(man_dict(supersedes=[entry(note="hi")]))
        self.assertEqual(got, [entry()])

    def test_strict_names_the_path(self):
        dup = entry("Lib/A/x.pdf")
        for name, bad in self.bad_cases() + [("duplicate old", dup)]:
            man = man_dict(supersedes=[dup, bad] if name == "duplicate old" else [bad])
            with self.assertRaises(InvalidManifest) as cm:
                manifest.valid_supersedes(man, strict=InvalidManifest)
            self.assertIn(bad["old"], str(cm.exception), name)
        for junk in ("text", {"a": 1}):
            with self.assertRaises(InvalidManifest):
                manifest.valid_supersedes(man_dict(supersedes=junk), strict=InvalidManifest)

    def test_entry_limit(self):
        ents = [entry("Lib/Old/%d.pdf" % i) for i in range(manifest.MAX_SUPERSEDES + 1)]
        man = man_dict(supersedes=ents)
        with self.assertRaises(InvalidManifest):
            manifest.valid_supersedes(man, strict=InvalidManifest)
        self.assertNotIn("supersedes", parse(man))
        ok = man_dict(supersedes=ents[:manifest.MAX_SUPERSEDES])
        self.assertEqual(len(manifest.valid_supersedes(ok, strict=InvalidManifest)), manifest.MAX_SUPERSEDES)

    def test_parse_drops_bad_and_removes_empty(self):
        self.assertNotIn("supersedes", parse(man_dict(supersedes="nope")))
        self.assertNotIn("supersedes", parse(man_dict(supersedes=[entry(h="zz"), {"old": 3}])))
        self.assertNotIn("supersedes", parse(man_dict(supersedes=[])))
        mixed = parse(man_dict(supersedes=[entry(h="zz"), entry("Lib/K/k.pdf")]))
        self.assertEqual(mixed["supersedes"], [entry("Lib/K/k.pdf")])

    def test_notes(self):
        man = man_dict(notes={"en": "Hello", "es": "Hola", "": "no language", "fr": 5, "de": "x" * 2001, "it": ""})
        self.assertEqual(manifest.valid_notes(man), {"en": "Hello", "es": "Hola"})
        edge = man_dict(notes={"en": "x" * manifest.MAX_NOTE_CHARS})
        self.assertEqual(manifest.valid_notes(edge, strict=InvalidManifest), edge["notes"])
        for bad in ({"": "t"}, {"fr": 5}, {"de": "x" * 2001}, ["en"], "text"):
            with self.assertRaises(InvalidManifest):
                manifest.valid_notes(man_dict(notes=bad), strict=InvalidManifest)
        self.assertEqual(parse(man)["notes"], {"en": "Hello", "es": "Hola"})
        self.assertNotIn("notes", parse(man_dict(notes={"fr": 5})))
        self.assertNotIn("notes", parse(man_dict(notes="text")))

    def test_manifest_without_fields_unchanged(self):
        man = man_dict()
        before = copy.deepcopy(man)
        got = parse(man)
        self.assertEqual(got, before)
        self.assertNotIn("supersedes", got)
        self.assertNotIn("notes", got)
        self.assertEqual(manifest.valid_supersedes(man), [])
        self.assertEqual(manifest.valid_notes(man), {})


NEW_ROME = "Books/History/ancient/Rome (2nd ed).txt"
NEW_GREECE = "Books/History/ancient/Greece (2nd ed).txt"
OLD_GREECE = "Books/History/ancient/greece.txt"


class PublisherTests(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.pack1 = self.env.build(version=1)
        self.src2 = self.env.source()                  # release 2: Rome and Greece renamed
        base = os.path.join(self.src2, "placeholder-history-en", "ancient")
        shutil.move(os.path.join(base, "rome.txt"), os.path.join(base, "Rome (2nd ed).txt"))
        shutil.move(os.path.join(base, "greece.txt"), os.path.join(base, "Greece (2nd ed).txt"))
        self.pairs = [(ROME, NEW_ROME), (OLD_GREECE, NEW_GREECE)]

    def build2(self, out=None, version=2, **kw):
        out = out or self.env.uniq("pack")
        build.build_pack(self.env.spec(version), self.src2, self.env.key["signing"], self.env.deleg, out, **kw)
        return out

    def file(self, name, text):
        p = self.env.path(name)
        write(p, text)
        return p

    def new_files(self):
        return [{"path": NEW_ROME}, {"path": NEW_GREECE}]

    def test_read_pairs_json_and_csv(self):
        want = [("a/x.pdf", "b/X.pdf"), ("a/y.pdf", "b/Y.pdf")]
        self.assertEqual(supersedes.read_pairs(self.file("p.json", json.dumps([list(p) for p in want]))), want)
        self.assertEqual(supersedes.read_pairs(self.file("p1.csv", "a/x.pdf,b/X.pdf\na/y.pdf,b/Y.pdf\n")), want)
        csv_text = "old,new,confidence,reason\n\na/x.pdf,b/X.pdf,0.9,stem\n  \na/y.pdf,\"b/Y.pdf\",1.0,moves\n"
        self.assertEqual(supersedes.read_pairs(self.file("p2.csv", csv_text)), want)
        self.assertEqual(supersedes.read_pairs(self.file("p3.csv", "old_path,new_path\r\na/x.pdf,b/X.pdf\r\na/y.pdf,b/Y.pdf\r\n")), want)
        for name, text, needle in (("bad1.csv", "a/x.pdf,b/X.pdf\nonly-one\n", "line 2"),
                                   ("bad2.csv", "old,new\n,b/X.pdf\n", "line 2"),
                                   ("bad3.json", '[["a","b"],["c"]]', "entry 2"),
                                   ("bad4.json", '[["a","b"', "bad4.json")):
            with self.assertRaises(InvalidSpec) as cm:
                supersedes.read_pairs(self.file(name, text))
            self.assertIn(name, str(cm.exception))
            self.assertIn(needle, str(cm.exception))

    def test_build_entries_errors(self):
        prev = self.env.manifest(self.pack1)
        files = self.new_files()
        ok = supersedes.build_entries([(OLD_GREECE, NEW_GREECE), (ROME, NEW_ROME)], prev, files)
        self.assertEqual([e["old"] for e in ok], sorted([ROME, OLD_GREECE]))
        self.assertEqual(ok[0], {"old": OLD_GREECE, "h": self.env.entry(self.pack1, OLD_GREECE)["h"], "by": NEW_GREECE})
        cases = [("Books/Nope/gone.txt", [("Books/Nope/gone.txt", NEW_ROME)], files),            # not in previous pack
                 ("Books/Nope/new.txt", [(ROME, "Books/Nope/new.txt")], files),                  # by not listed
                 (ROME, [(ROME, NEW_ROME), (ROME, NEW_GREECE)], files),                          # duplicate old
                 (ROME, [(ROME, NEW_ROME)], files + [{"path": ROME}])]                           # old still listed
        for path, pairs, fl in cases:
            with self.assertRaises(InvalidSpec) as cm:
                supersedes.build_entries(pairs, prev, fl)
            self.assertIn(path, str(cm.exception))

    def test_build_writes_fields(self):
        out = self.build2(supersedes=list(reversed(self.pairs)), prev_pack=self.pack1, notes={"en": "x"})
        man = self.env.manifest(out)
        h = lambda p: self.env.entry(self.pack1, p)["h"]
        want = sorted([{"old": ROME, "h": h(ROME), "by": NEW_ROME},
                       {"old": OLD_GREECE, "h": h(OLD_GREECE), "by": NEW_GREECE}], key=lambda e: e["old"])
        self.assertEqual(man["supersedes"], want)
        self.assertEqual(man["notes"], {"en": "x"})
        parsed = manifest.parse_manifest(read(os.path.join(out, "manifest.json")))
        self.assertEqual(parsed["supersedes"], want)
        self.assertEqual(manifest.load_verified(out, self.env.anchors, now=NOW).man["supersedes"], want)
        plain = self.env.manifest(self.build2())
        self.assertNotIn("supersedes", plain)
        self.assertNotIn("notes", plain)

    def test_build_requires_prev_pack(self):
        with self.assertRaises(InvalidSpec):
            self.build2(supersedes=self.pairs)
        with self.assertRaises(InvalidSpec) as cm:                    # a bad pair stops the build and names the path
            self.build2(supersedes=[("Books/Nope/gone.txt", NEW_ROME)], prev_pack=self.pack1)
        self.assertIn("Books/Nope/gone.txt", str(cm.exception))
        with self.assertRaises(InvalidSpec):
            self.build2(notes={"en": "x" * 2001})

    def test_amend_keeps_fields(self):
        pack2 = self.build2(supersedes=self.pairs, prev_pack=self.pack1, notes={"en": "hi", "es": "hola"})
        extra = self.env.uniq("extra")
        write(os.path.join(extra, "n.txt"), "notice")
        add = {"collections": {"notes": {"title": {"en": "Notes"}, "type": "data", "lang": "en", "dest": "System-notes"}},
               "files": [{"col": "notes", "path": "System-notes/n.txt", "from": "n.txt"}]}
        out = self.env.uniq("amended")
        man = amend.amend_pack(pack2, add, extra, self.env.key["signing"], out, self.env.anchors, now=NOW)
        old = self.env.manifest(pack2)
        self.assertEqual(man["supersedes"], old["supersedes"])
        self.assertEqual(man["notes"], old["notes"])
        self.assertEqual(self.env.manifest(out)["supersedes"], old["supersedes"])
        self.assertEqual(manifest.load_verified(out, self.env.anchors, now=NOW).man["supersedes"], old["supersedes"])
        # a pack without the fields stays without them
        plain = amend.amend_pack(self.pack1, add, extra, self.env.key["signing"], self.env.uniq("amended"),
                                 self.env.anchors, now=NOW)
        self.assertNotIn("supersedes", plain)
        self.assertNotIn("notes", plain)

    def test_amend_refuses_broken_fields(self):
        pack2 = self.build2(supersedes=self.pairs, prev_pack=self.pack1)
        extra = self.env.uniq("extra")
        write(os.path.join(extra, "n.txt"), "notice")
        # the old path would reappear as a listed file
        add = {"collections": {"back": {"title": {"en": "B"}, "type": "data", "lang": "en", "dest": "Books/History"}},
               "files": [{"col": "back", "path": ROME, "from": "n.txt"}]}
        out = self.env.uniq("amended")
        with self.assertRaises(InvalidSpec) as cm:
            amend.amend_pack(pack2, add, extra, self.env.key["signing"], out, self.env.anchors, now=NOW)
        self.assertIn(ROME, str(cm.exception))
        self.assertFalse(os.path.exists(out) and os.listdir(out))
        # a by that vanished: the carried entries are checked against the amended file list
        broken = self.env.clone(pack2)
        self.env.rewrite_manifest(broken, lambda m: m.update(files=[e for e in m["files"] if e["path"] != NEW_ROME]))
        # the lenient reader drops the entry whose by vanished, so amend carries the rest and still succeeds
        man = amend.amend_pack(broken, {}, extra, self.env.key["signing"], self.env.uniq("amended"), self.env.anchors, now=NOW)
        self.assertEqual([e["old"] for e in man["supersedes"]], [OLD_GREECE])

    def test_release_passes_fields(self):
        out = self.env.uniq("rel")
        res = release.release(self.env.spec(2), self.src2, self.env.key["signing"], self.env.deleg, self.env.anchors,
                              out, now=NOW, scan_defaults=False, supersedes=self.pairs, prev_pack=self.pack1,
                              notes={"en": "Reorganized."})
        self.assertEqual(res.version, 2)
        v = manifest.load_verified(out, self.env.anchors, now=NOW)
        self.assertEqual([e["old"] for e in v.man["supersedes"]], sorted([ROME, OLD_GREECE]))
        self.assertEqual(v.man["notes"], {"en": "Reorganized."})

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_cli_flags(self):
        spec = self.env.path("spec2.json")
        write(spec, json.dumps(self.env.spec(2)))
        pairs = self.file("pairs.csv", "old,new,confidence,reason\n%s,%s,1,x\n%s,%s,1,x\n" % ((ROME, NEW_ROME) + (OLD_GREECE, NEW_GREECE)))
        notes = self.file("notes.json", json.dumps({"en": "x"}))
        base = ["--spec", spec, "--source", self.src2, "--key", self.env.key["signing"], "--delegation", self.env.deleg]
        out = self.env.uniq("clipack")
        code, _o, err = self.run_cli("build", *(base + ["--out", out, "--supersedes", pairs, "--prev-pack", self.pack1,
                                                         "--notes", notes]))
        self.assertEqual(code, 0, err)
        api = self.build2(supersedes=self.pairs, prev_pack=self.pack1, notes={"en": "x"})
        self.assertEqual(self.env.manifest(out), self.env.manifest(api))
        # release takes the same three flags (built and verified, not pushed)
        trust = self.env.path("trust.json")
        self.env.anchors.save(trust)
        rel = self.env.uniq("clirel")
        code, o, err = self.run_cli("release", *(base + ["--out", rel, "--trust", trust, "--supersedes", pairs,
                                                          "--prev-pack", self.pack1, "--notes", notes, "--dry-run", "--now", str(NOW)]))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.env.manifest(rel)["supersedes"], self.env.manifest(api)["supersedes"])
        self.assertEqual(self.env.manifest(rel)["notes"], {"en": "x"})
        # --supersedes without --prev-pack is a plain error, nothing built
        bad = self.env.uniq("clibad")
        code, _o, err = self.run_cli("build", *(base + ["--out", bad, "--supersedes", pairs]))
        self.assertEqual(code, 1)
        self.assertIn("--prev-pack", err)
        self.assertFalse(os.path.exists(bad))


# ---- the planner ------------------------------------------------------------------------------------------------

A, B, B2, C = "Lib/A/x.pdf", "Lib/B/y.pdf", "Lib/B2/y.pdf", "Lib/C/z.cat"
X, Y = "Lib/Author/X.pdf", "Lib/Author/Y.pdf"
PAIRS = [(A, X), (B, Y), (B2, Y)]
BA, BB, BC, BX, BY = b"a", b"bb", b"ccc", b"a2", b"b2b"


def lp(lib, rel):
    return os.path.join(lib, *rel.split("/"))


def tree(root, files):
    for rel, data in files.items():
        write(os.path.join(root, "c", *rel.split("/")), data)
    return root


class ReorgFixture(object):
    atomic = False

    def setUp(self):
        self.env = Env(self)
        self.src1 = tree(self.env.uniq("s"), {"A/x.pdf": BA, "B/y.pdf": BB, "B2/y.pdf": BB, "C/z.cat": BC})
        self.src2 = tree(self.env.uniq("s"), {"Author/X.pdf": BX, "Author/Y.pdf": BY})   # C/z.cat is dropped, with no entry
        self.pack1 = self.build(self.src1, 1)
        self.lib = self.env.lib()
        self.env.do_import(self.lib, self.pack1)

    def spec(self, version):
        return {"version": version, "collections": {"c": {"title": {"en": "C"}, "type": "books", "lang": "en",
                                                          "dest": "Lib", "atomic": self.atomic, "version": 1}}}

    def build(self, src, version, strip=False, **kw):
        out = self.env.uniq("pack")
        build.build_pack(self.spec(version), src, self.env.key["signing"], self.env.deleg, out, **kw)
        if strip:
            shutil.rmtree(os.path.join(out, "store"))
        return out

    def pack2(self, strip=False, pairs=PAIRS, prev=None, src=None):
        return self.build(src or self.src2, 2, strip=strip, supersedes=pairs, prev_pack=prev or self.pack1)

    def run_import(self, pack, lib=None, **kw):
        """(plan, result): the plan the import is about to follow, then the import itself."""
        lib = lib or self.lib
        plan = importer._prepare(lib, pack, self.env.anchors, NOW, verify=False, **kw)[3]
        return plan, self.env.do_import(lib, pack, **kw)

    def assert_there(self, *rels):
        for r in rels:
            self.assertTrue(os.path.isfile(lp(self.lib, r)), r)

    def assert_gone(self, *rels):
        for r in rels:
            self.assertFalse(os.path.exists(lp(self.lib, r)), r)

    def assert_retired(self, *rels):
        for r in rels:
            self.assertTrue(os.path.isfile(lp(self.lib, "_Removed/" + r)), r)
            self.assertFalse(os.path.exists(lp(self.lib, r)), r)

    def assert_untouched(self, plan, *rels):
        self.assertEqual(plan.replaced, [])
        self.assertEqual([r for r, _s in plan.retire], [])
        self.assert_there(*rels)


class PlannerTests(ReorgFixture, unittest.TestCase):
    def test_replaced_old_retired_and_listed(self):
        plan, res = self.run_import(self.pack2())
        self.assertEqual(plan.replaced, [(A, X, len(BA)), (B, Y, len(BB)), (B2, Y, len(BB))])
        self.assert_retired(A, B, B2)
        self.assertEqual(read(lp(self.lib, X)), BX)
        self.assertEqual(read(lp(self.lib, Y)), BY)
        self.assertEqual([k for k, _s in plan.kept], [C])
        self.assertEqual(plan.deleted, [])
        self.assertEqual(sorted(r for r, _s in plan.retire), [A, B, B2])
        self.assert_there(C)
        have = state.load_state(self.lib)["have"]
        self.assertEqual(sorted(have), sorted([X, Y, C]))
        self.assertEqual(res.retired, 3)

    def test_old_hash_mismatch_stays(self):
        other = tree(self.env.uniq("s"), {"A/x.pdf": b"another edition", "B/y.pdf": BB, "B2/y.pdf": BB, "C/z.cat": BC})
        lib = self.env.lib()                                  # a drive holding a different edition of A at the old path
        self.env.do_import(lib, self.build(other, 1))
        plan, _res = self.run_import(self.pack2(), lib=lib)
        self.assertEqual(plan.replaced, [(B, Y, len(BB)), (B2, Y, len(BB))])
        self.assertTrue(os.path.isfile(lp(lib, A)))
        self.assertEqual(read(lp(lib, A)), b"another edition")
        self.assertIn(A, [k for k, _s in plan.kept])
        self.assertTrue(os.path.isfile(lp(lib, X)))            # the replacement still arrives, it just retires nothing

    def test_by_not_arrived_old_stays_then_applies(self):
        plan, res = self.run_import(self.pack2(strip=True))
        self.assertEqual(sorted(plan.missing), [X, Y])
        self.assert_untouched(plan, A, B, B2, C)
        self.assertEqual(sorted(res.missing), [X, Y])
        full = self.pack2()
        plan2, _res = self.run_import(full)
        self.assertEqual([r[:2] for r in plan2.replaced], [(A, X), (B, Y), (B2, Y)])
        self.assert_retired(A, B, B2)
        self.assert_there(X, Y, C)

    def test_declined_update_keeps_old(self):
        pack = self.pack2()
        plan, _res = self.run_import(pack, accept_updates=set())
        self.assertEqual(plan.refused, [X, Y])
        self.assert_untouched(plan, A, B, B2, C)
        self.assert_gone(X, Y)
        self.assertEqual(plan.stage, [])
        self.assertEqual(plan.missing, [])
        self.assertEqual(plan.fetch, [])
        plan2, _res = self.run_import(pack, accept_updates={X})   # partial: only the first replacement is accepted
        self.assertEqual(plan2.replaced, [(A, X, len(BA))])
        self.assertEqual(plan2.refused, [Y])
        self.assert_retired(A)
        self.assert_there(B, B2)
        self.assert_gone(Y)

    def test_unwanted_by_keeps_old(self):
        selection.freeze_current(self.lib)                       # X and Y are new and not ticked
        pack = self.pack2()
        plan, _res = self.run_import(pack)
        self.assert_untouched(plan, A, B, B2, C)
        self.assert_gone(X, Y)
        plan2, _res = self.run_import(pack, accept_updates={X})   # the Updates list ticks it: it comes and replaces
        self.assertEqual(plan2.replaced, [(A, X, len(BA))])
        self.assert_retired(A)
        self.assert_there(X, B, B2)
        self.assert_gone(Y)

    def test_tombstoned_by_keeps_old(self):
        st = state.load_state(self.lib)
        st["removed"] = [sha(BX)]
        state.save_state(self.lib, st)
        plan, _res = self.run_import(self.pack2())
        self.assertEqual(plan.skipped_removed, 1)
        self.assertEqual(plan.replaced, [(B, Y, len(BB)), (B2, Y, len(BB))])
        self.assert_there(A)
        self.assert_gone(X)
        self.assert_retired(B, B2)

    def test_old_already_gone(self):
        os.remove(lp(self.lib, A))
        plan, _res = self.run_import(self.pack2())
        self.assertEqual([r[:2] for r in plan.replaced], [(B, Y), (B2, Y)])
        self.assertNotIn(A, [r for r, _s in plan.retire])
        self.assert_there(X)

    def test_old_ticked_for_deletion_retired_once(self):
        plan, _res = self.run_import(self.pack2(), delete_removed={A, C})
        self.assertEqual(sorted(r for r, _s in plan.retire), [A, B, B2, C])      # each exactly once
        self.assertEqual(plan.deleted, [(C, len(BC))])
        self.assertEqual([r[0] for r in plan.replaced], [A, B, B2])
        self.assert_retired(A, B, B2, C)

    def test_self_heal(self):
        both = tree(self.env.uniq("s"), {"A/x.pdf": BA, "B/y.pdf": BB, "B2/y.pdf": BB, "C/z.cat": BC,
                                         "Author/X.pdf": BX, "Author/Y.pdf": BY})
        pack1 = self.build(both, 1)                              # an older launcher kept both
        lib = self.env.lib()
        self.env.do_import(lib, pack1)
        self.assertTrue(os.path.isfile(lp(lib, X)) and os.path.isfile(lp(lib, A)))
        pack2 = self.pack2(strip=True, prev=pack1)               # manifest only: any fetch would show in plan.missing
        plan, res = self.run_import(pack2, lib=lib)
        self.assertEqual(plan.missing, [])
        self.assertEqual(plan.stage, [])
        self.assertEqual([r[:2] for r in plan.replaced], [(A, X), (B, Y), (B2, Y)])
        self.assertEqual(res.missing, [])
        for r in (A, B, B2):
            self.assertTrue(os.path.isfile(lp(lib, "_Removed/" + r)), r)
            self.assertFalse(os.path.exists(lp(lib, r)), r)
        self.assertTrue(os.path.isfile(lp(lib, X)) and os.path.isfile(lp(lib, Y)))

    def test_deferred_atomic_keeps_old(self):
        self.atomic = True
        lib = self.env.lib()
        self.env.do_import(lib, self.build(self.src1, 1))
        plan, _res = self.run_import(self.pack2(strip=True), lib=lib)
        self.assertEqual(plan.deferred, ["c"])
        self.assertEqual(plan.replaced, [])
        self.assertEqual(plan.retire, [])
        for r in (A, B, B2, C):
            self.assertTrue(os.path.isfile(lp(lib, r)), r)

    def test_no_double_with_hash_move(self):
        copy = tree(self.env.uniq("s"), {"Author/X.pdf": BX, "Author/Y.pdf": BY, "Copy/x.pdf": BA})
        plan, _res = self.run_import(self.pack2(src=copy))
        self.assertEqual([m[:2] for m in plan.moves], [(A, "Lib/Copy/x.pdf")])      # A is a hash move, not a replacement
        self.assertEqual([r[:2] for r in plan.replaced], [(B, Y), (B2, Y)])
        self.assertEqual(sorted(r for r, _s in plan.retire), [B, B2])
        self.assertEqual(len(set(plan.retire)), len(plan.retire))
        self.assert_gone(A)
        self.assertFalse(os.path.exists(lp(self.lib, "_Removed/" + A)))
        self.assertEqual(read(lp(self.lib, "Lib/Copy/x.pdf")), BA)
        self.assert_there(X)

    def test_entries_not_validated_by_the_pack_are_still_filtered(self):
        pack = self.pack2()
        self.env.do_import(self.lib, pack)                       # X and Y are installed and listed
        man = self.env.manifest(pack)
        man["supersedes"] = [entry(X, Y, sha(BX)), entry("Lib/Nope.pdf", "Lib/Missing.pdf", sha(BA)), {"old": 5}]
        st = state.load_state(self.lib)
        plan = planmod.make_plan(self.lib, man, st, lambda h, size: None, set())
        self.assertEqual(plan.replaced, [])
        self.assertNotIn(X, [r for r, _s in plan.retire])
        self.assertEqual(plan.missing, [])


# ---- changes, summary, counts -----------------------------------------------------------------------------------

class ChangesTests(ReorgFixture, unittest.TestCase):
    def classify(self, pack, lib=None, **kw):
        return importer.changes(lib or self.lib, pack, self.env.anchors, NOW, **kw)

    def test_updated_item_has_replaces(self):
        ch = self.classify(self.pack2())
        by_path = dict((i["path"], i) for i in ch.updated)
        self.assertEqual(sorted(by_path), [X, Y])
        self.assertEqual(by_path[X]["replaces"], [A])
        self.assertEqual(by_path[X]["old_size"], len(BA))
        self.assertEqual(by_path[Y]["replaces"], [B, B2])               # both duplicate olds, sorted
        self.assertEqual(by_path[Y]["old_size"], 2 * len(BB))
        self.assertEqual(by_path[Y]["size"], len(BY))
        self.assertEqual(by_path[X]["title"], "X.pdf")
        self.assertEqual([i["path"] for i in ch.new], [])
        self.assertFalse(ch.empty)
        self.assertEqual(ch.bytes("updated"), len(BX) + len(BY))

    def test_unwanted_by_stays_new(self):
        selection.freeze_current(self.lib)
        ch = self.classify(self.pack2())
        self.assertEqual(ch.updated, [])
        self.assertEqual([i["path"] for i in ch.new], [X, Y])
        self.assertFalse(any("replaces" in i for i in ch.new))

    def test_other_updates_carry_no_replaces(self):
        ch = self.classify(self.pack2())
        self.assertTrue(all("replaces" in i for i in ch.updated))
        pack = self.pack2()
        self.env.do_import(self.lib, pack)
        self.assertEqual(self.classify(pack).updated, [])               # all done: nothing to list

    def test_old_edition_elsewhere_or_stale_is_not_listed(self):
        other = tree(self.env.uniq("s"), {"A/x.pdf": b"another edition", "B/y.pdf": BB, "B2/y.pdf": BB, "C/z.cat": BC})
        lib = self.env.lib()
        self.env.do_import(lib, self.build(other, 1))
        ch = self.classify(self.pack2(), lib=lib)
        by_path = dict((i["path"], i) for i in ch.updated)
        self.assertEqual(sorted(by_path), [Y])                          # A differs: X is plainly new
        self.assertEqual([i["path"] for i in ch.new], [X])
        self.assertEqual(by_path[Y]["replaces"], [B, B2])

    def test_hash_move_old_is_not_a_replacement(self):
        copy = tree(self.env.uniq("s"), {"Author/X.pdf": BX, "Author/Y.pdf": BY, "Copy/x.pdf": BA})
        ch = self.classify(self.pack2(src=copy))
        self.assertEqual([i["path"] for i in ch.moved], ["Lib/Copy/x.pdf"])
        by_path = dict((i["path"], i) for i in ch.updated)
        self.assertEqual(sorted(by_path), [Y])
        self.assertEqual([i["path"] for i in ch.new], [X])

    def test_manifest_only_pack_still_lists_the_update(self):
        ch = self.classify(self.pack2(strip=True), find_store=False)    # nothing at hand: the files still must come
        self.assertEqual(sorted(i["path"] for i in ch.updated), [X, Y])
        self.assertEqual(dict((i["path"], i["replaces"]) for i in ch.updated)[Y], [B, B2])

    def test_summary_and_counts(self):
        plan, res = self.run_import(self.pack2())
        s = res.summary
        self.assertEqual(s.replaced, [{"old": A, "new": X}, {"old": B, "new": Y}, {"old": B2, "new": Y}])
        self.assertEqual(s.counts()["replaced"], 3)
        self.assertEqual(s.retired, [])
        self.assertEqual(s.deleted, [])
        self.assertEqual(s.counts()["retired"], 0)
        self.assertEqual(res.replaced, 3)
        self.assertEqual(res.retired, 3)
        self.assertEqual([k["path"] for k in s.kept], [C])

    def test_summary_retired_keeps_other_reasons(self):
        st = state.load_state(self.lib)
        st["removed"] = [sha(BC)]                                       # C is tombstoned: retired for another reason
        state.save_state(self.lib, st)
        write(lp(self.src2, "c/C/z.cat"), BC)
        pack = self.build(self.src2, 2, supersedes=PAIRS, prev_pack=self.pack1)
        _plan, res = self.run_import(pack)
        self.assertEqual(res.summary.retired, [C])
        self.assertEqual(res.summary.counts()["replaced"], 3)
        self.assertEqual(res.retired, 4)
        self.assertEqual(res.replaced, 3)

    def test_old_also_deleted_counts_once_as_replaced(self):
        _plan, res = self.run_import(self.pack2(), delete_removed={A, C})
        s = res.summary
        self.assertEqual([r["old"] for r in s.replaced], [A, B, B2])
        self.assertEqual([d["path"] for d in s.deleted], [C])
        self.assertEqual(s.retired, [])
        self.assertEqual((res.replaced, res.retired), (3, 4))

    def test_declined_replacement_summary(self):
        plan, res = self.run_import(self.pack2(), accept_updates=set())  # X and Y were never on the drive
        self.assertEqual(plan.refused, [X, Y])
        s = res.summary
        self.assertEqual(s.replaced, [])
        self.assertEqual(s.retired, [])
        self.assertEqual(s.counts()["replaced"], 0)
        self.assertEqual(s.refused, [X, Y])                              # listed although never on the drive
        self.assertEqual((res.replaced, res.retired, res.added), (0, 0, 0))

    def test_no_supersedes_counts_zero(self):
        pack = self.build(self.src2, 2)
        _plan, res = self.run_import(pack)
        self.assertEqual(res.replaced, 0)
        self.assertEqual(res.summary.replaced, [])
        self.assertEqual(res.summary.counts()["replaced"], 0)

    def test_cli_import_line(self):
        trust = self.env.path("trust.json")
        self.env.anchors.save(trust)
        pack = self.pack2()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch("libsync.keys.time.time", return_value=NOW):     # the test keys are dated NOW
            code = cli.main(["import", "--lib", self.lib, "--pack", pack, "--trust", trust])
        self.assertEqual(code or 0, 0, err.getvalue())
        self.assertEqual(out.getvalue().splitlines()[0],
                         "Added 2, replaced 3, reorganized 0, retired 3, still missing 0, skipped (removed by you) 0")


# ---- power cut: both files or neither ---------------------------------------------------------------------------

class CrashTests(ReorgFixture, unittest.TestCase):
    """A replacement shares the journal of the commit: the retire ops run first, the places later. Whatever step is cut,
    recovery must end with the old copies in place and the new files absent (before the journal) or the old copies in
    _Removed/ and the new files in place (after it); never both gone, never both present, nothing lost on the way."""

    def setUp(self):
        super(CrashTests, self).setUp()
        self.addCleanup(faults.set_hook, None)
        self.pack = self.pack2()
        self.before = snapshot(self.lib)
        ref = self.env.clone(self.lib)
        self.labels = []
        faults.set_hook(self.labels.append)
        self.env.do_import(ref, self.pack)
        faults.set_hook(None)
        self.reference = snapshot(ref)
        self.journal_at = self.labels.index("journal-written")

    def crash_at(self, k, fn):
        n = [0]

        def hook(label):
            if n[0] == k:
                n[0] += 1
                raise Boom(label)
            n[0] += 1
        faults.set_hook(hook)
        try:
            with self.assertRaises(Boom):
                fn()
        finally:
            faults.set_hook(None)

    def hashes(self, lib):
        return set(h for h in snapshot(lib).values() if h is not None)

    def assert_both_or_neither(self, lib, state_name):
        placed = [os.path.isfile(lp(lib, r)) for r in (X, Y)]
        old_in_place = [os.path.isfile(lp(lib, r)) for r in (A, B, B2)]
        old_removed = [os.path.isfile(lp(lib, "_Removed/" + r)) for r in (A, B, B2)]
        if state_name == "old":
            self.assertEqual((placed, old_in_place, old_removed), ([False] * 2, [True] * 3, [False] * 3))
        else:
            self.assertEqual((placed, old_in_place, old_removed), ([True] * 2, [False] * 3, [True] * 3))
        self.assertTrue(os.path.isfile(lp(lib, C)))

    def test_scenario_exercises_retire_and_place(self):
        self.assertNotEqual(self.reference, self.before)
        self.assertGreater(self.labels.count("op"), 5)
        self.assertGreaterEqual(self.labels.count("stage"), 2)
        for r in (A, B, B2):
            self.assertIn("_Removed/" + r, self.reference)

    def test_crash_at_every_step_then_recover(self):
        for k in range(len(self.labels)):
            with self.subTest(step=k, label=self.labels[k]):
                lib = self.env.clone(self.lib)
                self.crash_at(k, lambda: self.env.do_import(lib, self.pack))
                if k < self.journal_at:
                    visible = dict((r, h) for r, h in snapshot(lib).items() if not r.startswith(".library/staging"))
                    self.assertEqual(visible, self.before)                 # only staging scratch exists yet
                else:
                    held = self.hashes(lib)                                # nothing is lost mid-journal
                    self.assertTrue(set(sha(b) for b in (BA, BB, BX, BY)) <= held)
                importer.recover(lib)
                self.assertEqual(snapshot(lib), self.before if k < self.journal_at else self.reference)
                self.assert_both_or_neither(lib, "old" if k < self.journal_at else "new")

    def test_crash_at_every_step_then_simply_import_again(self):
        for k in range(len(self.labels)):
            with self.subTest(step=k, label=self.labels[k]):
                lib = self.env.clone(self.lib)
                self.crash_at(k, lambda: self.env.do_import(lib, self.pack))
                self.env.do_import(lib, self.pack)                         # recovers first, then plans afresh
                self.assertEqual(snapshot(lib), self.reference)
                self.assert_both_or_neither(lib, "new")

    def test_crash_during_recovery_at_every_step(self):
        for k in range(self.journal_at, len(self.labels)):
            lib0 = self.env.clone(self.lib)
            self.crash_at(k, lambda: self.env.do_import(lib0, self.pack))
            replay = []
            lib1 = self.env.clone(lib0)
            faults.set_hook(replay.append)
            importer.recover(lib1)
            faults.set_hook(None)
            for j in range(len(replay)):
                with self.subTest(step=k, label=self.labels[k], recovery_step=j):
                    lib = self.env.clone(lib0)
                    self.crash_at(j, lambda: importer.recover(lib))
                    importer.recover(lib)
                    self.assertEqual(snapshot(lib), self.reference)
                    self.assert_both_or_neither(lib, "new")

    def test_crash_between_retire_and_place(self):
        """The window the spec worries about: every old copy already moved aside, no new file placed yet."""
        first_op = self.labels.index("op")
        retires = 3                                                        # journal order: retires, then places
        lib = self.env.clone(self.lib)
        self.crash_at(first_op + retires, lambda: self.env.do_import(lib, self.pack))   # all retired, no place yet
        self.assertEqual([os.path.isfile(lp(lib, "_Removed/" + r)) for r in (A, B, B2)], [True] * 3)
        self.assertEqual([os.path.exists(lp(lib, r)) for r in (X, Y)], [False] * 2)
        importer.recover(lib)
        self.assertEqual(snapshot(lib), self.reference)
        self.assert_both_or_neither(lib, "new")

    def test_declined_replacement_crash_leaves_old(self):
        pack = self.pack
        ref = self.env.clone(self.lib)
        labels = []
        faults.set_hook(labels.append)
        self.env.do_import(ref, pack, accept_updates=set())
        faults.set_hook(None)
        for k in range(len(labels)):
            with self.subTest(step=k):
                lib = self.env.clone(self.lib)
                try:
                    self.crash_at(k, lambda: self.env.do_import(lib, pack, accept_updates=set()))
                except AssertionError:
                    continue
                importer.recover(lib)
                for r in (A, B, B2, C):
                    self.assertTrue(os.path.isfile(lp(lib, r)), r)
                for r in (X, Y):
                    self.assertFalse(os.path.exists(lp(lib, r)), r)



# ---- the report file --------------------------------------------------------------------------------------------

SECTION = report.SECTION_MARK


class FakeSummary(object):
    def __init__(self, replaced=(), moved=(), kept=()):
        self.replaced = [{"old": o, "new": n} for o, n in replaced]
        self.moved = [{"src": s, "dst": d} for s, d in moved]
        self.kept = [{"path": p, "size": 1} for p in kept]


class ReportTests(ReorgFixture, unittest.TestCase):
    def report_path(self):
        return lp(self.lib, "_Removed/" + report.REPORT_NAME)

    def text(self):
        return read(self.report_path()).decode("utf-8")

    def test_section_en_and_es(self):
        summ = FakeSummary([("Lib/A/x.pdf", "Lib/Author/X.pdf")], [("Lib/M/a.pdf", "Lib/N/a.pdf")], ["Lib/C/z.cat"])
        man = {"notes": {"en": "English note", "es": "Nota en español"}}
        for lang, note in (("en", "English note"), ("es", "Nota en español")):
            t = report.render_section(summ, man, lang, NOW)
            for needle in ("Lib/A/x.pdf", "Lib/Author/X.pdf", "Lib/M/a.pdf", "Lib/N/a.pdf", "Lib/C/z.cat", note):
                self.assertIn(needle, t, (lang, needle))
            self.assertIn(report.TEXTS[lang]["closing"], t)
            for key in ("replaced", "moved", "kept"):
                self.assertIn(report.TEXTS[lang][key], t)
            self.assertTrue(t.endswith("\n"))
        self.assertNotEqual(report.TEXTS["en"]["closing"], report.TEXTS["es"]["closing"])
        # notes in en only: es falls back to the en text; no notes at all: no notes block
        t = report.render_section(summ, {"notes": {"en": "English note"}}, "es", NOW)
        self.assertIn("English note", t)
        self.assertIn(report.TEXTS["es"]["closing"], t)
        self.assertNotIn("English note", report.render_section(summ, {}, "en", NOW))
        # an empty group is left out
        t = report.render_section(FakeSummary(moved=[("a", "b")]), {}, "en", NOW)
        self.assertNotIn(report.TEXTS["en"]["replaced"], t)
        self.assertNotIn(report.TEXTS["en"]["kept"], t)

    def test_newest_first_and_cap(self):
        summ = FakeSummary([("Lib/A/x.pdf", "Lib/Author/X.pdf")])
        self.assertTrue(report.write_report(self.lib, summ, {}, "en", NOW))
        self.assertTrue(report.write_report(self.lib, FakeSummary(moved=[("Lib/M/a.pdf", "Lib/N/a.pdf")]), {}, "en",
                                            NOW + 86400 * 3))
        t = self.text()
        self.assertLess(t.index("Lib/N/a.pdf"), t.index("Lib/Author/X.pdf"))
        self.assertEqual(t.count(report.SECTION_MARK), 2)
        self.assertNotIn("\r", t)
        # the cap: many sections; the file stays under it, starts with the newest, and is cut on a section boundary
        big = FakeSummary(kept=["Lib/K/%05d-%s.pdf" % (i, "n" * 200) for i in range(300)])
        for i in range(8):
            report.write_report(self.lib, big, {}, "en", NOW + 86400 * (10 + i))
        size = len(read(self.report_path()))
        self.assertLessEqual(size, report.MAX_BYTES)
        t = self.text()
        self.assertTrue(t.startswith(report.SECTION_MARK))
        self.assertIn("2023-12-01", t.split("\n", 1)[0])           # NOW + 17 days is the newest
        self.assertTrue(t.count(report.SECTION_MARK) >= 2)
        self.assertNotIn("Lib/Author/X.pdf", t)                      # the oldest sections went
        self.assertFalse(os.path.exists(self.report_path() + ".tmp"))

    def test_not_written_when_nothing_changed(self):
        self.assertFalse(os.path.exists(self.report_path()))        # the first import changed nothing of the kinds
        self.assertFalse(report.write_report(self.lib, FakeSummary(), {}, "en", NOW))
        self.assertFalse(os.path.exists(self.report_path()))
        pack = self.build(self.src1, 2)                             # a new version with identical content
        self.env.do_import(self.lib, pack, lang="en")
        self.assertFalse(os.path.exists(self.report_path()))

    def test_result_says_whether_this_import_wrote_a_report(self):
        res = self.env.do_import(self.lib, self.pack2())
        self.assertTrue(res.report_written)
        res = self.env.do_import(self.lib, self.build(self.src2, 3))     # same content again: nothing to report
        self.assertFalse(res.report_written)
        self.assertTrue(os.path.isfile(self.report_path()))

    def test_write_failure_leaves_report_written_false(self):
        os.makedirs(self.report_path())
        self.assertFalse(self.env.do_import(self.lib, self.pack2()).report_written)

    def test_reserved_folder_and_check(self):
        self.env.do_import(self.lib, self.pack2())
        self.assertTrue(os.path.isfile(self.report_path()))
        self.assertEqual(os.path.dirname(self.report_path()), lp(self.lib, "_Removed"))
        rep = check.verify_library(self.lib, self.env.anchors)
        self.assertEqual(rep.extra, [])
        self.assertEqual(rep.yours, [])
        self.assertFalse(rep.damaged)
        self.assertFalse(rep.missing)

    def test_write_failure_does_not_fail_import(self):
        os.makedirs(self.report_path())                             # a folder where the file must go
        res = self.env.do_import(self.lib, self.pack2())
        self.assertEqual(res.replaced, 3)
        self.assertTrue(os.path.isdir(self.report_path()))
        self.assertEqual(read(lp(self.lib, X)), BX)
        # an unreadable-or-failing write is also swallowed at the function level
        with mock.patch.object(report.util, "atomic_write", side_effect=OSError("disk full")):
            self.assertFalse(report.write_report(self.lib, FakeSummary(moved=[("a", "b")]), {}, "en", NOW))
        self.assertFalse(report.write_report(self.lib, object(), {}, "en", NOW))     # even a broken summary

    def test_import_pack_writes_report(self):
        pack = self.build(self.src2, 2, supersedes=PAIRS, prev_pack=self.pack1, notes={"en": "Hello", "es": "Hola"})
        self.env.do_import(self.lib, pack, lang="es")
        t = self.text()
        for rel in (A, B, B2, X, Y, C):
            self.assertIn(rel, t)
        self.assertIn("Hola", t)
        self.assertNotIn("Hello", t)
        self.assertIn(report.TEXTS["es"]["closing"], t)
        self.assertIn("2023-11-14", t)                              # NOW, UTC
        self.assertEqual(t.count(report.SECTION_MARK), 1)

    def test_import_pack_default_language_is_english(self):
        self.env.do_import(self.lib, self.pack2())
        self.assertIn(report.TEXTS["en"]["closing"], self.text())


    def test_kept_file_is_not_announced_again(self):
        self.env.do_import(self.lib, self.pack2())
        first = self.text()
        self.assertEqual(first.count(SECTION), 1)
        self.assertIn(C, first)
        # the same files again in version 3: nothing is news, so no new section
        pack3 = self.build(self.src2, 3, supersedes=PAIRS, prev_pack=self.pack1)
        self.env.do_import(self.lib, pack3)
        self.assertEqual(self.text(), first)


# ---- the pairs helper (spec 7.2) -----------------------------------------------------------------------------------

def pairs_spec(version):
    return {"version": version, "collections": {"c": {"title": {"en": "C"}, "type": "books", "lang": "en",
                                                      "dest": "Lib", "atomic": False, "version": 1}}}


OLD_RISE, NEW_RISE = "Lib/A/The Rise of Rome - Jane Doe.pdf", "Lib/Author/Jane Doe - The Rise of Rome.pdf"
OLD_ATLAS, OLD_ATLAS2, NEW_ATLAS = "Lib/B/Atlas.bin", "Lib/B2/Atlas.bin", "Lib/Author/Atlas.bin"
OLD_NOTES, NEW_OTHER = "Lib/C/Old Notes.txt", "Lib/Author/Something Else.pdf"
OLD_MOVED, NEW_MOVED = "Lib/D/Moved.pdf", "Lib/E/Moved.pdf"


class PairsTests(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        src1 = tree(self.env.uniq("s"), {"A/The Rise of Rome - Jane Doe.pdf": b"rise one", "B/Atlas.bin": b"atlas",
                                         "B2/Atlas.bin": b"atlas", "C/Old Notes.txt": b"notes",
                                         "D/Moved.pdf": b"moved", "K/keep.txt": b"keep"})
        src2 = tree(self.env.uniq("s"), {"Author/Jane Doe - The Rise of Rome.pdf": b"rise two!!",
                                         "Author/Atlas.bin": b"atlas v2", "Author/Something Else.pdf": b"other",
                                         "E/Moved.pdf": b"moved", "K/keep.txt": b"keep"})
        self.prev = self.pack(src1, 1)
        self.next = self.pack(src2, 2)
        self.dir = self.env.uniq("pairsout")
        os.makedirs(self.dir)
        self.csv = os.path.join(self.dir, "pairs.csv")

    def pack(self, src, version):
        out = self.env.uniq("pack")
        build.build_pack(pairs_spec(version), src, self.env.key["signing"], self.env.deleg, out, store=False)
        return out

    def suggest(self, moves=None):
        return pairs.suggest(supersedes.read_prev_manifest(self.prev), supersedes.read_prev_manifest(self.next), moves)

    @staticmethod
    def by_old(rows):
        return dict((r["old"], r) for r in rows)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_normalise_stem(self):
        self.assertEqual(pairs.normalise_stem(OLD_RISE), pairs.normalise_stem(NEW_RISE))
        self.assertEqual(pairs.normalise_stem("Lib/B/Atlas.bin"), "atlas")

    def test_rename_and_change_proposed(self):
        rows, _uo, _un = self.suggest()
        row = self.by_old(rows)[OLD_RISE]
        self.assertEqual(row["new"], NEW_RISE)
        self.assertIn("name matches", row["reason"])
        self.assertGreaterEqual(row["confidence"], 0.85)

    def test_duplicates_share_by(self):
        rows, _uo, _un = self.suggest()
        by = self.by_old(rows)
        self.assertEqual(by[OLD_ATLAS]["new"], NEW_ATLAS)
        self.assertEqual(by[OLD_ATLAS2]["new"], NEW_ATLAS)
        self.assertIn(OLD_ATLAS, by[OLD_ATLAS2]["reason"])

    def test_unmatched_listed(self):
        rows, uo, un = self.suggest()
        self.assertEqual(uo, [OLD_NOTES])
        self.assertEqual(un, [NEW_OTHER])
        pairs.write_outputs(rows, uo, un, self.csv)
        text = read(os.path.join(self.dir, "pairs-unmatched.txt")).decode("utf-8")
        old_part, _sep, new_part = text.partition("NEW FILES")
        self.assertIn(OLD_NOTES, old_part)
        self.assertIn(NEW_OTHER, new_part)
        self.assertNotIn(NEW_OTHER, old_part)

    def test_exact_hash_moves_skipped(self):
        rows, uo, un = self.suggest()
        self.assertNotIn(OLD_MOVED, self.by_old(rows))
        self.assertNotIn(OLD_MOVED, uo)
        self.assertNotIn(NEW_MOVED, un)
        self.assertNotIn(NEW_MOVED, [r["new"] for r in rows])

    def test_moves_file_wins(self):
        rows, _uo, un = self.suggest([(OLD_RISE, NEW_OTHER)])
        row = self.by_old(rows)[OLD_RISE]
        self.assertEqual(row["new"], NEW_OTHER)
        self.assertIn("moves file", row["reason"])
        self.assertIn(NEW_RISE, un)                  # the name guess did not take it
        self.assertNotIn(NEW_RISE, [r["new"] for r in rows])

    def test_bad_moves_row_names_the_path(self):
        with self.assertRaises(InvalidSpec) as cm:
            self.suggest([(OLD_NOTES, "Lib/Nowhere/Missing.txt")])
        self.assertIn("Lib/Nowhere/Missing.txt", str(cm.exception))
        with self.assertRaises(InvalidSpec) as cm:
            self.suggest([("Lib/Nowhere/Old.txt", NEW_OTHER)])
        self.assertIn("Lib/Nowhere/Old.txt", str(cm.exception))

    def test_output_feeds_supersedes(self):
        rows, uo, un = self.suggest()
        pairs.write_outputs(rows, uo, un, self.csv)
        self.assertEqual(read(self.csv).decode("utf-8").splitlines()[0], "old,new,confidence,reason")
        self.assertEqual(sorted(supersedes.read_pairs(self.csv)), sorted((r["old"], r["new"]) for r in rows))

    def test_cli_pairs(self):
        moves = os.path.join(self.dir, "moves.csv")
        write(moves, "old,new\n%s,%s\n" % (OLD_RISE, NEW_OTHER))
        code, _o, err = self.run_cli("pairs", "--prev-pack", self.prev, "--next-pack", self.next,
                                     "--moves", moves, "--out", self.csv)
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.isfile(self.csv))
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "pairs-unmatched.txt")))
        self.assertIn("%s,%s," % (OLD_RISE, NEW_OTHER), read(self.csv).decode("utf-8"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            cli.main(["pairs", "--help"])
        self.assertEqual(cm.exception.code, 0)
        self.assertIn("--moves", out.getvalue())
        top = io.StringIO()
        with contextlib.redirect_stdout(top), self.assertRaises(SystemExit):
            cli.main(["--help"])
        self.assertIn("pairs", top.getvalue())


if __name__ == "__main__":
    unittest.main()
