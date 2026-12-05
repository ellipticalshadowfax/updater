"""Wiring: the self-update mechanism as the launcher shows it. Model level, no Tk (the window pieces are in
test_tk_smoke.py). Same scratch drive and throwaway keys as test_selfupdate_s8; no network."""
import os
import threading
import time
import unittest

from .support import H
from . import test_selfupdate_s8 as S8
from launcher import errors_map as EM
from launcher import selfupdate as SU
from launcher import strings
from launcher.config import Config
from launcher.model import Launcher, SelfUpdateView
from libsync import launcher_release as LR
from libsync.launcher_release import LauncherReleaseRefused

NOW = H.NOW


class FakeCore(S8.FakeFetcher):
    """The core Fetcher as the model sees it through CoreFetcher.fetcher: the small signed files, download_one, cancel."""

    def __init__(self, blobs, store, small=None, **kw):
        S8.FakeFetcher.__init__(self, blobs, store, **kw)
        self.small, self.cancel, self.small_calls = small or {}, None, 0

    def fetch_small_files(self, wanted):
        self.small_calls += 1
        return dict(self.small)


class FakeOnline(object):
    """What CoreFetcher is to the model after fetch_manifest: `.fetcher` is the connected core Fetcher."""

    def __init__(self, core):
        self.fetcher, self.closed = core, 0

    def close(self):
        self.closed += 1


class Answerer(threading.Thread):
    """The Tk thread's part: takes the question the worker put on the broker and answers it."""

    def __init__(self, model, yes):
        threading.Thread.__init__(self)
        self.daemon = True
        self.m, self.yes, self.asked = model, yes, []

    def run(self):
        end = time.time() + 10
        while time.time() < end:
            req = self.m.broker.take()
            if req is not None:
                self.asked.append((req.kind, req.host))
                req.answer(self.yes)
                return
            time.sleep(0.01)


class UiWorld(S8.World):
    def setUp(self):
        S8.World.setUp(self)
        self.env.anchors.save(os.path.join(self.app, "trust.json"))        # the launcher reads its roots from here
        self.old_tree = S8.tree(self.app)

    def model(self, lang="en", release=True, now=NOW, **kw):
        small = {}
        if release:
            data, sig = self.release(**kw)
            small = {LR.RELEASE_PATH: data, LR.SIG_PATH: sig}
        else:
            self.blobs = {}
        self.core = FakeCore(self.blobs, self.env.path("fetch-store"), small=small)
        self.online = FakeOnline(self.core)
        return Launcher(Config(app_dir=self.app, library=self.lib), lang=lang, fetcher=self.online, free_bytes=10 ** 9,
                        now=now)

    def run_with_answer(self, model, yes, **kw):
        ans = Answerer(model, yes)
        ans.start()
        seen = []
        res = model.self_update(progress=lambda f, text: seen.append(text), **kw)
        ans.join(5)
        return res, ans.asked, seen


