"""FreeUpTree (the Free up space window's model) and the model calls behind it. Tk-free."""
import os
import time
import unittest

from launcher import tree as T
from launcher.tests.test_scale import make


def col(title, ctype, files, atomic=False):
    have = sum(f[1] for f in files if f[2] in ("have", "kept"))
    return {"title": {"en": title}, "type": ctype, "lang": "en", "atomic": atomic, "total_bytes": sum(f[1] for f in files),
            "have_bytes": have, "removed_bytes": 0,
            "files": [{"path": f[0], "size": f[1], "status": f[2]} for f in files]}


STATUS = {
    "books-a": col("Books A", "books", [("BA/x/1.txt", 10, "have"), ("BA/x/2.txt", 20, "have"), ("BA/y/3.txt", 30, "have"),
                                        ("BA/y/4.txt", 40, "not_downloaded")]),
    "vid-a": col("Video A", "video", [("VA/1.mp4", 500, "have"), ("VA/2.mp4", 700, "have")]),
    "vid-b": col("Video B", "video", [("VB/1.mp4", 100, "have")]),
    "aud-a": col("Audio A", "audio", [("AA/1.mp3", 60, "have")]),
    "atlas": col("Atlas", "data", [("AT/p1.bin", 300, "have"), ("AT/p2.bin", 300, "have")], atomic=True),
    "empty": col("Empty", "data", [("EM/1.bin", 5, "removed")]),
    T.KEPT_ID: {"title": "Kept", "type": T.KEPT, "lang": "en", "atomic": False, "total_bytes": 90, "removed_bytes": 0,
                "have_bytes": 90, "files": [{"path": "OLD/a.txt", "size": 50, "status": T.KEPT, "atomic": False},
                                            {"path": "OLD/b.txt", "size": 40, "status": T.KEPT, "atomic": True}]},
}


def tree(shortfall=0):
    roots = T.build_tree(STATUS, "en")
    return T.FreeUpTree(roots, T.free_up_suggestions(STATUS, "en", shortfall), shortfall)


def node(ft, nid):
    for r in ft.roots:
        for n in r.walk():
            if n.id == nid:
                return n
    raise KeyError(nid)


class Shape(unittest.TestCase):
    def test_collections_come_in_suggestion_order_and_only_those_with_something_to_remove(self):
        ft = tree()
        self.assertEqual([r.collection for r in ft.roots],
                         [T.KEPT_ID, "vid-a", "vid-b", "aud-a", "atlas", "books-a"])      # 'empty' has nothing present
        self.assertEqual(ft.total_bytes, 50 + 1200 + 100 + 60 + 600 + 60)

    def test_only_removable_lines_are_listed_and_kept_atomic_files_are_not(self):
        ft = tree()
        kept = ft.roots[0]
        self.assertEqual([c.label for c in ft.children(node(ft, "d:%s:OLD" % T.KEPT_ID))], ["a.txt"])
        books = node(ft, "c:books-a")
        self.assertEqual([c.label for c in ft.children(books)], ["BA"])
        self.assertEqual([c.label for c in ft.children(node(ft, "d:books-a:BA"))], ["x", "y"])
        self.assertEqual([c.label for c in ft.children(node(ft, "d:books-a:BA/y"))], ["3.txt"])   # 4.txt not downloaded
        self.assertEqual(ft.removable(kept), 50)
        self.assertFalse(ft.has_children(node(ft, "f:BA/y/3.txt")))

    def test_nothing_is_ticked_to_begin_with(self):
        ft = tree()
        self.assertEqual(ft.ticked_bytes(), 0)
        self.assertTrue(all(ft.state(n) == "off" for r in ft.roots for n in r.walk()))
        self.assertEqual(ft.ticked_nodes(), [])


