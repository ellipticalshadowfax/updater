"""Change handling: updated, moved and server-removed files, and the choices an apply takes."""
import os
import shutil
import unittest

from tests.helpers import Env, HIST, ATLAS, ROME, GREECE, WW2, ATLAS1, ATLAS2, content_files, read, snapshot, write
from libsync import changes as changesmod, faults, importer, library, selection, state

COLDWAR = "Books/History/modern/coldwar.txt"
ROME2 = "Books/History/rome/rome.txt"


def p(lib, rel):
    return os.path.join(lib, *rel.split("/"))


class Boom(Exception):
    pass


class Base(unittest.TestCase):
    def setUp(self):
        self.addCleanup(faults.set_hook, None)
        self.env = Env(self)
        self.src = self.env.source()
        self.v1 = self.env.build(source=self.src)
        self.lib = self.env.lib()
        self.env.do_import(self.lib, self.v1)
        self.hist = os.path.join(self.src, HIST)

    def v(self, n, strip=False):
        pack = self.env.build(source=self.src, version=n)
        if strip:
            shutil.rmtree(os.path.join(pack, "store"))
        return pack

    def edit_ww2(self, text="a corrected edition of ww2"):
        write(os.path.join(self.hist, "modern", "ww2.txt"), text)

    def drop_greece(self):
        os.remove(os.path.join(self.hist, "ancient", "greece.txt"))

    def move_rome(self):
        os.makedirs(os.path.join(self.hist, "rome"))
        os.rename(os.path.join(self.hist, "ancient", "rome.txt"), os.path.join(self.hist, "rome", "rome.txt"))

    def have(self, lib=None):
        return state.load_state(lib or self.lib)["have"]


class Classify(Base):
    def test_four_groups_with_search_fields(self):
        self.edit_ww2()
        self.drop_greece()
        self.move_rome()
        write(os.path.join(self.hist, "modern", "coldwar.txt"), "cold war")
        ch = importer.changes(self.lib, self.v(2), self.env.anchors, now=1700000000)
        self.assertEqual([u["path"] for u in ch.updated], [WW2])
        u = ch.updated[0]
        self.assertEqual((u["title"], u["type"], u["size"], u["old_size"]), ("ww2.txt", "txt", 26, len(read(p(self.lib, WW2)))))
        self.assertEqual([(m["src"], m["dst"]) for m in ch.moved], [(ROME, ROME2)])
        self.assertEqual([r["path"] for r in ch.removed], [GREECE])
        self.assertEqual([n["path"] for n in ch.new], [COLDWAR])
        self.assertTrue(ch.new[0]["wanted"])
        self.assertEqual(ch.removed[0]["col"], self.have()[GREECE][2])
        self.assertTrue(ch.removed[0]["col_title"])
        self.assertFalse(ch.empty)
        self.assertEqual(ch.bytes("updated"), 26)

    def test_nothing_changed_is_empty(self):
        ch = importer.changes(self.lib, self.v(2), self.env.anchors, now=1700000000)
        self.assertTrue(ch.empty)
        self.assertEqual(ch.new, [])

    def test_new_file_is_flagged_not_wanted_when_unticked(self):
        write(os.path.join(self.hist, "modern", "coldwar.txt"), "cold war")
        sel = selection.freeze_current(self.lib)
        ch = importer.changes(self.lib, self.v(2), self.env.anchors, now=1700000000)
        self.assertEqual([(n["path"], n["wanted"]) for n in ch.new], [(COLDWAR, False)])
        self.assertEqual(sel, selection.load_selection(self.lib))

    def test_update_of_an_unticked_file_is_listed(self):
        self.edit_ww2()
        selection.freeze_current(self.lib)
        selection.save_selection(self.lib, selection.load_selection(self.lib).with_entry(WW2, False))
        pack = self.v(2)
        ch = importer.changes(self.lib, pack, self.env.anchors, now=1700000000)
        self.assertEqual([u["path"] for u in ch.updated], [WW2])
        old = read(p(self.lib, WW2))
        self.env.do_import(self.lib, pack)                       # no choice given: unticked files stay as they are
        self.assertEqual(read(p(self.lib, WW2)), old)
        self.env.do_import(self.lib, pack, accept_updates={WW2})  # the Updates list ticks it: it comes
        self.assertEqual(read(p(self.lib, WW2)), b"a corrected edition of ww2")

    def test_older_pack_lists_no_removals_and_never_rolls_back(self):
        self.drop_greece()
        v2 = self.v(2)
        self.env.do_import(self.lib, v2)
        self.assertEqual(state.load_state(self.lib)["version"], 2)
        ch = importer.changes(self.lib, self.v1, self.env.anchors, now=1700000000)
        self.assertEqual(ch.removed, [])
        before = snapshot(self.lib)
        res = self.env.do_import(self.lib, self.v1, accept_updates=set())
        self.assertFalse(res.adopted_manifest)
        self.assertEqual(state.load_state(self.lib)["version"], 2)
        self.assertEqual(snapshot(self.lib), before)