class Asking(UiWorld):
    """the user is asked first; nothing is downloaded without a yes."""

    def test_a_yes_downloads_into_staging_and_changes_nothing_live(self):
        m = self.model()
        res, asked, seen = self.run_with_answer(m, True)
        self.assertTrue(res.ok, res.error)
        self.assertTrue(res.value.staged and res.value.asked)
        self.assertEqual(res.value.version, "5.0")
        self.assertEqual(len(asked), 1)
        kind, (title, body) = asked[0]
        self.assertEqual(kind, "selfupdate")
        self.assertIn("5.0", body)
        self.assertIn("Your files are not touched", body)
        self.assertEqual(len(self.core.calls), 4)
        self.assertEqual(SU.read_journal(self.app)["phase"], "staged")
        self.assertEqual(S8.tree(self.app, skip=S8.WORK), self.old_tree)
        self.assertEqual(seen, [m.t("selfupdate.checking"), m.t("selfupdate.staging")])

    def test_a_no_downloads_nothing_and_leaves_no_staging_folder(self):
        m = self.model()
        res, asked, seen = self.run_with_answer(m, False)
        self.assertTrue(res.ok)
        self.assertTrue(res.value.asked)
        self.assertFalse(res.value.staged)
        self.assertEqual(self.core.calls, [])
        self.assertFalse(os.path.exists(os.path.join(self.app, SU.STAGED)))
        self.assertFalse(SU.pending(self.app))
        self.assertEqual(seen, [m.t("selfupdate.checking")])

    def test_nobody_answering_and_a_cancel_mean_no(self):
        m = self.model()
        res = m.self_update(cancel=lambda: True)               # the Cancel button was pressed
        self.assertTrue(res.ok)
        self.assertFalse(res.value.staged)
        self.assertEqual(self.core.calls, [])
        self.assertFalse(os.path.exists(os.path.join(self.app, SU.STAGED)))

    def test_the_cancel_is_handed_to_the_fetcher_for_the_download(self):
        m = self.model()
        flag = lambda: False                                   # noqa: E731
        self.run_with_answer(m, True, cancel=flag)
        self.assertIs(self.core.cancel, flag)

    def test_nothing_newer_means_no_question(self):
        m = self.model(files=S8.OLD, serial=3)                 # the same files as the running folder: nothing changes
        res = m.self_update()
        self.assertTrue(res.ok)
        self.assertFalse(res.value.asked or res.value.staged)
        self.assertEqual(self.core.calls, [])

    def test_no_release_on_the_server_means_no_question(self):
        m = self.model(release=False)
        res = m.self_update()
        self.assertTrue(res.ok)
        self.assertFalse(res.value.asked or res.value.staged)

    def test_a_download_that_fails_leaves_the_drive_as_it_was(self):
        m = self.model()
        self.core.fail_at = 1                                  # the stick is pulled after the first file
        res, _asked, _seen = self.run_with_answer(m, True)
        self.assertFalse(res.ok)
        self.assertFalse(os.path.exists(os.path.join(self.app, SU.STAGED)))
        self.assertFalse(SU.pending(self.app))
        self.assertEqual(S8.tree(self.app, skip=S8.WORK), self.old_tree)

    def test_no_space_is_the_ordinary_space_error_and_nothing_is_downloaded(self):
        m = self.model()
        m._free = 1000
        res, _asked, _seen = self.run_with_answer(m, True)
        self.assertFalse(res.ok)
        self.assertEqual(res.error.key, "space")
        self.assertEqual(self.core.calls, [])


class Refused(UiWorld):
    """A release the launcher refuses: a plain message, no question, nothing changed (the brick scenarios)."""

    def check(self, m, lang="en"):
        res = m.self_update()
        self.assertFalse(res.ok)
        self.assertEqual(res.error.key, "release")
        self.assertEqual(self.core.calls, [])
        self.assertEqual(S8.tree(self.app), self.old_tree)
        self.assertFalse(SU.pending(self.app))
        e = res.error
        self.assertEqual(e.title, m.t("err.release.title"))
        self.assertIn("nothing was changed" if lang == "en" else "no se cambió nada", e.body)
        self.assertIn("date and time" if lang == "en" else "fecha y la hora", e.hint)
        self.assertNotIn("err.release", e.title + e.body + e.hint)
        return e

    def test_a_signing_key_only_release_is_refused_in_both_languages(self):
        for lang in ("en", "es"):
            e = self.check(self.model(lang=lang, who="signing"), lang)
            self.assertTrue(e.detail)                          # the English reason is behind More details

    def test_an_expired_release_names_the_clock_in_its_detail(self):
        m = self.model(now=LATER_PLUS)
        e = self.check(m)
        self.assertIn("date on this computer", e.detail)

    def test_a_replay_of_an_older_release_is_refused(self):
        m = self.model(serial=5)
        self.assertTrue(self.run_with_answer(m, False)[0].ok)  # serial 5 is accepted (and remembered), then declined
        m2 = self.model(serial=4)
        self.check(m2)

    def test_a_refusal_error_is_in_the_error_table(self):
        e = EM.describe_error(LauncherReleaseRefused("The program update was not accepted. Nothing was changed."),
                              strings.Translator("es"))
        self.assertEqual((e.key, e.icon), ("release", "lock"))
        self.assertIn("No se aceptó", e.title)
        self.assertIn("Nothing was changed", e.detail)