class Ticks(unittest.TestCase):
    def test_a_file_ticks_partially_up_the_chain(self):
        ft = tree()
        f = node(ft, "f:BA/x/1.txt")
        self.assertIsNone(ft.toggle(f))
        self.assertEqual([ft.state(n) for n in (f, node(ft, "d:books-a:BA/x"), node(ft, "c:books-a"))],
                         ["on", "part", "part"])
        self.assertEqual(ft.ticked_bytes(), 10)

    def test_a_folder_folds_when_all_its_files_are_ticked_a_collection_does_not(self):
        ft = tree()
        ft.toggle(node(ft, "f:BA/x/1.txt"))
        ft.toggle(node(ft, "f:BA/x/2.txt"))
        self.assertEqual([n.id for n in ft.ticked_nodes()], ["d:books-a:BA/x"])
        ft.toggle(node(ft, "f:BA/y/3.txt"))
        self.assertEqual(ft.state(node(ft, "c:books-a")), "on")                 # shown on...
        self.assertEqual([n.id for n in ft.ticked_nodes()], ["d:books-a:BA"])       # ...but asked for as the folder
        self.assertEqual(ft.ticked_bytes(), 60)

    def test_ticking_a_group_swallows_what_was_ticked_below_it_and_never_double_counts(self):
        ft = tree()
        ft.toggle(node(ft, "f:BA/x/1.txt"))
        ft.toggle(node(ft, "c:books-a"))
        self.assertEqual([n.id for n in ft.ticked_nodes()], ["c:books-a"])
        self.assertEqual(ft.ticked_bytes(), 60)
        self.assertEqual(ft.state(node(ft, "f:BA/y/3.txt")), "on")

    def test_unticking_a_file_under_a_ticked_collection_cuts_it_into_the_rest(self):
        ft = tree()
        ft.toggle(node(ft, "c:books-a"))
        ft.toggle(node(ft, "f:BA/x/1.txt"))
        self.assertEqual(ft.state(node(ft, "f:BA/x/1.txt")), "off")
        self.assertEqual(ft.state(node(ft, "f:BA/x/2.txt")), "on")
        self.assertEqual(ft.state(node(ft, "d:books-a:BA/y")), "on")
        self.assertEqual(ft.state(node(ft, "d:books-a:BA")), "part")
        self.assertEqual(ft.state(node(ft, "c:books-a")), "part")
        self.assertEqual(ft.ticked_bytes(), 50)
        plan = T.plan_remove(ft.ticked_nodes())
        self.assertEqual(sorted(plan.files), ["BA/x/2.txt", "BA/y/3.txt"])
        self.assertEqual(plan.collections, [])
        self.assertEqual(plan.bytes, 50)

    def test_unticking_the_collection_clears_everything_under_it(self):
        ft = tree()
        ft.toggle(node(ft, "f:BA/x/1.txt"))
        ft.toggle(node(ft, "d:books-a:BA/y"))
        ft.toggle(node(ft, "c:books-a"))                   # part -> on
        ft.toggle(node(ft, "c:books-a"))                   # on -> off
        self.assertEqual(ft.ticked_nodes(), [])
        self.assertEqual(ft.ticked_bytes(), 0)
        self.assertEqual(ft._below, {})

    def test_the_plan_for_whole_collections_is_by_collection(self):
        ft = tree()
        ft.toggle(node(ft, "c:vid-a"))
        ft.toggle(node(ft, "c:atlas"))
        plan = T.plan_remove(ft.ticked_nodes())
        self.assertEqual(plan.collections, ["atlas", "vid-a"])
        self.assertEqual(plan.files, [])
        self.assertEqual(plan.bytes, 1800)
        self.assertEqual(ft.ticked_bytes(), 1800)

    def test_atomic_files_only_go_with_their_set(self):
        ft = tree()
        self.assertEqual(ft.toggle(node(ft, "f:AT/p1.bin")), "lib.atomic_note")
        self.assertEqual(ft.toggle(node(ft, "d:atlas:AT")), "lib.atomic_note")
        self.assertEqual(ft.ticked_bytes(), 0)
        self.assertIsNone(ft.toggle(node(ft, "c:atlas")))
        self.assertEqual(ft.ticked_bytes(), 600)
        self.assertEqual(ft.toggle(node(ft, "f:AT/p1.bin")), "lib.atomic_note")    # cannot be cut out either

    def test_the_kept_group_removes_its_removable_files_file_by_file(self):
        ft = tree()
        ft.toggle(ft.roots[0])
        plan = T.plan_remove(ft.ticked_nodes())
        self.assertEqual(plan.files, ["OLD/a.txt"])                        # b.txt is atomic: not on offer
        self.assertEqual(ft.ticked_bytes(), 50)

    def test_a_click_changes_the_line_and_the_lines_above_it(self):
        ft = tree()
        f = node(ft, "f:BA/x/1.txt")
        self.assertEqual([n.id for n in ft.affected(f)],
                         ["f:BA/x/1.txt", "d:books-a:BA/x", "d:books-a:BA", "c:books-a"])


