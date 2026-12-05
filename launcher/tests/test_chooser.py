"""The chooser's view-model, without Tk: lazy tree, ticks, search, type filter, fit bar, and the apply path
against the real core fetcher with the fake onion server."""
import hashlib
import os
import random
import time
import unittest

from launcher import chooser as CH
from launcher.chooser import CatNode, Chooser
from launcher.strings import Translator
from launcher.tests.support import H, make_launcher
from launcher.tests.test_online import Base
from libsync import selection as sel, state

T = Translator("en")


def h(x):
    return hashlib.sha256(x.encode()).hexdigest()


def man_of(cols, files):
    """Cols: {id: {extra fields}}; files: [(col, path, size, with)] -> a manifest dict as parse_manifest returns."""
    out_c = {}
    for cid, extra in cols.items():
        c = {"title": {"en": extra.get("title", cid)}, "type": "books", "lang": "en", "dest": extra.get("dest", cid),
             "atomic": extra.get("atomic", False), "version": 1}
        if "default" in extra:
            c["default"] = extra["default"]
        out_c[cid] = c
    out_f = []
    for col, path, size, side in files:
        e = {"path": path, "col": col, "h": h(path), "size": size}
        if side:
            e["with"] = side
        out_f.append(e)
    return {"collections": out_c, "files": out_f, "version": 1}


def make(man, wanted=(), known=None, have=None, free=10 ** 9, hide=(), removed=()):
    s = sel.Selection(wanted, man["collections"] if known is None else known)
    return Chooser(man, s, have or {}, removed, T, "en", free=free, reserve=0, hide=hide, recorded=s)


def first(ch, label):
    return [n for n in ch.roots() if n.label == label][0]


def kid(ch, node, label):
    return [n for n in ch.children(node) if n.label == label][0]


def wanted(ch):
    return sel.wanted_files(ch.man, ch.sel)


SMALL = man_of(
    {"books": {"title": "Books", "dest": "Books"}, "atlas": {"title": "Atlas", "atomic": True, "dest": "Atlas"},
     "vids": {"title": "Videos", "dest": "Vid", "default": True}},
    [("books", "Books/Hist/rome.epub", 100, None), ("books", "Books/Hist/rome.pdf", 200, None),
     ("books", "Books/Hist/rome.jpg", 5, "Books/Hist/rome.epub"),
     ("books", "Books/Hist/greece.epub", 110, None), ("books", "Books/Sci/atom.epub", 120, None),
     ("books", "Books/Sci/atom.opf", 1, "Books/Sci/atom.epub"), ("books", "Books/Sci/cell.pdf", 130, None),
     ("books", "Books/top.txt", 7, None),
     ("atlas", "Atlas/p1.bin", 800, None), ("atlas", "Atlas/p2.bin", 900, None),
     ("vids", "Vid/a.mp4", 1000, None), ("vids", "Vid/b.mp4", 2000, None)])


class Lazy(unittest.TestCase):
    def big(self):
        files, cols = [], {"big": {"title": "Big", "dest": "Big"}, "small": {"title": "Small", "dest": "Small"}}
        for d in range(100):
            for i in range(250):
                p = "Big/F%03d/book%03d-%03d" % (d, d, i)
                files.append(("big", p + ".epub", 10, None))
                files.append(("big", p + ".jpg", 1, p + ".epub"))     # a cover: not a line of its own
        files.append(("small", "Small/x.txt", 3, None))
        return man_of(cols, files)

    def test_first_screen_builds_no_files_and_one_group_opens_alone(self):
        man = self.big()
        self.assertEqual(len(man["files"]), 50001)
        t0 = time.time()
        ch = make(man)
        CatNode.created = 0
        roots = ch.roots()
        self.assertEqual(CatNode.created, 2)                              # two collections, no folders, no files
        self.assertEqual([r.kind for r in roots], ["collection", "collection"])
        for r in roots:
            ch.row(r)                                                     # counts for the first screen
        self.assertEqual(CatNode.created, 2)
        big = [r for r in roots if r.label == "Big"][0]
        kids = ch.children(big)
        self.assertEqual(CatNode.created, 2 + 100)                        # its 100 folders only
        self.assertTrue(all(k.kind == "folder" for k in kids))
        ch.children(kids[0])
        self.assertEqual(CatNode.created, 2 + 100 + 250)                  # one folder's 250 books, covers hidden
        self.assertLess(time.time() - t0, 30)

    def test_a_huge_folder_pages_its_files(self):
        files = [("c", "C/f%05d.epub" % i, 1, None) for i in range(1300)]
        ch = make(man_of({"c": {"dest": "C"}}, files))
        c = ch.roots()[0]
        CatNode.created = 0
        kids = ch.children(c)
        self.assertEqual([k.kind for k in kids].count("file"), CH.PAGE)
        self.assertEqual(kids[-1].kind, "more")
        self.assertIn("800 more", kids[-1].label)
        self.assertEqual(CatNode.created, CH.PAGE + 1)
        new = ch.more(c)
        self.assertEqual([k.kind for k in new].count("file"), CH.PAGE)
        self.assertEqual(new[-1].kind, "more")
        new = ch.more(c)
        self.assertEqual([k.kind for k in new], ["file"] * 300)
        self.assertEqual(len([k for k in c.kids if k.kind == "file"]), 1300)

    def test_single_folder_chain_is_skipped_and_sidecars_are_hidden(self):
        ch = make(SMALL)
        books = first(ch, "Books")
        self.assertEqual([k.label for k in ch.children(books)], ["Hist", "Sci", "top.txt"])
        self.assertEqual([k.label for k in ch.children(kid(ch, books, "Hist"))],
                         ["greece.epub", "rome.epub", "rome.pdf"])      # rome.jpg follows rome.epub