class Updates(Base):
    def test_accepted_by_default_and_by_name(self):
        self.edit_ww2()
        res = self.env.do_import(self.lib, self.v(2))
        self.assertEqual(read(p(self.lib, WW2)), b"a corrected edition of ww2")
        self.assertEqual([u["path"] for u in res.summary.updated], [WW2])
        self.assertEqual(res.summary.refused, [])

    def test_refused_keeps_the_old_edition_managed(self):
        old = read(p(self.lib, WW2))
        self.edit_ww2()
        res = self.env.do_import(self.lib, self.v(2), accept_updates=set())
        self.assertEqual(read(p(self.lib, WW2)), old)
        self.assertEqual(res.summary.refused, [WW2])
        self.assertEqual(res.summary.updated, [])
        self.assertIn(WW2, self.have())
        self.assertEqual(state.load_state(self.lib)["version"], 2)
        self.assertEqual(res.added, 0)
        # still an update next time, and accepting it then works
        ch = importer.changes(self.lib, self.v(2), self.env.anchors, now=1700000000)
        self.assertEqual([u["path"] for u in ch.updated], [WW2])
        res = self.env.do_import(self.lib, self.v(2), accept_updates={WW2})
        self.assertEqual(read(p(self.lib, WW2)), b"a corrected edition of ww2")

    def test_refused_needs_no_download(self):
        self.edit_ww2()
        pack = self.v(2, strip=True)
        pp = importer.plan_pack(self.lib, pack, self.env.anchors, now=1700000000, accept_updates=set())
        self.assertEqual(pp.missing, [])
        pp = importer.plan_pack(self.lib, pack, self.env.anchors, now=1700000000)
        self.assertEqual(len(pp.missing), 1)
        pp = importer.plan_pack(self.lib, pack, self.env.anchors, now=1700000000, accept_updates={WW2})
        self.assertEqual(len(pp.missing), 1)

    def test_atomic_collection_refusal_is_all_or_nothing(self):
        old = (read(p(self.lib, ATLAS1)), read(p(self.lib, ATLAS2)))
        write(os.path.join(self.src, ATLAS, "atlas-part1.bin"), "atlas one v2")
        write(os.path.join(self.src, ATLAS, "atlas-part2.bin"), "atlas two v2")
        pack = self.v(2)
        ch = importer.changes(self.lib, pack, self.env.anchors, now=1700000000)
        self.assertTrue(all(u["atomic"] for u in ch.updated))
        res = self.env.do_import(self.lib, pack, accept_updates={ATLAS1})        # one of the two: refused whole
        self.assertEqual((read(p(self.lib, ATLAS1)), read(p(self.lib, ATLAS2))), old)
        self.assertEqual(sorted(res.summary.refused), [ATLAS1, ATLAS2])
        self.env.do_import(self.lib, pack, accept_updates={ATLAS1, ATLAS2})
        self.assertEqual(read(p(self.lib, ATLAS1)), b"atlas one v2")
        self.assertEqual(read(p(self.lib, ATLAS2)), b"atlas two v2")


