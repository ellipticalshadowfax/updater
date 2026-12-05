import os
import unittest

try:
    import tkinter as tk
    root0 = tk.Tk()
    root0.destroy()
    HAVE_DISPLAY = True
except Exception:
    HAVE_DISPLAY = False

from launcher.tests.support import H, make_launcher
from launcher.tests.test_selfupdate_ui_s8 import UiWorld


@unittest.skipUnless(HAVE_DISPLAY, "no display: Tk widgets not constructed")
class Smoke(unittest.TestCase):
    def test_home_and_library_construct(self):
        from launcher.app import App, LibraryWindow
        env = H.Env(self)
        lib, _ = env.installed()
        _e, L = make_launcher(self, lib=lib, env=env)
        for lang in ("en", "es"):
            L.set_language(lang)
            root = tk.Tk()
            try:
                app = App(L, root)
                win = LibraryWindow(app)
                root.update()
                self.assertEqual(len(win.tv.get_children()), 5)   # System is hidden
                first = win.tv.get_children()[0]
                win.tv.item(first, open=True)
                win.on_open(None)
                win.tv.focus(first)
                win.tv.selection_set(first)
                win.on_select(None)
                root.update()
                for name in ("download", "usb", "share", "library", "ok", "nospace", "lock", "clock", "old",
                             "newer", "pack_broken", "stop", "whole_set", "offline", "unplugged", "lock_drive", "warn"):
                    app.icon_canvas(root, name, 48)
                app.build_home()
                root.update()
            finally:
                root.destroy()

    def test_chooser_constructs_in_both_languages_and_fits_its_window(self):
        import shutil
        from launcher.app import App, ChooserWindow
        from launcher.model import NullFetcher
        env = H.Env(self)
        pack = env.build()

        class Fake(NullFetcher):
            def fetch_manifest(self, dest, progress=None):
                for n in ("manifest.json", "manifest.json.sig", "delegation.json", "delegation.json.sig"):
                    shutil.copy(os.path.join(pack, n), dest)
                return dest
        for lang, free in (("en", 10 ** 9), ("es", 1000)):                # the second drive is too small: red bar
            _e, L = make_launcher(self, env=env, fetcher=Fake(), lang=lang, free=free)
            plan = L.online_preview().value
            ch = L.catalogue_view(plan)
            root = tk.Tk()
            try:
                app = App(L, root)
                win = ChooserWindow(app, ch, plan)
                root.update()
                self.assertEqual(len(win.tv.get_children()), 5)           # one line per visible collection, no files
                first = win.tv.get_children()[0]
                win.tv.focus(first)
                win.tv.item(first, open=True)
                win.on_open(None)
                win.on_space(None)                                        # tick the collection with the keyboard
                root.update()
                self.assertTrue(ch.fit().download > 0)
                self.assertEqual(str(win.go_btn.cget("state")), "normal" if free > 1000 else "disabled")
                win.type_box.current(1)
                win.on_type(None)
                win.query.set("rome")
                win.apply_query()
                root.update()
                self.assertTrue(win.searching)
                win.tick_found(True)
                win.query.set("")
                win.apply_query()
                root.update()
                for w in win.win.winfo_children():                        # nothing is cut off in either language
                    self.assertLessEqual(w.winfo_reqwidth(), win.win.winfo_width() + 20, (lang, w))
                for btn in win.win.winfo_children()[-1].winfo_children():
                    if btn.winfo_class() in ("TButton", "TRadiobutton"):
                        self.assertGreaterEqual(btn.winfo_width(), btn.winfo_reqwidth() - 2, (lang, btn.cget("text")))
                win.cancel()
            finally:
                root.destroy()

    def test_change_screens_help_and_check_picker_construct_in_both_languages(self):
        """Updates, Removed and Moved windows, the Help window and the check-mode picker (the model tests carry the
        logic). Constructed and poked here; not run on Windows."""
        from launcher.app import App, ChangeWindow, HelpWindow
        from launcher.changes_view import ChangeList
        env = H.Env(self)
        lib, _ = env.installed()
        H.write(os.path.join(lib, "x"), "x")
        for lang in ("en", "es"):
            _e, L = make_launcher(self, lib=lib, env=env, lang=lang)
            root = tk.Tk()
            try:
                app = App(L, root)
                rows = [{"path": "Books/A/book%03d.epub" % k, "title": "book%03d.epub" % k, "type": "epub", "col": "c",
                         "col_title": "Things", "size": 1234 + k, "old_size": 1000, "src": "Old/book%03d.epub" % k}
                        for k in range(30)]
                for kind in ("updates", "removed", "moved"):
                    cl = ChangeList(kind, rows, L.t, ticked=(kind == "updates"))
                    win = ChangeWindow(app, cl)
                    root.update()
                    self.assertEqual(len(win.tv.get_children()), 30)
                    if cl.tickable:
                        win.tv.focus(win.tv.get_children()[0])
                        win.on_space(None)
                        self.assertNotEqual(win.tv.set(win.tv.get_children()[0], "tick"),
                                            win.TICK[kind == "updates"])
                        win.tick_all(True)
                        self.assertEqual(len(cl.ticked()), 30)
                        win.query.set("book00")
                        win.apply_query()
                        root.update()
                        self.assertEqual(len(win.tv.get_children()), 10)
                        win.tick_all(False)
                        self.assertEqual(len(cl.ticked()), 20)             # only what the search found
                        win.query.set("")
                        win.apply_query()
                    for w in win.win.winfo_children():                     # nothing is cut off in either language
                        self.assertLessEqual(w.winfo_reqwidth(), win.win.winfo_width() + 20, (lang, kind, w))
                    for btn in win.win.winfo_children()[-1].winfo_children()[-1].winfo_children():
                        if btn.winfo_class() == "TButton":
                            self.assertGreaterEqual(btn.winfo_width(), btn.winfo_reqwidth() - 2, (lang, kind, btn.cget("text")))
                    win.go() if cl.tickable else win.cancel()
                    self.assertEqual(win.result, "go" if cl.tickable else "close")
                hw = HelpWindow(app)
                root.update()
                for i in range(len(hw.pages)):
                    hw.topics.selection_clear(0, "end")
                    hw.topics.selection_set(i)
                    hw.show(None)
                    self.assertEqual(hw.text.get("1.0", "end").strip(), hw.pages[i][2].strip())
                hw.win.destroy()
                app.root.wait_window = lambda w: None                      # the picker is modal: look at it, do not wait
                opts = L.check_options().value
                self.assertIsNone(app.pick_check(opts))
                picker = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)][-1]
                root.update()
                for w in picker.winfo_children()[0].winfo_children():
                    self.assertLessEqual(w.winfo_reqwidth(), picker.winfo_width() + 20, (lang, w))
                picker.destroy()
                app.build_home()
                root.update()
            finally:
                root.destroy()

    def test_the_flow_between_the_change_screens(self):
        """Ask_changes: Updates, then (if the update fits) Removed, then the confirmation before anything is deleted. The
        windows and message boxes are scripted; what is checked is the order and what is handed on."""
        import launcher.app as appmod
        env = H.Env(self)
        src = env.source()
        lib, _v1 = env.installed(source=src)
        hist = os.path.join(src, H.HIST)
        H.write(os.path.join(hist, "modern", "ww2.txt"), "a corrected edition of ww2")
        os.remove(os.path.join(hist, "ancient", "greece.txt"))
        pack = env.build(source=src, version=2)
        _e, L = make_launcher(self, lib=lib, env=env)
        cs = L.review_changes(pack).value
        root = tk.Tk()
        shown, asked = [], []
        real_window = appmod.ChangeWindow
        try:
            app = appmod.App(L, root)

            def script(results):
                class Fake(object):
                    def __init__(self, a, cl):
                        self.cl = cl
                        shown.append(cl.kind)

                    def run(self):
                        res = results.pop(0)
                        if res == "tick":                         # the user ticks the one removed file, then Continue
                            self.cl.set_all(True)
                            res = "go"
                        return res
                appmod.ChangeWindow = Fake
            app.message = lambda lines, *a, **k: (asked.append(lines), "yes")[1]
            script(["go", "tick"])
            out = app.ask_changes(cs, pack, None, online=False)
            self.assertEqual(shown, ["updates", "removed"])
            self.assertEqual(out, ({H.WW2}, {H.GREECE}))
            self.assertEqual(len(asked), 1)                       # the deletion was confirmed first
            self.assertIn("_Removed", asked[0][1])
            shown[:] = []
            cs.removed.set_all(False)
            asked[:] = []
            script(["go", "go"])                                  # nothing ticked for removal: no confirmation
            self.assertEqual(app.ask_changes(cs, pack, None, online=False), ({H.WW2}, set()))
            self.assertEqual(asked, [])
            script(["cancel"])                                    # cancelling the first screen cancels everything
            shown[:] = []
            self.assertIsNone(app.ask_changes(cs, pack, None, online=False))
            self.assertEqual(shown, ["updates"])
            script(["go", "cancel"])
            self.assertIsNone(app.ask_changes(cs, pack, None, online=False))
            asked[:] = []                                         # does not fit: the choice is offered, "free" ends the flow
            app.m._free = 10
            freed = []
            app.free_up_flow = lambda short, then=None: freed.append(short)
            app.message = lambda lines, *a, **k: (asked.append(lines), "free")[1]
            script(["go"])
            self.assertIsNone(app.ask_changes(cs, pack, None, online=False))
            self.assertEqual(len(freed), 1)
            self.assertIn("more free space", asked[0][1])
        finally:
            appmod.ChangeWindow = real_window
            root.destroy()


