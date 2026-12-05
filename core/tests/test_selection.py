import os
import shutil
import unittest

from tests.helpers import (Env, HIST, HIST_ES, ATLAS, AUDIO, VIDEO, ROME, GREECE, WW2, ROMA, ATLAS1, ATLAS2, TALK, INTRO,
                           LESSON, ALL_PATHS, NOW, content_files, read, write)
from libsync import adopt, importer, library, plan as planmod, selection, state
from libsync.selection import Selection

ANCIENT = "Books/History/ancient/"


def p(lib, rel):
    return os.path.join(lib, *rel.split("/"))


def meta_only(pack, dst):
    os.makedirs(dst)
    for n in ("manifest.json", "manifest.json.sig", "delegation.json", "delegation.json.sig"):
        shutil.copyfile(os.path.join(pack, n), os.path.join(dst, n))
    return dst


class Base(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src = self.env.source()
        self.pack = self.env.build(source=self.src)
        self.man = self.env.manifest(self.pack)

    def on_disk(self, lib):
        return sorted(k for k in content_files(lib) if not k.endswith("/"))


class WantedFiles(Base):
    def test_no_selection_wants_everything(self):
        self.assertEqual(selection.wanted_files(self.man, None), set(ALL_PATHS))
        self.assertEqual(selection.new_collections(self.man, None), [])

    def test_collection_folder_and_file_entries(self):
        w = selection.wanted_files(self.man, Selection([AUDIO, ANCIENT, WW2], []))
        self.assertEqual(w, set([TALK, ROME, GREECE, WW2]))

    def test_sidecar_follows_its_main_file_but_not_the_other_way(self):
        self.env.rewrite_manifest(self.pack, lambda m: [e.update({"with": ROME}) for e in m["files"]
                                                        if e["path"] == GREECE])
        man = self.env.manifest(self.pack)
        from libsync import manifest
        man = manifest.parse_manifest(read(os.path.join(self.pack, "manifest.json")))
        self.assertEqual(selection.wanted_files(man, Selection([ROME], [])), set([ROME, GREECE]))
        self.assertEqual(selection.wanted_files(man, Selection([GREECE], [])), set([GREECE]))
        self.assertEqual(selection.wanted_files(man, Selection([], [])), set())

    def test_atomic_collection_is_all_or_nothing(self):
        self.assertEqual(selection.wanted_files(self.man, Selection([ATLAS1], [])), set([ATLAS1, ATLAS2]))

    def test_junk_entries_are_ignored(self):
        self.assertEqual(Selection(["", 5, None, "a", "a"], [3]).wanted, ["a"])
        self.assertEqual(selection.from_state({"wanted": "x"}), None)
        self.assertEqual(selection.from_state({"wanted": ["a"], "wanted_known": 7}), Selection(["a"], []))

    def test_default_selection_follows_the_publishers_flag(self):
        self.env.rewrite_manifest(self.pack, lambda m: m["collections"][AUDIO].update({"default": True}))
        from libsync import manifest
        man = manifest.parse_manifest(read(os.path.join(self.pack, "manifest.json")))
        sel = selection.default_selection(man)
        self.assertEqual(sel.wanted, [AUDIO])
        self.assertEqual(sel.known, sorted(man["collections"]))


class Planning(Base):
    def test_fresh_drive_with_one_collection_plans_only_it(self):
        lib = self.env.lib()
        sel = Selection([AUDIO], [])
        meta = meta_only(self.pack, self.env.uniq("meta"))
        pp = importer.plan_pack(lib, meta, self.env.anchors, now=NOW, selection=sel)
        self.assertEqual(pp.missing_bytes, os.path.getsize(os.path.join(self.src, AUDIO, "talk.mp3")))
        self.assertEqual(len(pp.missing), 1)
        pv = importer.preview_pack(lib, meta, self.env.anchors, now=NOW, selection=sel)
        self.assertEqual(pv.missing_bytes, pp.missing_bytes)
        res = self.env.do_import(lib, self.pack, selection=sel)
        self.assertEqual((res.added, res.missing, res.skipped_removed), (1, [], 0))
        self.assertEqual(self.on_disk(lib), [TALK])
        self.assertEqual(state.load_state(lib)["removed"], [])           # absent, not tombstoned
        self.assertEqual(selection.load_selection(lib), sel)

    def test_sidecar_comes_with_its_main_file(self):
        self.env.rewrite_manifest(self.pack, lambda m: [e.update({"with": ROME}) for e in m["files"]
                                                        if e["path"] == GREECE])
        lib = self.env.lib()
        self.env.do_import(lib, self.pack, selection=Selection([ROME], []))
        self.assertEqual(self.on_disk(lib), sorted([ROME, GREECE]))

    def test_unticking_a_collection_never_touches_files_on_the_drive(self):
        lib, pack = self.env.installed(source=self.src)
        before = content_files(lib)
        sel = Selection([AUDIO], [])
        selection.save_selection(lib, sel)
        res = self.env.do_import(lib, pack)
        self.assertEqual((res.added, res.moved, res.retired), (0, 0, 0))
        self.assertEqual(content_files(lib), before)
        self.assertEqual(len(state.load_state(lib)["have"]), len(ALL_PATHS))
        # and a new edition of an unticked file does not replace the old one
        write(os.path.join(self.src, HIST, "ancient", "rome.txt"), "rome, second edition")
        write(os.path.join(self.src, HIST, "modern", "coldwar.txt"), "cold war")
        res = self.env.do_import(lib, self.env.build(source=self.src, version=2))
        self.assertEqual((res.added, res.retired, res.missing), (0, 0, []))
        self.assertEqual(content_files(lib), before)
        self.assertEqual(res.version, 2)

    def test_old_drive_without_a_selection_behaves_as_before(self):
        lib, pack = self.env.installed(source=self.src)
        self.assertIsNone(selection.load_selection(lib))
        write(os.path.join(self.src, HIST, "modern", "coldwar.txt"), "cold war")
        res = self.env.do_import(lib, self.env.build(source=self.src, version=2))
        self.assertEqual(res.added, 1)
        self.assertTrue(os.path.exists(p(lib, "Books/History/modern/coldwar.txt")))
        self.assertIsNone(selection.load_selection(lib))

    def test_freeze_current_keeps_an_old_drive_from_growing(self):
        lib, pack = self.env.installed(source=self.src)
        sel = selection.freeze_current(lib)
        self.assertEqual(sel.wanted, sorted(ALL_PATHS))
        self.assertEqual(selection.new_collections(self.man, sel), [])
        write(os.path.join(self.src, HIST, "modern", "coldwar.txt"), "cold war")
        res = self.env.do_import(lib, self.env.build(source=self.src, version=2))
        self.assertEqual(res.added, 0)
        self.assertFalse(os.path.exists(p(lib, "Books/History/modern/coldwar.txt")))
        self.assertEqual(selection.freeze_current(lib), sel)               # a second call changes nothing

    def test_collection_added_later_is_new_and_does_not_download(self):
        lib = self.env.lib()
        sel = Selection([HIST], sorted(self.man["collections"]))
        self.env.do_import(lib, self.pack, selection=sel)
        spec = self.env.spec(2)
        spec["collections"]["placeholder-extra"] = {"title": {"en": "Extra"}, "type": "books", "lang": "en",
                                                   "dest": "Extra", "atomic": False, "version": 1}
        write(os.path.join(self.src, "placeholder-extra", "x.txt"), "extra book")
        pack2 = self.env.build(source=self.src, spec=spec, version=2)
        man2 = self.env.manifest(pack2)
        self.assertEqual(selection.new_collections(man2, sel), ["placeholder-extra"])
        meta = meta_only(pack2, self.env.uniq("meta"))
        self.assertEqual(importer.plan_pack(lib, meta, self.env.anchors, now=NOW).missing, [])
        self.env.do_import(lib, pack2)
        self.assertFalse(os.path.exists(p(lib, "Extra/x.txt")))
        got = selection.load_selection(lib)
        self.assertEqual(selection.new_collections(man2, got), ["placeholder-extra"])    # still New
        self.assertEqual(selection.new_collections(man2, got.with_known(man2)), [])
        # ticking it is what brings it
        self.env.do_import(lib, pack2, selection=got.with_known(man2).with_entry("placeholder-extra"))
        self.assertTrue(os.path.exists(p(lib, "Extra/x.txt")))

    def test_atomic_collection_installs_whole_or_not_at_all(self):
        lib = self.env.lib()
        self.env.do_import(lib, self.pack, selection=Selection([ATLAS2], []))
        self.assertEqual(self.on_disk(lib), sorted([ATLAS1, ATLAS2]))
        meta = meta_only(self.pack, self.env.uniq("meta"))
        pp = importer.plan_pack(self.env.lib(), meta, self.env.anchors, now=NOW, selection=Selection([ATLAS1], []))
        self.assertEqual(len(pp.missing), 2)
        pp = importer.plan_pack(self.env.lib(), meta, self.env.anchors, now=NOW, selection=Selection([AUDIO], []))
        self.assertEqual((len(pp.missing), pp.deferred), (1, []))

    def test_folder_inside_a_partly_selected_collection_with_a_tombstoned_file(self):
        lib = self.env.lib()
        st = state.load_state(lib)
        st["removed"] = [e["h"] for e in self.man["files"] if e["path"] == GREECE]
        state.save_state(lib, st)
        sel = Selection([ANCIENT, AUDIO, "Video/480p/lesson.mp4"], [])
        res = self.env.do_import(lib, self.pack, selection=sel)
        self.assertEqual(self.on_disk(lib), sorted([ROME, TALK, LESSON]))
        self.assertEqual((res.skipped_removed, res.missing), (1, []))
        self.assertNotIn(WW2, state.load_state(lib)["have"])
        self.assertEqual(state.load_state(lib)["removed"], st["removed"])

    def test_a_moved_file_still_moves_when_its_new_path_is_not_ticked(self):
        lib, pack = self.env.installed(source=self.src)
        selection.save_selection(lib, Selection([ROME, GREECE, WW2], []))
        os.rename(os.path.join(self.src, HIST, "modern", "ww2.txt"), os.path.join(self.src, HIST, "ww2.txt"))
        res = self.env.do_import(lib, self.env.build(source=self.src, version=2))
        self.assertEqual((res.moved, res.added, res.retired), (1, 0, 0))
        self.assertTrue(os.path.exists(p(lib, "Books/History/ww2.txt")))


class Records(Base):
    def test_selection_survives_import_remove_restore_and_adopt(self):
        sel = Selection([AUDIO, ANCIENT], sorted(self.man["collections"]))
        lib = self.env.lib()
        self.env.do_import(lib, self.pack, selection=sel)
        self.env.do_import(lib, self.pack)                                      # a repeat import (repair)
        self.assertEqual(selection.load_selection(lib), sel)
        library.remove_files(lib, [TALK])
        self.assertEqual(selection.load_selection(lib), sel)
        library.restore_files(lib, [TALK])
        self.assertEqual(selection.load_selection(lib), sel)
        library.remove_collection(lib, AUDIO)
        library.restore_collection(lib, AUDIO)
        self.assertEqual(selection.load_selection(lib), sel)
        raw = read(p(lib, ".library/state.json")).decode()
        self.assertIn('"wanted":', raw)
        self.assertIn('"wanted_known":', raw)

    def test_selection_survives_adopt_refresh(self):
        src = self.src
        lib, pack = self.env.installed(source=src)
        selection.save_selection(lib, Selection([AUDIO], ["x"]))
        pack2 = self.env.build(source=src, version=2)
        # adopt --refresh over a drive whose files already match
        adopt.adopt_library(lib, pack2, self.env.anchors, now=NOW, refresh=True)
        self.assertEqual(selection.load_selection(lib), Selection([AUDIO], ["x"]))

    def test_state_without_the_fields_stays_without_them(self):
        lib, pack = self.env.installed(source=self.src)
        self.assertNotIn(b"wanted", read(p(lib, ".library/state.json")))
        selection.save_selection(lib, Selection([AUDIO], []))
        selection.save_selection(lib, None)
        self.assertNotIn(b"wanted", read(p(lib, ".library/state.json")))


class Statuses(Base):
    def test_counts_per_collection_and_folder(self):
        lib = self.env.lib()
        sel = Selection([ANCIENT, AUDIO], [c for c in self.man["collections"] if c != ATLAS])
        self.env.do_import(lib, self.pack, selection=sel)
        st = state.load_state(lib)
        out = selection.statuses(self.man, Selection([ANCIENT, AUDIO, "Books/History/modern/"], sel.known), st["have"])
        h = out[HIST]
        self.assertEqual(h["counts"]["have"][0], 2)
        self.assertEqual(h["counts"]["queued"][0], 1)                           # ww2 ticked, not yet here
        self.assertEqual(h["counts"]["total"][0], 3)
        self.assertEqual(h["folders"][ANCIENT]["have"][0], 2)
        self.assertEqual(h["folders"]["Books/History/modern/"]["queued"][0], 1)
        self.assertEqual(h["folders"]["Books/"]["total"][0], 3)
        self.assertEqual(out[VIDEO]["counts"]["not_wanted"][0], 2)
        self.assertEqual(out[VIDEO]["counts"]["have"], (0, 0))
        self.assertTrue(out[ATLAS]["new"])
        self.assertFalse(out[AUDIO]["new"])
        self.assertTrue(out[ATLAS]["atomic"])
        self.assertEqual(out[AUDIO]["counts"]["have"][1], os.path.getsize(p(lib, TALK)))

    def test_removed_content_is_counted_apart(self):
        h = [e["h"] for e in self.man["files"] if e["path"] == TALK]
        out = selection.statuses(self.man, Selection([AUDIO], []), {}, removed=h)
        self.assertEqual((out[AUDIO]["counts"]["removed"][0], out[AUDIO]["counts"]["queued"][0]), (1, 0))

    def test_no_selection_everything_missing_is_queued(self):
        out = selection.statuses(self.man, None, {})
        self.assertTrue(all(not c["new"] and c["counts"]["not_wanted"][0] == 0 for c in out.values()))
        self.assertEqual(sum(c["counts"]["queued"][0] for c in out.values()), len(ALL_PATHS))


if __name__ == "__main__":
    unittest.main()