class Ticks(unittest.TestCase):
    def test_defaults_come_from_the_publisher_and_new_is_marked(self):
        ch = Chooser(SMALL, sel.default_selection(SMALL), {}, [], T, "en", free=10 ** 9, reserve=0)
        self.assertEqual(sorted(ch.sel.wanted), ["vids"])
        self.assertEqual(ch.state(first(ch, "Videos")), "on")
        self.assertEqual(ch.state(first(ch, "Books")), "off")
        newer = Chooser(SMALL, sel.Selection(["books"], ["books"]), {}, [], T, "en", free=10 ** 9, reserve=0)
        self.assertTrue(newer.row(first(newer, "Atlas")).new)
        self.assertIn("(New)", newer.row(first(newer, "Videos")).label)
        self.assertFalse(newer.row(first(newer, "Books")).new)
        self.assertEqual([r.label for r in newer.roots()][-1], "Books")          # New ones are listed first
        self.assertEqual(newer.state(first(newer, "Videos")), "off")      # a New collection is never ticked for you
        self.assertEqual(sorted(newer.selection().known), ["atlas", "books", "vids"])   # seen once the user decides

    def test_tick_and_untick_a_collection_group_and_file(self):
        ch = make(SMALL)
        books = first(ch, "Books")
        ch.set_ticked(books, True)
        self.assertEqual(ch.sel.wanted, ["books"])
        self.assertEqual(ch.state(books), "on")
        hist = kid(ch, books, "Hist")
        rome = kid(ch, hist, "rome.epub")
        ch.set_ticked(rome, False)                                        # one file out of a ticked collection
        self.assertEqual(ch.state(books), "part")
        self.assertEqual(ch.state(hist), "part")
        self.assertEqual(ch.state(kid(ch, books, "Sci")), "on")
        allb = set(e["path"] for e in SMALL["files"] if e["col"] == "books")
        self.assertEqual(wanted(ch), allb - {"Books/Hist/rome.epub", "Books/Hist/rome.jpg"})   # the cover leaves too
        self.assertNotIn("books", ch.sel.wanted)                          # rewritten into smaller entries
        self.assertIn("Books/Sci/", ch.sel.wanted)                        # a whole folder stays one entry
        ch.set_ticked(rome, True)
        self.assertEqual(wanted(ch), allb)
        ch.set_ticked(hist, False)
        self.assertEqual(wanted(ch), allb - {e["path"] for e in SMALL["files"] if e["path"].startswith("Books/Hist/")})
        ch.set_ticked(hist, True)
        self.assertEqual(wanted(ch), allb)
        ch.set_ticked(books, False)
        self.assertEqual(wanted(ch), set())
        self.assertEqual(ch.sel.wanted, [])

    def test_sidecar_follows_its_main_file_never_the_other_way(self):
        ch = make(SMALL)
        books = first(ch, "Books")
        rome = kid(ch, kid(ch, books, "Hist"), "rome.epub")
        ch.set_ticked(rome, True)
        self.assertEqual(wanted(ch), {"Books/Hist/rome.epub", "Books/Hist/rome.jpg"})
        self.assertEqual(ch.fit().download, 105)                          # the cover's bytes count, not its line
        pdf = kid(ch, kid(ch, books, "Hist"), "rome.pdf")
        ch.set_ticked(pdf, True)
        ch.set_ticked(rome, False)
        self.assertEqual(wanted(ch), {"Books/Hist/rome.pdf"})

    def test_atomic_collection_is_one_line_all_or_nothing(self):
        ch = make(SMALL)
        atlas = first(ch, "Atlas")
        self.assertFalse(ch.has_children(atlas))
        ch.toggle(atlas)
        self.assertEqual(wanted(ch), {"Atlas/p1.bin", "Atlas/p2.bin"})
        self.assertEqual(ch.fit().download, 1700)
        ch.toggle(atlas)
        self.assertEqual(wanted(ch), set())

    def test_unticking_never_touches_files_on_the_drive(self):
        have = {"Books/top.txt": [h("Books/top.txt"), 7, "books"]}
        ch = make(SMALL, wanted=["books"], have=have)
        top = kid(ch, first(ch, "Books"), "top.txt")
        self.assertEqual(ch.row(top).status, "On your drive")
        ch.set_ticked(top, False)
        self.assertNotIn("Books/top.txt", wanted(ch))
        self.assertEqual(ch.row(top).status, "On your drive")             # still there: unticking only stops downloads
        self.assertEqual(ch.fit().download, 100 + 200 + 5 + 110 + 120 + 1 + 130)

    def test_counts_per_group_are_have_over_total_without_sidecars(self):
        have = {"Books/Hist/rome.epub": [h("Books/Hist/rome.epub"), 100, "books"],
                "Books/Hist/greece.epub": ["other", 110, "books"]}        # different edition: not "have"
        ch = make(SMALL, have=have)
        books = first(ch, "Books")
        self.assertEqual(ch.row(books).have, "1 of 6")
        self.assertEqual(ch.row(kid(ch, books, "Hist")).have, "1 of 3")
        self.assertEqual(ch.row(kid(ch, books, "Sci")).have, "0 of 2")

    def test_system_collection_is_hidden_and_always_wanted(self):
        man = man_of({"books": {"dest": "Books"}, "sys": {"dest": "System"}},
                     [("books", "Books/a.txt", 5, None), ("sys", "System/bridges.json", 9, None)])
        ch = make(man, hide=["sys"])
        self.assertEqual([r.label for r in ch.roots()], ["books"])
        self.assertEqual(ch.fit().download, 9)
        self.assertEqual(wanted(ch), {"System/bridges.json"})
        self.assertIn("sys", ch.selection().wanted)

    def test_combination_folder_tick_inside_partly_ticked_collection_with_a_removed_file(self):
        removed = [h("Books/Sci/cell.pdf")]
        ch = make(SMALL, wanted=["Books/Hist/greece.epub"], removed=removed)
        books = first(ch, "Books")
        sci = kid(ch, books, "Sci")
        ch.set_ticked(sci, True)
        self.assertEqual(ch.state(books), "part")
        self.assertEqual(wanted(ch), {"Books/Hist/greece.epub", "Books/Sci/atom.epub", "Books/Sci/atom.opf",
                                      "Books/Sci/cell.pdf"})
        self.assertEqual(ch.fit().download, 110 + 120 + 1)                # the removed file is wanted but never fetched
        self.assertEqual(ch.row(kid(ch, sci, "cell.pdf")).status, "You removed it")
        ch.set_ticked(kid(ch, sci, "atom.epub"), False)
        self.assertEqual(wanted(ch), {"Books/Hist/greece.epub", "Books/Sci/cell.pdf"})

    def test_random_ticks_always_match_a_plain_set_model(self):
        rng = random.Random(7)
        ch = make(SMALL)
        books = first(ch, "Books")
        nodes = [books] + list(ch.children(books))
        for k in list(nodes[1:]):
            if k.kind == "folder":
                nodes += ch.children(k)
        want = set()

        def under(n):
            if n.kind == "collection":
                return set(e["path"] for e in SMALL["files"] if e["col"] == "books")
            if n.kind == "folder":
                return set(e["path"] for e in SMALL["files"] if e["path"].startswith(n.prefix))
            return set([n.path] + [e["path"] for e in SMALL["files"] if e.get("with") == n.path])
        for _ in range(200):
            n, on = rng.choice(nodes), rng.random() < 0.5
            ch.set_ticked(n, on)
            want = want | under(n) if on else want - under(n)
            self.assertEqual(wanted(ch), want)


