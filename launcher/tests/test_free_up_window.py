"""The Free up space window, the Library window's worker-thread calls, the scrolling message and the cheaper row
refreshes (Tk; skipped without a display). The model tests carry the logic; this checks the screen."""
import os
import time
import unittest
from unittest import mock

try:
    import tkinter as tk
    root0 = tk.Tk()
    root0.destroy()
    HAVE_DISPLAY = True
except Exception:
    HAVE_DISPLAY = False

from launcher.tests.test_scale import make
from launcher.tests.test_tk_smoke import pump


KEEP = []        # every Tk root made here stays referenced: a worker thread must never be the one to free an interpreter


def new_root(case):
    root = tk.Tk()
    KEEP.append(root)
    case.addCleanup(root.destroy)
    return root


@unittest.skipUnless(HAVE_DISPLAY, "no display: Tk widgets not constructed")
class FreeUp(unittest.TestCase):
    def setUp(self):
        self.root = new_root(self)

    def open(self, L, shortfall=0, then=None):
        from launcher.app import App, FreeUpWindow
        app = App(L, self.root)
        r = L.free_up_tree(shortfall)
        self.assertTrue(r.ok, r.error)
        win = FreeUpWindow(app, r.value, then)
        self.root.update()
        return app, win

    def test_a_hundred_collections_fit_the_screen_with_the_buttons_in_view(self):
        lib, info, L = make(self, n_files=1000, n_cols=100)
        app, win = self.open(L, shortfall=3000)
        w = win.win
        self.assertLess(w.winfo_height(), 900)                                   # was 2500 px at 100 checkbuttons
        self.assertEqual(len(win.tv.get_children()), 100)
        win.win.geometry("620x440")                                              # the smallest it may be
        self.root.update()
        self.assertEqual(w.winfo_width(), 620)
        for btn in (win.remove_btn,):
            self.assertTrue(btn.winfo_viewable())
            self.assertLessEqual(btn.winfo_rooty() + btn.winfo_height(), w.winfo_rooty() + w.winfo_height())
        self.assertEqual(str(win.remove_btn.cget("state")), "disabled")            # nothing ticked: nothing to remove
        sb = [c for c in win.tv.master.winfo_children() if c.winfo_class() == "TScrollbar"]
        self.assertTrue(sb and sb[0].winfo_viewable())

    def test_nothing_is_pre_ticked_and_the_order_is_the_suggestion_order(self):
        lib, info, L = make(self, n_files=400, n_cols=8)
        app, win = self.open(L)
        kids = win.tv.get_children()
        self.assertEqual([win.tv.set(k, "tick") for k in kids], ["[ ]"] * 8)
        self.assertEqual([win.nodes[k].ctype for k in kids], ["video", "video", "audio", "audio", "data", "data", "books", "books"])

    def test_ticks_the_total_and_the_enough_marker(self):
        lib, info, L = make(self, n_files=400, n_cols=8)
        app, win = self.open(L, shortfall=1000)
        self.assertIn("Ticked", win.total.cget("text"))
        self.assertEqual(win.bar["value"], 0)
        first = win.tv.get_children()[0]
        win.tv.focus(first)
        win.on_space(None)
        self.root.update()
        self.assertEqual(win.tv.set(first, "tick"), "[x]")
        self.assertIn("enough", win.total.cget("text"))
        self.assertEqual(int(win.bar["value"]), 1000)
        self.assertEqual(str(win.remove_btn.cget("state")), "normal")
        win.on_space(None)                                                         # and off again
        self.assertEqual(win.tv.set(first, "tick"), "[ ]")
        self.assertNotIn("enough", win.total.cget("text"))

    def test_partial_tick_up_the_chain_in_the_tree_and_lazy_children(self):
        lib, info, L = make(self, n_files=400, n_cols=2, per_folder=50)
        app, win = self.open(L)
        first = win.tv.get_children()[0]
        self.assertTrue(win.tv.exists(first + " //stub"))                          # lazy: nothing built below yet
        win.tv.focus(first)
        win.tv.item(first, open=True)
        win.on_open(None)
        folder = [k for k in win.tv.get_children(first)][0]
        win.tv.focus(folder)
        win.tv.item(folder, open=True)
        win.on_open(None)
        f = win.tv.get_children(folder)[0]
        win.tv.focus(f)
        win.on_space(None)
        self.root.update()
        self.assertEqual(win.tv.set(f, "tick"), "[x]")
        self.assertEqual(win.tv.set(folder, "tick"), "[-]")
        self.assertEqual(win.tv.set(first, "tick"), "[-]")
        self.assertEqual(win.tv.set(win.tv.get_children()[1], "tick"), "[ ]")

    def test_a_click_redraws_only_the_lines_it_changes(self):
        lib, info, L = make(self, n_files=400, n_cols=4)
        app, win = self.open(L)
        kids = win.tv.get_children()
        for k in kids[:3]:                                                          # open three collections
            win.tv.focus(k)
            win.tv.item(k, open=True)
            win.on_open(None)
        touched = []
        real = win.tv.item

        def spy(iid, *a, **kw):
            if kw:
                touched.append(iid)
            return real(iid, *a, **kw)
        win.tv.item = spy
        win.tv.focus(kids[0])
        win.on_space(None)                                                          # tick a collection
        self.assertIn(kids[0], touched)
        self.assertEqual([t for t in touched if t not in set(win.tv.get_children(kids[0])) | {kids[0]}], [])
        touched[:] = []
        win.on_space(None)
        win.refresh_rows()                                                          # nothing changed: nothing redrawn
        touched[:] = []
        win.refresh_rows()
        self.assertEqual(touched, [])

    def test_pages_of_500_with_a_more_row(self):
        lib, info, L = make(self, n_files=1300, n_cols=1, per_folder=5000)
        app, win = self.open(L)
        c = win.tv.get_children()[0]
        win.tv.focus(c)
        win.tv.item(c, open=True)
        win.on_open(None)
        folder = win.tv.get_children(c)[0]                                          # the collection's own folder...
        win.tv.focus(folder)
        win.tv.item(folder, open=True)
        win.on_open(None)
        folder = win.tv.get_children(folder)[0]                                     # ...and the one with the files
        win.tv.focus(folder)
        win.tv.item(folder, open=True)
        win.on_open(None)
        rows = win.tv.get_children(folder)
        self.assertEqual(len(rows), 501)
        self.assertEqual(win.nodes[rows[-1]].kind, "more")
        win.tv.focus(rows[-1])
        win.on_double(None)
        self.assertEqual(len(win.tv.get_children(folder)), 1001)
        win.tv.focus(win.tv.get_children(folder)[-1])
        win.on_double(None)
        rows = win.tv.get_children(folder)
        self.assertEqual(len(rows), 1300)
        self.assertNotEqual(win.nodes[rows[-1]].kind, "more")

    def test_the_search_is_debounced_and_ticks_a_hit(self):
        lib, info, L = make(self, n_files=400, n_cols=4)
        app, win = self.open(L)
        calls = []
        real = win.fill_roots
        win.fill_roots = lambda: (calls.append(1), real())[1]
        for text in ("c", "co", "col-", "f00001"):
            win.query.set(text)
        self.assertEqual(calls, [])                                                 # nothing yet: the timer was restarted
        pump(self.root, lambda: calls, 3)
        self.assertEqual(len(calls), 1)
        self.assertTrue(win.searching)
        hits = win.tv.get_children()
        self.assertEqual(len(hits), 1)
        self.assertEqual(win.nodes[hits[0]].kind, "file")
        self.assertIn("1 found", win.found.cget("text"))
        win.tv.focus(hits[0])
        win.on_space(None)
        self.assertEqual(win.tv.set(hits[0], "tick"), "[x]")
        self.assertEqual(win.ft.ticked_bytes(), win.ft.removable(win.nodes[hits[0]]))
        win.query.set("")
        win.apply_query()
        self.assertFalse(win.searching)
        self.assertEqual(len(win.tv.get_children()), 4)

    def test_remove_confirms_first_then_removes_with_progress_and_calls_then(self):
        import launcher.app as appmod
        lib, info, L = make(self, n_files=400, n_cols=8)
        done = []
        app, win = self.open(L, then=lambda: done.append("then"))
        shown = []
        app.message = lambda lines, *a, **k: shown.append(lines) or "ok"
        first = win.tv.get_children()[0]
        cid = win.nodes[first].collection
        win.tv.focus(first)
        win.on_space(None)
        asked = []
        with mock.patch.object(appmod.messagebox, "askyesno", lambda t, b, **k: asked.append((t, b)) or False):
            win.remove()
            pump(self.root, lambda: asked, 10)
        self.assertEqual(len(asked), 1)                                             # the confirmation came first...
        self.assertTrue(all(os.path.exists(os.path.join(lib, *p.split("/"))) for p in info["paths"][cid]))   # ...nothing is gone
        self.assertEqual(done, [])
        self.assertTrue(win.win.winfo_exists())
        seen = []
        real = L.apply_remove
        L.apply_remove = lambda plan, progress=None: real(plan, progress=lambda f, t: (seen.append(t), progress(f, t))[1])
        with mock.patch.object(appmod.messagebox, "askyesno", lambda t, b, **k: True):
            win.remove()
            pump(self.root, lambda: done, 15)
        self.assertEqual(done, ["then"])
        self.assertFalse(any(os.path.exists(os.path.join(lib, *p.split("/"))) for p in info["paths"][cid]))
        self.assertTrue(any("Removing files" in t for t in seen), seen)
        self.assertEqual(len(shown), 1)                                             # "Done. ... freed"
        self.assertFalse(win.win.winfo_exists())

    def test_spanish(self):
        lib, info, L = make(self, n_files=400, n_cols=8)
        L.set_language("es")
        app, win = self.open(L, shortfall=500)
        self.assertEqual(win.win.title(), "Liberar espacio")
        self.assertIn("Marcado", win.total.cget("text"))
        self.assertEqual(win.tv.heading("tick")["text"], "Quitar")
        win.win.update_idletasks()
        for w in win.win.winfo_children():
            self.assertLessEqual(w.winfo_reqwidth(), win.win.winfo_width() + 20, w)