class Moves(Base):
    def test_moves_apply_without_asking_and_cost_no_bytes(self):
        self.move_rome()
        pack = self.v(2, strip=True)
        pv = importer.preview_pack(self.lib, pack, self.env.anchors, now=1700000000, free_bytes=10 ** 9, reserve=0,
                                   accept_updates=set(), delete_removed=())
        self.assertEqual((pv.need_bytes, pv.missing_bytes, pv.moved), (0, 0, 1))
        res = self.env.do_import(self.lib, pack, accept_updates=set())            # moves ignore the update choice
        self.assertEqual(res.summary.moved, [{"src": ROME, "dst": ROME2}])
        self.assertEqual(res.summary.counts()["moved"], 1)
        self.assertTrue(os.path.isfile(p(self.lib, ROME2)))
        self.assertFalse(os.path.exists(p(self.lib, ROME)))
        self.assertFalse(os.path.exists(p(self.lib, "_Removed")))
        self.assertEqual(res.summary.kept, [])

    def test_updated_file_and_renamed_folder_in_one_release(self):
        old_ww2 = read(p(self.lib, WW2))
        self.move_rome()
        self.edit_ww2()
        write(os.path.join(self.hist, "rome", "extra.txt"), "x" * 30)
        pack = self.v(2)
        res = self.env.do_import(self.lib, pack, accept_updates=set())
        self.assertEqual(read(p(self.lib, WW2)), old_ww2)                           # update refused
        self.assertTrue(os.path.isfile(p(self.lib, ROME2)))                         # move applied
        self.assertTrue(os.path.isfile(p(self.lib, "Books/History/rome/extra.txt")))  # new file arrived
        self.assertEqual((res.summary.refused, len(res.summary.moved)), ([WW2], 1))
        self.assertTrue(importer.changes(self.lib, pack, self.env.anchors, now=1700000000).updated)
        res = self.env.do_import(self.lib, pack, accept_updates={WW2})
        self.assertEqual(read(p(self.lib, WW2)), b"a corrected edition of ww2")
        self.assertEqual(res.summary.moved, [])

    def test_move_onto_a_refused_update_path_does_not_replace_it(self):
        # ww2's path now carries the content of rome (the same bytes already on the drive): refusing keeps ww2
        old_ww2 = read(p(self.lib, WW2))
        os.remove(os.path.join(self.hist, "ancient", "rome.txt"))
        write(os.path.join(self.hist, "modern", "ww2.txt"), read(p(self.lib, ROME)))
        pack = self.v(2, strip=True)
        res = self.env.do_import(self.lib, pack, accept_updates=set())
        self.assertEqual(read(p(self.lib, WW2)), old_ww2)
        self.assertTrue(os.path.isfile(p(self.lib, ROME)))                          # nothing taken from its source
        self.assertEqual((res.summary.refused, res.summary.moved), ([WW2], []))


class ServerRemoved(Base):
    def test_kept_by_default_never_refetched_never_listed_again(self):
        data = read(p(self.lib, GREECE))
        self.drop_greece()
        v2 = self.v(2)
        ch = importer.changes(self.lib, v2, self.env.anchors, now=1700000000)
        self.assertEqual([r["path"] for r in ch.removed], [GREECE])
        res = self.env.do_import(self.lib, v2)
        self.assertEqual(read(p(self.lib, GREECE)), data)
        self.assertIn(GREECE, self.have())                                           # recorded, managed
        self.assertEqual((res.retired, [k["path"] for k in res.summary.kept]), (0, [GREECE]))
        self.assertFalse(os.path.exists(p(self.lib, "_Removed")))
        self.assertEqual([k["path"] for k in changesmod.kept_files(self.lib)], [GREECE])
        # next release: not listed again as removed, not new, nothing fetched
        write(os.path.join(self.hist, "modern", "coldwar.txt"), "cold war")
        v3 = self.v(3)
        ch = importer.changes(self.lib, v3, self.env.anchors, now=1700000000)
        self.assertEqual(ch.removed, [])
        self.assertEqual([n["path"] for n in ch.new], [COLDWAR])
        res = self.env.do_import(self.lib, v3)
        self.assertEqual(read(p(self.lib, GREECE)), data)
        self.assertEqual([k["path"] for k in res.summary.kept], [GREECE])
        self.assertEqual(library.library_status(self.lib) and sorted(
            f["path"] for c in library.library_status(self.lib).values() for f in c["files"]).count(GREECE), 0)

    def test_deleted_goes_to_removed_folder_and_can_be_restored_by_hand(self):
        data = read(p(self.lib, GREECE))
        self.drop_greece()
        res = self.env.do_import(self.lib, self.v(2), delete_removed={GREECE})
        self.assertFalse(os.path.exists(p(self.lib, GREECE)))
        self.assertEqual(read(p(self.lib, "_Removed/" + GREECE)), data)
        self.assertNotIn(GREECE, self.have())
        self.assertEqual([d["path"] for d in res.summary.deleted], [GREECE])
        self.assertEqual(res.summary.kept, [])
        self.assertEqual(changesmod.kept_files(self.lib), [])
        os.replace(p(self.lib, "_Removed/" + GREECE), p(self.lib, GREECE))          # the user puts it back
        self.assertEqual(read(p(self.lib, GREECE)), data)

    def test_only_ticked_paths_are_deleted(self):
        self.drop_greece()
        os.remove(os.path.join(self.hist, "ancient", "rome.txt"))
        res = self.env.do_import(self.lib, self.v(2), delete_removed={GREECE, "Books/nothing.txt"})
        self.assertFalse(os.path.exists(p(self.lib, GREECE)))
        self.assertTrue(os.path.isfile(p(self.lib, ROME)))
        self.assertEqual([k["path"] for k in res.summary.kept], [ROME])

    def test_kept_file_in_the_way_of_a_new_folder_goes_to_removed(self):
        os.remove(os.path.join(self.hist, "ancient", "rome.txt"))
        write(os.path.join(self.hist, "ancient", "rome.txt", "part1.txt"), "now a folder")
        res = self.env.do_import(self.lib, self.v(2))
        self.assertTrue(os.path.isfile(p(self.lib, "Books/History/ancient/rome.txt/part1.txt")))
        self.assertTrue(os.path.isfile(p(self.lib, "_Removed/" + ROME)))
        self.assertEqual((res.summary.retired, res.summary.deleted), ([ROME], []))

    def test_tombstone_of_a_kept_file_still_works(self):
        self.drop_greece()
        self.env.do_import(self.lib, self.v(2))
        library.remove_files(self.lib, [GREECE])
        self.assertFalse(os.path.exists(p(self.lib, GREECE)))
        self.assertNotIn(GREECE, self.have())