LATER_PLUS = S8.LATER + 100


class Waiting(UiWorld):
    def test_a_downloaded_update_is_reported_not_downloaded_twice(self):
        m = self.model()
        self.assertTrue(self.run_with_answer(m, True)[0].value.staged)
        n_calls, n_small = len(self.core.calls), self.core.small_calls
        self.assertTrue(m.self_update_possible())
        res = m.self_update()
        self.assertTrue(res.ok and res.value.waiting)
        self.assertFalse(res.value.staged or res.value.asked)
        self.assertEqual((len(self.core.calls), self.core.small_calls), (n_calls, n_small))

    def test_the_step_is_skipped_without_a_connected_fetcher(self):
        self.env.anchors.save(os.path.join(self.app, "trust.json"))
        m = Launcher(Config(app_dir=self.app, library=self.lib), lang="en", free_bytes=10 ** 9, now=NOW)
        self.assertFalse(m.self_update_possible())             # the stub fetcher: no step, no window
        res = m.self_update()
        self.assertTrue(res.ok)
        self.assertIsInstance(res.value, SelfUpdateView)
        self.assertFalse(res.value.asked or res.value.staged or res.value.waiting)

    def test_a_fetcher_with_a_core_is_possible(self):
        self.assertTrue(self.model().self_update_possible())


class StartupNote(UiWorld):
    def test_nothing_to_say_is_none(self):
        m = self.model()
        self.assertIsNone(m.startup_note())
        m.self_update_outcome = SU.Outcome()
        self.assertIsNone(m.startup_note())

    def test_a_rolled_back_update_is_said_once_in_each_language(self):
        for lang, word in (("en", "old version was put back"), ("es", "se volvió a poner la anterior")):
            m = self.model(lang=lang)
            m.self_update_outcome = SU.Outcome("rolled_back", False, "5.0", "It did not start properly.")
            title, text, detail = m.startup_note()
            self.assertEqual(title, m.t("selfupdate.outcome.title"))
            self.assertIn(word, text)
            self.assertIn("Your files were not touched" if lang == "en" else "Sus archivos no se tocaron", text)
            self.assertEqual(detail, "It did not start properly.")
            if lang == "es":
                self.assertNotIn("It did not start", text)     # no English tail in the Spanish sentence
            else:
                self.assertIn(detail, text)
            self.assertIsNone(m.startup_note())                 # once

    def test_a_not_applied_update_says_nothing_was_changed(self):
        for lang, word in (("en", "Nothing was changed"), ("es", "No se cambió nada")):
            m = self.model(lang=lang)
            m.self_update_outcome = SU.Outcome("not_applied", False, "5.0", "A downloaded file is missing or damaged.")
            self.assertIn(word, m.startup_note()[1])

    def test_applied_is_not_a_note(self):
        m = self.model()
        m.self_update_outcome = SU.Outcome("applied", True, "5.0")
        self.assertIn("5.0", m.startup_note()[1])               # the text exists (the program restarts at once, so
        #                                                         this is only seen if a restart is not wanted)

    def test_restart_text_in_both_languages(self):
        for lang in ("en", "es"):
            m = self.model(lang=lang)
            for again in (False, True):
                title, body, now, later = m.restart_text(again)
                for s in (title, body, now, later):
                    self.assertTrue(s and "selfupdate." not in s)
            self.assertNotEqual(m.restart_text()[1], m.restart_text(True)[1])
        self.assertEqual(self.model().restart_text()[2:], ("Restart now", "Later"))
        self.assertEqual(self.model(lang="es").restart_text()[2:], ("Reiniciar ahora", "Más tarde"))