@unittest.skipUnless(HAVE_DISPLAY, "no display: Tk widgets not constructed")
class ChooserRefresh(unittest.TestCase):
    def test_a_tick_redraws_only_the_line_its_open_lines_and_the_lines_above(self):
        import shutil
        from launcher.app import App, ChooserWindow
        from launcher.model import NullFetcher
        from launcher.tests.support import H, make_launcher
        env = H.Env(self)
        pack = env.build()

        class Fake(NullFetcher):
            def fetch_manifest(self, dest, progress=None):
                for n in ("manifest.json", "manifest.json.sig", "delegation.json", "delegation.json.sig"):
                    shutil.copy(os.path.join(pack, n), dest)
                return dest
        _e, L = make_launcher(self, env=env, fetcher=Fake())
        plan = L.online_preview().value
        ch = L.catalogue_view(plan)
        root = new_root(self)
        app = App(L, root)
        win = ChooserWindow(app, ch, plan)
        root.update()
        kids = win.tv.get_children()
        for k in kids:                                                              # open every collection
            win.tv.focus(k)
            win.tv.item(k, open=True)
            win.on_open(None)
        total = len(win.nodes)
        self.assertGreater(total, len(kids))
        touched = []
        real = win.tv.item
        win.tv.item = lambda iid, *a, **kw: (touched.append(iid) if kw and "open" not in kw else None, real(iid, *a, **kw))[1]
        win.tv.focus(kids[0])
        win.on_space(None)
        self.assertIn(kids[0], touched)
        self.assertLess(len(touched), total)                                        # not every line ever opened
        self.assertTrue(all(win.nodes[i].collection == win.nodes[kids[0]].collection for i in touched), touched)
        touched[:] = []
        win.refresh_rows()
        self.assertEqual(touched, [])                                               # all in step: nothing redrawn
        win.cancel()