class Filter(unittest.TestCase):
    def test_types_counts_and_all_filetypes(self):
        ch = make(SMALL)
        types = dict(ch.file_types())
        self.assertEqual(types["epub"], 3)
        self.assertEqual(types["pdf"], 2)
        self.assertNotIn("jpg", types)                                    # covers are not lines
        self.assertEqual(ch.type_label("epub", 3), "EPUB (3)")
        self.assertEqual(ch.type_label(""), "No type")

    def test_filter_narrows_lines_and_counts_and_ticks_only_what_it_shows(self):
        ch = make(SMALL)
        ch.set_filter("epub")
        books = first(ch, "Books")
        self.assertNotIn("Atlas", [r.label for r in ch.roots()])          # nothing of that type in it
        self.assertEqual(ch.row(books).have, "0 of 3")
        self.assertEqual([k.label for k in ch.children(kid(ch, books, "Hist"))], ["greece.epub", "rome.epub"])
        ch.set_ticked(books, True)
        self.assertEqual(wanted(ch), {"Books/Hist/greece.epub", "Books/Hist/rome.epub", "Books/Hist/rome.jpg",
                                      "Books/Sci/atom.epub", "Books/Sci/atom.opf"})
        self.assertEqual(ch.state(books), "on")                           # all it shows is ticked
        ch.set_filter(None)
        self.assertEqual(ch.state(first(ch, "Books")), "part")            # the pdfs and the text are not
        ch.set_filter("epub")
        ch.set_ticked(first(ch, "Books"), False)
        self.assertEqual(wanted(ch), set())

    def test_filter_does_not_change_the_fit(self):
        ch = make(SMALL, wanted=["books"])
        before = ch.fit().download
        ch.set_filter("pdf")
        self.assertEqual(ch.fit().download, before)