class Paging(unittest.TestCase):
    def test_pages_of_PAGE_lines_with_a_remainder(self):
        files = [("BIG/f%04d.bin" % i, 1, "have") for i in range(1203)]
        st = {"big": col("Big", "data", files)}
        ft = T.FreeUpTree(T.build_tree(st, "en"), T.free_up_suggestions(st, "en"))
        folder = ft.roots[0].children[0]
        self.assertEqual(len(ft.children(folder)), 500)
        self.assertEqual(ft.remaining(folder), 703)
        self.assertEqual(len(ft.more(folder)), 500)
        self.assertEqual(len(ft.more(folder)), 203)
        self.assertEqual(ft.remaining(folder), 0)
        ft.toggle(folder)                                                  # ticks the unseen lines too
        self.assertEqual(ft.ticked_bytes(), 1203)

    def test_search_finds_collections_and_files_and_caps_the_list(self):
        ft = tree()
        found, total = ft.search("video")
        self.assertEqual((total, [n.id for n in found]), (2, ["c:vid-a", "c:vid-b"]))
        found, total = ft.search("ba x 2")
        self.assertEqual([n.id for n in found], ["f:BA/x/2.txt"])
        self.assertEqual(ft.search("   "), ([], 0))
        self.assertEqual(ft.search("zzz"), ([], 0))
        self.assertNotIn("f:BA/y/4.txt", [n.id for n in ft.search("ba")[0]])     # not on the drive: not offered
        files = [("BIG/f%04d.bin" % i, 1, "have") for i in range(700)]
        st = {"big": col("Big", "data", files)}
        big = T.FreeUpTree(T.build_tree(st, "en"), T.free_up_suggestions(st, "en"))
        shown, total = big.search("f0")
        self.assertEqual((len(shown), total), (500, 700))


class Model(unittest.TestCase):
    def test_the_model_builds_it_and_words_it_in_both_languages(self):
        lib, info, L = make(self, n_files=200, n_cols=8)
        r = L.free_up_tree(0)
        self.assertTrue(r.ok, r.error)
        ft = r.value
        self.assertEqual([x.ctype for x in ft.roots], ["video", "video", "audio", "audio", "data", "data", "books", "books"])
        label, size, status, state = L.free_up_row(ft, ft.roots[0])
        self.assertIn("Video", label)
        self.assertEqual(state, "off")
        L.set_language("es")
        self.assertIn("Video", L.free_up_row(ft, ft.roots[0])[0])

    def test_summary_against_the_shortfall_marks_enough_and_never_ticks_by_itself(self):
        lib, info, L = make(self, n_files=200, n_cols=8)
        ft = L.free_up_tree(1000).value
        text, frac, enough = L.free_up_summary(ft)
        self.assertEqual((frac, enough), (0.0, False))
        self.assertIn("Ticked", text)
        ft.toggle(ft.roots[0])
        text, frac, enough = L.free_up_summary(ft)
        self.assertTrue(enough, (text, ft.ticked_bytes()))
        self.assertEqual(frac, 1.0)
        self.assertIn("enough", text)
        L.set_language("es")
        self.assertIn("Marcado", L.free_up_summary(ft)[0])
        ft2 = L.free_up_tree(0).value
        ft2.toggle(ft2.roots[0])
        self.assertFalse(L.free_up_summary(ft2)[2])

    def test_removing_what_was_ticked_frees_exactly_the_estimate(self):
        lib, info, L = make(self, n_files=200, n_cols=8, dup_every=9)

        def disk():
            return sum(os.path.getsize(os.path.join(lib, *p.split("/"))) for ps in info["paths"].values() for p in ps
                       if os.path.exists(os.path.join(lib, *p.split("/"))))
        ft = L.free_up_tree(0).value
        ft.toggle(ft.roots[0])
        ft.toggle(next(n for n in ft.roots[1].walk() if n.kind == "file"))
        plan = L.plan_remove(ft.ticked_nodes())
        self.assertFalse(plan.empty)
        before = disk()
        self.assertEqual(L.apply_remove(plan).value, plan.bytes)
        self.assertEqual(before - disk(), plan.bytes)
        self.assertEqual(len(L.free_up_tree(0).value.roots), 7)             # the whole collection is gone from the list


class Timing(unittest.TestCase):
    def test_build_and_tick_at_ten_thousand_files(self):
        lib, info, L = make(self, n_files=10000, n_cols=100)
        t = time.time()
        ft = L.free_up_tree(0).value
        built = time.time() - t
        self.assertLess(built, 3.0, "free_up_tree %.2fs" % built)
        t = time.time()
        for r in ft.roots:
            ft.toggle(r)
        ft.toggle(next(n for n in ft.roots[0].walk() if n.kind == "file"))
        ticked = time.time() - t
        self.assertLess(ticked, 1.5, "100 ticks + a cut %.2fs" % ticked)


if __name__ == "__main__":
    unittest.main()