@unittest.skipUnless(HAVE_DISPLAY, "no display: Tk widgets not constructed")
class Other(unittest.TestCase):
    def setUp(self):
        self.root = new_root(self)

    def test_the_library_window_reads_and_removes_on_worker_threads(self):
        import launcher.app as appmod
        lib, info, L = make(self, n_files=200, n_cols=5)
        app = appmod.App(L, self.root)
        win = appmod.LibraryWindow(app)
        self.assertEqual(win.tv.get_children(), ())                                 # the read has not come back yet
        self.assertTrue(pump(self.root, lambda: win.tv.get_children()))
        self.assertEqual(len(win.tv.get_children()), 5)
        first = win.tv.get_children()[0]
        cid = win.nodes[first].collection
        win.tv.selection_set(first)
        asked = []
        with mock.patch.object(appmod.messagebox, "askyesno", lambda t, b, **k: asked.append(b) or True):
            win.remove()
            self.assertTrue(pump(self.root, lambda: "freed" in win.info.cget("text"), 15), win.info.cget("text"))
        self.assertEqual(len(asked), 1)
        self.assertFalse(any(os.path.exists(os.path.join(lib, *p.split("/"))) for p in info["paths"][cid]))
        pump(self.root, lambda: False, 0.5)
        self.assertEqual(len(win.tv.get_children()), 5)                             # reloaded, still listed (as removed)

    def test_a_long_message_scrolls_and_a_short_one_does_not(self):
        import launcher.app as appmod
        lib, info, L = make(self, n_files=30, n_cols=3)
        app = appmod.App(L, self.root)
        seen = {}

        def look(lines):
            real = self.root.wait_window

            def peek(w):
                seen["texts"] = [c for c in _walk(w) if isinstance(c, tk.Text)]
                seen["height"] = w.winfo_reqheight()
                seen["state"] = [str(c.cget("state")) for c in seen["texts"]]
                seen["body"] = [c.get("1.0", "end") for c in seen["texts"]]
                w.destroy()
            self.root.wait_window = peek
            try:
                app.message(lines, "ok")
            finally:
                self.root.wait_window = real
            return dict(seen)

        def _walk(w):
            for c in w.winfo_children():
                yield c
                for d in _walk(c):
                    yield d
        short = look(["Title", "one", "two", "three"])
        self.assertEqual(short["texts"], [])
        self.assertEqual(self.root.winfo_screenheight() > short["height"], True)
        lines = ["Done"] + ["Collection %03d: complete" % i for i in range(150)]
        long = look(lines)
        self.assertEqual(len(long["texts"]), 1)
        self.assertLess(long["height"], 700)
        self.assertEqual(long["state"], ["disabled"])
        self.assertIn("Collection 149", long["body"][0])

    def test_check_options_and_catalogue_do_not_block_the_main_thread(self):
        import launcher.app as appmod
        lib, info, L = make(self, n_files=30, n_cols=3)
        app = appmod.App(L, self.root)
        threads = []
        import threading
        real = L.check_options
        L.check_options = lambda: (threads.append(threading.current_thread()), real())[1]
        picked = []
        app.pick_check = lambda options: picked.append(options)
        app.on_check()
        self.assertEqual(picked, [])                                                # the call is off the Tk thread
        pump(self.root, lambda: picked, 10)
        self.assertEqual(len(picked), 1)
        self.assertIsNot(threads[0], threading.main_thread())

    def test_the_change_window_looks_lines_up_without_scanning(self):
        import launcher.app as appmod
        from launcher.changes_view import ChangeList
        lib, info, L = make(self, n_files=30, n_cols=3)
        app = appmod.App(L, self.root)
        rows = [{"path": "Books/A/book%04d.epub" % k, "title": "b%d" % k, "type": "epub", "col": "c", "col_title": "T",
                 "size": 10 + k, "old_size": 5} for k in range(400)]
        cl = ChangeList("updates", rows, L.t, ticked=True)
        win = appmod.ChangeWindow(app, cl)
        self.root.update()
        self.assertIs(win.by_path("Books/A/book0399.epub"), next(i for i in cl.items if i["path"].endswith("0399.epub")))
        touched = []
        real = win.tv.item
        win.tv.item = lambda iid, *a, **kw: (touched.append(iid) if kw else None, real(iid, *a, **kw))[1]
        win.tv.focus("Books/A/book0007.epub")
        win.on_space(None)
        self.assertEqual(touched, ["Books/A/book0007.epub"])                        # one line, not 400
        touched[:] = []
        win.tick_all(False)
        self.assertEqual(len(touched), 399)                                          # the 399 that changed
        touched[:] = []
        win.refresh_rows()
        self.assertEqual(touched, [])
        win.cancel()


if __name__ == "__main__":
    unittest.main()