class Search(unittest.TestCase):
    def test_search_finds_by_any_part_of_the_path_and_ticks_all_found(self):
        ch = make(SMALL)
        nodes, total = ch.search("sci epub")
        self.assertEqual([n.path for n in nodes], ["Books/Sci/atom.epub"])
        nodes, total = ch.search("rome")
        self.assertEqual([n.path for n in nodes], ["Books/Hist/rome.epub", "Books/Hist/rome.pdf"])
        ch.set_ticked(nodes[1], True)
        self.assertEqual(ch.state(nodes[1]), "on")
        ch.set_found(True)
        self.assertEqual(wanted(ch), {"Books/Hist/rome.epub", "Books/Hist/rome.jpg", "Books/Hist/rome.pdf"})
        ch.set_found(False)
        self.assertEqual(wanted(ch), set())
        self.assertEqual(ch.search("  "), ([], 0))
        self.assertEqual(ch.search("zzz"), ([], 0))
        ch.set_filter("pdf")
        self.assertEqual([n.path for n in ch.search("rome")[0]], ["Books/Hist/rome.pdf"])

    def test_search_is_capped_but_tick_all_found_reaches_everything(self):
        man = man_of({"c": {"dest": "C"}}, [("c", "C/f%04d.txt" % i, 1, None) for i in range(CH.SEARCH_LIMIT + 50)])
        ch = make(man)
        nodes, total = ch.search("f0")
        self.assertEqual((len(nodes), total), (CH.SEARCH_LIMIT, CH.SEARCH_LIMIT + 50))
        ch.set_found(True)
        self.assertEqual(len(wanted(ch)), CH.SEARCH_LIMIT + 50)


class FitBar(unittest.TestCase):
    def test_fits_and_does_not_fit_with_a_plain_hint(self):
        ch = make(SMALL, wanted=["vids"], free=5000)
        f = ch.fit()
        self.assertTrue(f.fits)
        self.assertEqual(f.download, 3000)
        self.assertAlmostEqual(f.fraction, 0.6)
        self.assertIn("enough room", f.text)
        ch.set_free(2000)
        f = ch.fit()
        self.assertFalse(f.fits)
        self.assertTrue(f.offer_free_up)
        self.assertEqual(f.shortfall, 1000)
        self.assertEqual(f.fraction, 1.0)
        self.assertIn("free up space", f.text)
        ch.set_ticked(first(ch, "Videos"), False)
        self.assertEqual(ch.fit().download, 0)
        self.assertIn("Nothing to download", ch.fit().text)

    def test_same_content_under_two_paths_counts_once(self):
        man = man_of({"c": {"dest": "C"}}, [("c", "C/a.txt", 50, None), ("c", "C/b.txt", 50, None)])
        man["files"][1]["h"] = man["files"][0]["h"]
        self.assertEqual(make(man, wanted=["c"]).fit().download, 50)