class StartUp(UiWorld):
    """__main__'s start step over a real journal: a roll-back restarts the program, and the restarted one says it, once."""

    def config(self):
        return Config(app_dir=self.app, library=self.lib)

    def test_a_rollback_is_told_by_the_restarted_program_once(self):
        from launcher import __main__ as M
        self.stage(expires=int(time.time()) + 30 * 86400)         # __main__ reads the real clock
        self.assertTrue(self.start().restart)                   # the swap: new files in place, restart
        self.assertEqual(M.self_update_start(self.config()).kind, None)       # first trial start (marks booting)
        out = SU.start_step(self.app, self.env.anchors)         # the new version never confirmed: rolled back
        self.assertEqual((out.kind, out.restart), ("rolled_back", True))
        first = M.self_update_start(self.config())              # the restarted program (the journal is not pending)
        self.assertEqual(first.kind, "rolled_back")
        self.assertFalse(first.restart)
        self.assertEqual(M.self_update_start(self.config()).kind, None)       # and never again
        self.assertEqual(SU.rolled_back_serial(self.app), 3)    # the release is still remembered as bad

    def test_a_restart_outcome_is_not_marked_told_before_the_restart(self):
        from launcher import __main__ as M
        self.stage(expires=int(time.time()) + 30 * 86400)         # __main__ reads the real clock
        out = M.self_update_start(self.config())                # staged -> applied: restart
        self.assertEqual((out.kind, out.restart), ("applied", True))
        self.assertFalse(SU.read_journal(self.app).get("told"))

    def test_a_not_applied_outcome_is_told_in_the_same_start_and_marked(self):
        from launcher import __main__ as M
        self.stage(expires=int(time.time()) + 30 * 86400)         # __main__ reads the real clock
        os.remove(os.path.join(self.app, SU.STAGED, "_internal", "code.pyc"))   # antivirus
        out = M.self_update_start(self.config())
        self.assertEqual((out.kind, out.restart), ("not_applied", False))
        self.assertEqual(M.self_update_start(self.config()).kind, None)


class Strings(unittest.TestCase):
    PREFIXES = ("selfupdate.", "err.release.", "help.topic.program", "help.text.program")

    def keys(self):
        return [k for k in strings.EN if k.startswith(self.PREFIXES)]

    def test_both_languages_have_every_sentence(self):
        self.assertGreaterEqual(len(self.keys()), 15)
        for k in self.keys():
            self.assertIn(k, strings.ES)
            self.assertTrue(strings.ES[k].strip(), k)
            self.assertNotEqual(strings.ES[k], strings.EN[k], k)

    def test_spanish_buttons_and_labels_fit_the_widgets(self):
        for k in ("selfupdate.yes", "selfupdate.no", "selfupdate.restart.now", "selfupdate.restart.later"):
            self.assertLessEqual(len(strings.ES[k]), 20, k)
            self.assertLessEqual(len(strings.ES[k]), len(strings.EN[k]) * 2 + 8, k)
        for k in ("help.topic.program", "selfupdate.restart.title", "selfupdate.outcome.title", "err.release.title"):
            self.assertLessEqual(len(strings.ES[k]), 52, k)
        self.assertLessEqual(len(strings.ES["help.topic.program"]), 36)        # the Help topic list is 32 characters wide
        for k in self.keys():
            self.assertLessEqual(len(strings.ES[k]), int(len(strings.EN[k]) * 1.6) + 12, k)

    def test_plain_words_and_no_leftover_placeholders(self):
        for lang in strings.LANGS:
            for k in self.keys():
                s = strings.TABLES[lang][k]
                for bad in ("signature", "firma", "hash", "manifest", "tombstone"):
                    self.assertNotIn(bad, s.lower(), (lang, k))
                self.assertNotIn("{", s, (lang, k))

    def test_the_help_topic_says_it_asks_first_and_that_the_old_version_is_kept(self):
        en, es = strings.EN["help.text.program"], strings.ES["help.text.program"]
        for word in ("asks you first", "downloads nothing unless you say yes", "Launcher.previous", "Restore-Launcher",
                     "never touched", "date and time"):
            self.assertIn(word, en)
        for word in ("primero le pregunta", "Launcher.previous", "Restore-Launcher", "nunca toca", "fecha y la hora"):
            self.assertIn(word, es)


if __name__ == "__main__":
    unittest.main()