class Interrupted(Base):
    def setUp(self):
        Base.setUp(self)
        self.drop_greece()
        self.edit_ww2()
        self.move_rome()
        write(os.path.join(self.hist, "modern", "coldwar.txt"), "cold war")
        self.v2 = self.v(2)
        self.kw = dict(accept_updates=set(), delete_removed=set())           # refuse ww2, keep greece, move rome
        self.before = snapshot(self.lib)
        ref = self.env.clone(self.lib)
        labels = []
        faults.set_hook(labels.append)
        self.env.do_import(ref, self.v2, **self.kw)
        faults.set_hook(None)
        self.labels, self.reference, self.journal_at = labels, snapshot(ref), labels.index("journal-written")

    def crash(self, lib, k):
        n = [0]

        def hook(label):
            n[0] += 1
            if n[0] - 1 == k:
                raise Boom(label)
        faults.set_hook(hook)
        try:
            with self.assertRaises(Boom):
                self.env.do_import(lib, self.v2, **self.kw)
        finally:
            faults.set_hook(None)

    def test_reference_did_what_was_chosen(self):
        self.assertNotEqual(self.reference, self.before)
        self.assertTrue(os.path.isfile(p(self.lib, WW2)))

    def test_crash_at_every_step_recovers_or_repeats(self):
        for k in range(len(self.labels)):
            with self.subTest(step=k, label=self.labels[k]):
                lib = self.env.clone(self.lib)
                self.crash(lib, k)
                importer.recover(lib)
                self.assertEqual(snapshot(lib), self.before if k < self.journal_at else self.reference)
                lib = self.env.clone(self.lib)
                self.crash(lib, k)
                self.env.do_import(lib, self.v2, **self.kw)
                self.assertEqual(snapshot(lib), self.reference)


class Defaults(Base):
    def test_default_apply_keeps_what_the_server_dropped(self):
        """The change from the old automatic retire: with no choices, nothing is taken off the drive."""
        self.drop_greece()
        res = self.env.do_import(self.lib, self.v(2))
        self.assertTrue(os.path.isfile(p(self.lib, GREECE)))
        self.assertEqual(res.retired, 0)

    def test_selection_and_choices_combine(self):
        self.edit_ww2()
        self.drop_greece()
        res = self.env.do_import(self.lib, self.v(2), selection=selection.freeze_current(self.lib),
                                 accept_updates={WW2}, delete_removed={GREECE})
        self.assertEqual(read(p(self.lib, WW2)), b"a corrected edition of ww2")
        self.assertFalse(os.path.exists(p(self.lib, GREECE)))
        self.assertIsNotNone(selection.load_selection(self.lib))


if __name__ == "__main__":
    unittest.main()