class Strings(unittest.TestCase):
    def keys(self):
        from launcher import strings
        return [k for k in strings.EN if k.startswith("chooser.")]

    def test_every_chooser_string_exists_in_both_languages(self):
        from launcher import strings
        self.assertGreater(len(self.keys()), 30)
        for k in self.keys():
            self.assertIn(k, strings.ES)

    def test_spanish_labels_stay_short_enough_for_the_widgets(self):
        from launcher import strings
        short = ("chooser.search", "chooser.search.clear", "chooser.types", "chooser.type.all", "chooser.type.none",
                 "chooser.col.name", "chooser.col.size", "chooser.col.have", "chooser.col.status", "chooser.new",
                 "chooser.whole", "chooser.status.have", "chooser.status.queued", "chooser.status.removed",
                 "chooser.tick_found", "chooser.untick_found")
        for k in short:
            self.assertLessEqual(len(strings.ES[k]), 30, k)
            self.assertLessEqual(len(strings.ES[k]), len(strings.EN[k]) * 2 + 4, k)
        for k in self.keys():
            self.assertLessEqual(len(strings.ES[k]), int(len(strings.EN[k]) * 1.6) + 12, k)


# ---- the apply path, against the real core fetcher and the fake onion server ---------------------------------
class Apply(Base):
    def setUp(self):
        from fetch_tests.servers import FakeOnion, FakeSocks
        self.env = H.Env(self)
        self.src = self.env.source()
        spec = self.env.spec()
        for cid in ("placeholder-history-en", "placeholder-system"):
            spec["collections"][cid]["default"] = True
        self.pack = self.env.build(source=self.src, spec=spec)
        self.onion = FakeOnion(self, self.pack)
        self.socks = FakeSocks(self, self.onion.port)

    def root(self, ch, label):
        return [r for r in ch.roots() if r.label == label][0]

    def test_blank_drive_starts_from_the_publishers_defaults_and_downloads_only_what_is_ticked(self):
        L = self.launcher()
        plan = L.online_preview().value
        ch = L.catalogue_view(plan)
        self.assertEqual(sorted(ch.sel.wanted), ["placeholder-history-en", "placeholder-system"])
        self.assertIsNone(sel.load_selection(L.config.library))           # nothing saved until the user says Download
        want_bytes = 120 + 300 + 150 + H.BRIDGES_SIZE
        self.assertEqual(ch.fit().download, want_bytes)
        audio = self.root(ch, "Talks")
        ch.toggle(audio)
        self.assertEqual(ch.fit().download, want_bytes + 1500)
        ch.toggle(audio)
        r = L.online_apply(plan, selection=ch.selection())
        self.assertTrue(r.ok, r.error and r.error.detail)
        got = set(state.load_state(L.config.library)["have"])
        self.assertEqual(got, {H.ROME, H.GREECE, H.WW2, H.BRIDGES_FILE})
        stored = sel.load_selection(L.config.library)
        self.assertEqual(sorted(stored.wanted), ["placeholder-history-en", "placeholder-system"])
        self.assertEqual(len(self.store_requests()), 4)                   # nothing else was asked of the server
        for p in (H.TALK, H.INTRO, H.ATLAS1):
            self.assertFalse(os.path.exists(os.path.join(L.config.library, *p.split("/"))))

    def test_second_visit_shows_have_over_total_and_a_tick_adds_more(self):
        L = self.launcher()
        ch = L.catalogue_view(L.online_preview().value)
        self.assertTrue(L.online_apply(L.online_preview().value, selection=ch.selection()).ok)
        self.onion.requests[:] = []
        plan = L.online_preview().value
        ch = L.catalogue_view(plan)
        self.assertEqual(ch.row(self.root(ch, "World History")).have, "3 of 3")
        self.assertEqual(ch.fit().download, 0)
        ch.toggle(self.root(ch, "Talks"))
        r = L.online_apply(plan, selection=ch.selection())
        self.assertTrue(r.ok, r.error and r.error.detail)
        self.assertEqual(len(self.store_requests()), 1)
        self.assertIn(H.TALK, state.load_state(L.config.library)["have"])

    def test_cancelling_the_chooser_saves_nothing_on_a_blank_drive(self):
        L = self.launcher()
        plan = L.online_preview().value
        L.catalogue_view(plan)
        L.online_cancel(plan)
        self.assertIsNone(sel.load_selection(L.config.library))
        self.assertFalse(os.path.exists(L.config.fetch_dir))

    def test_not_enough_room_is_known_before_anything_is_downloaded(self):
        L = self.launcher(free=1000)
        ch = L.catalogue_view(L.online_preview().value)
        ch.toggle(self.root(ch, "Intro videos (480p)"))
        f = ch.fit()
        self.assertFalse(f.fits)
        self.assertTrue(f.offer_free_up)
        self.assertEqual(self.store_requests(), [])

    def test_an_old_drive_with_no_selection_is_frozen_and_new_things_do_not_arrive(self):
        from fetch_tests.servers import FakeOnion, FakeSocks
        lib = self.env.lib()
        self.env.do_import(lib, self.pack)                                # imported before the chooser existed
        self.assertIsNone(sel.load_selection(lib))
        src2 = self.env.source()                                          # v2: a new edition and a new collection
        H.write(os.path.join(src2, "placeholder-history-en", "ancient", "rome.txt"), "Rome, second edition")
        H.write(os.path.join(src2, "placeholder-extra", "extra.txt"), "something new")
        spec2 = self.env.spec(version=2)
        spec2["collections"]["placeholder-history-en"]["version"] = 2
        spec2["collections"]["placeholder-extra"] = {"title": {"en": "Extra"}, "type": "books", "lang": "en",
                                                    "dest": "Extra", "atomic": False, "version": 1, "default": True}
        pack2 = self.env.build(source=src2, spec=spec2, version=2)
        self.onion = FakeOnion(self, pack2)
        self.socks = FakeSocks(self, self.onion.port)
        L = self.launcher_on(lib)
        plan = L.online_preview().value
        ch = L.catalogue_view(plan)
        frozen = sel.load_selection(lib)                                  # frozen before the first update
        self.assertEqual(sorted(frozen.wanted), sorted(state.load_state(lib)["have"]))
        extra = self.root(ch, "Extra")
        self.assertTrue(ch.row(extra).new)
        self.assertEqual(ch.state(extra), "off")                          # even though the publisher defaults it on
        self.assertEqual(ch.fit().download, len("Rome, second edition"))   # a new edition of a file it has: yes
        r = L.online_apply(plan, selection=ch.selection())
        self.assertTrue(r.ok, r.error and r.error.detail)
        self.assertFalse(os.path.exists(os.path.join(lib, "Extra", "extra.txt")))
        self.assertEqual(H.read(os.path.join(lib, *H.ROME.split("/"))), b"Rome, second edition")
        self.assertEqual(len(self.store_requests()), 1)
        self.onion.requests[:] = []                                       # next visit: no longer New; the user ticks it
        plan = L.online_preview().value
        ch = L.catalogue_view(plan)
        extra = self.root(ch, "Extra")
        self.assertFalse(ch.row(extra).new)
        ch.toggle(extra)
        self.assertTrue(L.online_apply(plan, selection=ch.selection()).ok)
        self.assertTrue(os.path.exists(os.path.join(lib, "Extra", "extra.txt")))

    def launcher_on(self, lib):
        """An online launcher over an existing library (the base class makes its own drive)."""
        from launcher import online
        _env, L = make_launcher(self, lib=lib, env=self.env)
        L.fetcher = online.CoreFetcher(L.config, {"onion": "abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcd.onion"},
                                       now=H.NOW, free_bytes=10 ** 9, sleep=lambda s: None, backoff=0,
                                       connect=self.connect())
        return L

    def test_unticking_in_the_chooser_never_deletes_what_the_drive_has(self):
        L = self.launcher()
        ch = L.catalogue_view(L.online_preview().value)
        self.assertTrue(L.online_apply(L.online_preview().value, selection=ch.selection()).ok)
        plan = L.online_preview().value
        ch = L.catalogue_view(plan)
        ch.set_ticked(self.root(ch, "World History"), False)
        self.assertEqual(ch.fit().download, 0)
        self.assertTrue(L.online_apply(plan, selection=ch.selection()).ok)
        for p in (H.ROME, H.GREECE, H.WW2):
            self.assertTrue(os.path.exists(os.path.join(L.config.library, *p.split("/"))), p)
            self.assertIn(p, state.load_state(L.config.library)["have"])


if __name__ == "__main__":
    unittest.main()
