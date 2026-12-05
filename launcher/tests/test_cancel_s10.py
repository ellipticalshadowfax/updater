"""Cancel for Check my drive and the online update, and Tor progress text.
No real Tor anywhere: the Tor side uses the fetch_tests fakes (fake process and controller behind the real
TorManager) and the fake onion server."""
import hashlib
import os
import unittest

from launcher import online
from launcher.model import CancelToken
from launcher.tests.support import H, make_launcher
from launcher.tests.test_online import Base, ONION, SETTINGS
from fetch_tests.test_tor import World


def snapshot(root):
    out = {}
    for d, _dirs, files in os.walk(root):
        for n in files:
            p = os.path.join(d, n)
            with open(p, "rb") as f:
                out[os.path.relpath(p, root)] = hashlib.sha256(f.read()).hexdigest()
    return out


class CancelCheck(unittest.TestCase):
    def installed(self, lang="en"):
        env = H.Env(self)
        lib, _ = env.installed()
        return make_launcher(self, lib=lib, env=env, lang=lang)[1]

    def test_cancel_leaves_the_library_unchanged_and_says_stopped(self):
        L = self.installed()
        before = snapshot(L.config.library)
        token = CancelToken()
        seen = []

        def progress(frac, text):
            seen.append(frac)
            token.set()                                  # the user presses Cancel after the first report
        r = L.check_drive(progress=progress, cancel=token)
        self.assertFalse(r.ok)
        self.assertEqual(r.error.key, "stopped")
        self.assertEqual(snapshot(L.config.library), before)
        self.assertLess(len(seen), 5)                    # it stopped promptly, not after hashing everything

    def test_without_cancel_the_check_still_completes(self):
        L = self.installed()
        r = L.check_drive(progress=lambda f, t: None, cancel=CancelToken())
        self.assertTrue(r.ok, r.error)
        self.assertTrue(r.value.report.clean)

    def test_stopped_text_in_both_languages(self):
        titles = set()
        for lang in ("en", "es"):
            L = self.installed(lang)
            token = CancelToken()
            token.set()
            r = L.check_drive(progress=lambda f, t: None, cancel=token)
            self.assertEqual(r.error.key, "stopped")
            for s in (r.error.title, r.error.body, r.error.hint):
                self.assertTrue(s and "{" not in s and not s.startswith("err."), (lang, s))
            titles.add(r.error.title)
        self.assertEqual(len(titles), 2)

    def test_cancel_text_keys_exist_in_both_languages(self):
        for lang in ("en", "es"):
            L = self.installed(lang)
            for key in ("cancel.title", "cancel.check.body", "cancel.online.body", "cancel.stopping"):
                self.assertNotEqual(L.t(key), key, (lang, key))

    def test_a_cancel_token_is_not_swallowed_by_the_ui_callback_guard(self):
        L = self.installed()

        def bad(frac, text):
            raise RuntimeError("ui died")
        token = CancelToken()
        token.set()
        r = L.check_drive(progress=bad, cancel=token)
        self.assertEqual(r.error.key, "stopped")


class TorProxy(object):
    """Real TorManager over the fetch_tests fake process, but pointing the SOCKS address at the fake proxy."""

    def __init__(self, mgr, socks_port):
        self.mgr, self.socks_port = mgr, socks_port

    @property
    def socks_address(self):
        return ("127.0.0.1", self.socks_port)

    def start_with_fallback(self, *a, **kw):
        return self.mgr.start_with_fallback(*a, **kw)

    def stop(self):
        self.mgr.stop()