def _view(**kw):
    from launcher.model import SelfUpdateView
    v = SelfUpdateView()
    v.__dict__.update(kw)
    return v


@unittest.skipUnless(HAVE_DISPLAY, "no display: Tk widgets not constructed")
class SelfUpdateSmoke(UiWorld):
    """Wiring: the question, the restart note and the start-up note as windows, and the flow through them.
    Not run on Windows; the model tests carry the logic."""

    def pump(self, root, until, seconds=10):
        import time
        end = time.time() + seconds
        while not until() and time.time() < end:
            root.update()
            time.sleep(0.01)
        self.assertTrue(until(), "the task did not finish")

    def test_the_three_windows_fit_in_both_languages(self):
        import launcher.app as appmod
        for lang in ("en", "es"):
            m = self.model(lang=lang)
            root = tk.Tk()
            try:
                app = appmod.App(m, root)
                app.root.wait_window = lambda w: None            # modal: look at it, do not wait
                offer = self.offer()
                from launcher import selfupdate as SU
                cases = [
                    ("question", lambda: app.ask_selfupdate(SU.offer_text(offer, lang))),
                    ("restart", lambda: app.ask_restart(None)),
                    ("startup", lambda: (setattr(m, "self_update_outcome", SU.Outcome("rolled_back", False, "5.0", "It did not start properly.")),
                                         app.show_startup_note())),
                ]
                for name, show in cases:
                    before = set(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
                    show()
                    root.update()
                    win = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel) and w not in before][-1]
                    body = win.winfo_children()[0]
                    for w in body.winfo_children():
                        self.assertLessEqual(w.winfo_reqwidth(), win.winfo_width() + 20, (lang, name, w))
                    buttons = [b for f in body.winfo_children() for b in f.winfo_children() if b.winfo_class() == "TButton"]
                    self.assertGreaterEqual(len(buttons), 2 if name != "startup" else 1)
                    for b in buttons:
                        self.assertGreaterEqual(b.winfo_width(), b.winfo_reqwidth() - 2, (lang, name, b.cget("text")))
                    win.destroy()
            finally:
                root.destroy()

    def test_the_question_goes_from_the_worker_to_a_window_and_a_yes_stages(self):
        import launcher.app as appmod
        m = self.model()
        root = tk.Tk()
        try:
            app = appmod.App(m, root)
            asked, done = [], []
            app.ask_selfupdate = lambda text, parent=None: (asked.append(text), True)[1]
            app.run_task(lambda rep, cancel: m.self_update(progress=rep, cancel=cancel), done.append, "x", progress=True,
                         cancel_body="cancel.online.body")
            self.pump(root, lambda: done)
            self.assertTrue(done[0].ok, done[0].error)
            self.assertTrue(done[0].value.staged)
            self.assertEqual(len(asked), 1)
            self.assertIn("5.0", asked[0][1])
        finally:
            root.destroy()

    def test_a_no_in_the_window_downloads_nothing(self):
        import launcher.app as appmod
        m = self.model()
        root = tk.Tk()
        try:
            app = appmod.App(m, root)
            done = []
            app.message = lambda lines, icon="ok", **k: (setattr(self, "shown", lines), k["buttons"][0][1])[1]   # first button: Not now
            app.run_task(lambda rep, cancel: m.self_update(progress=rep, cancel=cancel), done.append, "x", progress=True,
                         cancel_body="cancel.online.body")
            self.pump(root, lambda: done)
            self.assertTrue(done[0].ok and not done[0].value.staged)
            self.assertEqual(self.core.calls, [])
            self.assertIn("5.0", self.shown[1])
        finally:
            root.destroy()

    def test_the_flow_after_the_step_later_continues_now_restarts_a_refusal_continues(self):
        import launcher.app as appmod
        from launcher.model import Result
        m = self.model()
        root = tk.Tk()
        try:
            app = appmod.App(m, root)
            plans, asked = [], []
            app.show_online_plan = plans.append
            canceled = []
            m.online_cancel = lambda plan=None: canceled.append(plan)
            staged = _view(staged=True)
            app.message = lambda lines, *a, **k: (asked.append(lines), "later")[1]
            app.after_self_update(Result(value=staged), "PLAN")               # Later: the library update goes on
            self.assertEqual((plans, canceled, m.restart_requested), (["PLAN"], [], False))
            self.assertIn("Restart", asked[0][0])
            app.message = lambda lines, *a, **k: (asked.append(lines), "now")[1]
            app.after_self_update(Result(value=staged), "PLAN2")              # Now: the window closes, __main__ restarts
            self.assertEqual((plans, canceled, m.restart_requested), (["PLAN"], ["PLAN2"], True))
            with self.assertRaises(tk.TclError):                              # the window really was closed
                root.winfo_exists()
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass
        root = tk.Tk()
        try:
            m2 = self.model()
            app = appmod.App(m2, root)
            plans, errors = [], []
            app.show_online_plan = plans.append
            app.show_error = errors.append
            from launcher.errors_map import describe_error
            from libsync.launcher_release import LauncherReleaseRefused
            ev = describe_error(LauncherReleaseRefused("no"), m2.t)
            app.after_self_update(Result(error=ev), "P")                       # refused: said once, the update goes on
            self.assertEqual((errors, plans), ([ev], ["P"]))
            m2.online_cancel = lambda plan=None: errors.append("cancelled")
            stopped = describe_error(__import__("fetch.errors", fromlist=["x"]).Cancelled(), m2.t)
            app.after_self_update(Result(error=stopped), "Q")                  # Cancel stops everything
            self.assertEqual(plans, ["P"])
            self.assertIn("cancelled", errors)
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