class TorText(Base):
    def setUp(self):
        self.build()
        self.world = World(self, {"direct": "ok"})

    def launcher_tor(self, lang="en"):
        env, L = make_launcher(self, env=self.env, lang=lang)
        os.makedirs(os.path.join(L.config.app_dir, "ClientAuth"), exist_ok=True)
        H.write(os.path.join(L.config.app_dir, "ClientAuth", "lib.auth_private"), "x:descriptor:x25519:y")
        H.write(os.path.join(L.config.app_dir, "Tor", online.tor_name()), "")
        self.tor = TorProxy(self.world.mgr(), self.socks.port)
        self.fetcher = online.CoreFetcher(L.config, dict(SETTINGS), now=H.NOW, free_bytes=10 ** 9,
                                          sleep=lambda s: None, backoff=0, tor_factory=lambda **kw: self.tor)
        L.fetcher = self.fetcher
        return L

    def test_tor_progress_reaches_the_user_as_text_in_both_languages(self):
        for lang, word in (("en", "Connecting to the network (50%)"), ("es", "Conectando a la red (50%)")):
            self.world.spawned[:] = []
            L = self.launcher_tor(lang)
            got = []
            r = L.online_preview(progress=lambda f, text: got.append((f, text)))
            self.assertTrue(r.ok, r.error and r.error.detail)
            texts = [t for _f, t in got]
            self.assertIn(word, texts)
            self.assertTrue(any("(100%)" in t for t in texts))
            fr = [f for f, t in got if t == word]
            self.assertAlmostEqual(fr[0], 0.5)
            L.online_cancel(r.value)

    def test_cancel_during_bootstrap_stops_tor_keeps_fetch_resumable_and_imports_nothing(self):
        L = self.launcher_tor()
        keep = os.path.join(L.config.fetch_dir, "partial", "abc.part")        # an earlier run's partial download
        H.write(keep, "half")
        lib_before = snapshot(L.config.library)
        token = CancelToken()

        def progress(frac, text):
            if frac is not None and frac >= 0.1:
                token.set()
        r = L.online_preview(progress=progress, cancel=token)
        self.assertEqual(r.error.key, "stopped")
        self.assertIsNone(self.tor.mgr.proc)                                   # tor was stopped
        self.assertTrue(self.world.procs[0].calls)
        self.assertEqual(self.world.controllers[0].signals, ["HALT"])
        self.assertEqual(snapshot(L.config.library), lib_before)               # incl. the kept partial file
        self.assertTrue(os.path.isfile(keep))
        self.assertEqual(self.store_requests(), [])
        self.assertEqual(self.onion.paths(), [])                               # never reached the server

    def test_cancel_while_downloading_keeps_the_work_and_the_next_run_resumes(self):
        L = self.launcher()
        r = L.online_preview()
        self.assertTrue(r.ok)
        token = CancelToken()
        lib_files = snapshot(L.config.library)

        def progress(frac, text):
            if self.store_requests():
                token.set()
        done = L.online_apply(r.value, progress=progress, cancel=token)
        self.assertEqual(done.error.key, "stopped")
        self.assertTrue(os.path.isdir(L.config.fetch_dir))                     # kept for the next run
        outside = lambda s: dict((k, v) for k, v in s.items() if not k.startswith(os.path.join(".library", "fetch")))
        self.assertEqual(outside(snapshot(L.config.library)), outside(lib_files))     # nothing imported
        for p in H.ALL_PATHS:
            self.assertFalse(os.path.isfile(os.path.join(L.config.library, *p.split("/"))), p)
        r = L.online_preview()
        self.assertTrue(r.ok)
        done = L.online_apply(r.value)
        self.assertTrue(done.ok, done.error and done.error.detail)
        self.assertEqual(done.value.result.added, len(H.ALL_PATHS))


try:
    import tkinter as tk
    from tkinter import messagebox, ttk
    _r = tk.Tk()
    _r.destroy()
    HAVE_DISPLAY = True
except Exception:
    HAVE_DISPLAY = False
_ROOTS = []        # keep destroyed roots referenced: Tcl aborts if another thread's GC frees an interpreter


@unittest.skipUnless(HAVE_DISPLAY, "no display: the cancel button was not exercised")
class CancelButton(unittest.TestCase):
    def run_window(self, answer, press):
        """Open run_task with a worker that waits for the token; press the Cancel button; return (token, done)."""
        from launcher.app import App
        import time
        _e, L = make_launcher(self)
        root = tk.Tk()
        _ROOTS.append(root)
        self.addCleanup(lambda: root.winfo_exists() and root.destroy())
        app = App(L, root)
        asked, got, seen = [], [], {}
        real = messagebox.askyesno
        messagebox.askyesno = lambda title, body, **kw: asked.append((title, body)) or answer
        self.addCleanup(setattr, messagebox, "askyesno", real)

        def worker(rep, cancel):
            seen["token"] = cancel
            deadline = time.time() + 5
            while not cancel() and time.time() < deadline and not seen.get("release"):
                time.sleep(0.01)
            return cancel()
        app.run_task(worker, got.append, "x", progress=True, cancel_body="cancel.check.body")
        root.update()
        win = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)][0]
        btn = [w for w in win.winfo_children() if isinstance(w, ttk.Button)][0]
        self.assertEqual(btn.cget("text"), "Cancel")
        press(btn)
        root.update()
        if not answer:
            seen["release"] = True
        end = time.time() + 5
        while not got and time.time() < end:
            root.update()
            time.sleep(0.01)
        root.update()
        return seen["token"], got, asked, win

    def test_confirm_yes_stops_the_task(self):
        token, got, asked, win = self.run_window(True, lambda b: b.invoke())
        self.assertEqual(got, [True])
        self.assertTrue(token.is_set())
        self.assertEqual(len(asked), 1)
        self.assertEqual(asked[0][0], "Stop now?")
        self.assertFalse(win.winfo_exists())

    def test_confirm_no_keeps_going(self):
        token, got, asked, _win = self.run_window(False, lambda b: b.invoke())
        self.assertEqual(got, [False])
        self.assertFalse(token.is_set())
        self.assertEqual(len(asked), 1)

    def test_a_task_without_cancel_has_no_button(self):
        from launcher.app import App
        _e, L = make_launcher(self)
        root = tk.Tk()
        _ROOTS.append(root)
        self.addCleanup(lambda: root.winfo_exists() and root.destroy())
        app = App(L, root)
        got = []
        app.run_task(lambda: 1, got.append)
        win = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)][0]
        self.assertEqual([w for w in win.winfo_children() if isinstance(w, ttk.Button)], [])
        import time
        end = time.time() + 5
        while not got and time.time() < end:
            root.update()
            time.sleep(0.01)
        self.assertEqual(got, [1])


if __name__ == "__main__":
    unittest.main()
