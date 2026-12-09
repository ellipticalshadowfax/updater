"""The change screens' model (Updates, Removed, Moved), the check-mode picker, the help text, and the
strings. No Tk here (the smoke test builds the windows). The apply paths run against the real core and, for the online flow,
the real core fetcher with the fake onion server."""
import os
import shutil
import unittest

from launcher import changes_view as CV
from launcher.changes_view import ChangeList, ChangeSet
from launcher import model, strings
from launcher.model import CancelToken
from launcher.strings import Translator
from launcher.tests.support import H, make_launcher
from launcher.tests.test_online import Base
from libsync import changes as changesmod, selection as sel, state

T = Translator("en")
HIST = H.HIST
ROME2 = "Books/History/rome/rome.txt"
WW2, GREECE, ROME = H.WW2, H.GREECE, H.ROME


def items(n, size=10, prefix="Books/x/", **extra):
    out = []
    for k in range(n):
        d = {"path": "%sfile%04d.epub" % (prefix, k), "title": "file%04d.epub" % k, "type": "epub", "col": "c",
             "col_title": "Things", "size": size, "old_size": size - 1}
        d.update(extra)
        out.append(d)
    return out


# ---- the list widgets' model ------------------------------------------------------------------------------------
class Lists(unittest.TestCase):
    def test_updates_start_ticked_removed_start_unticked_moved_cannot_be_ticked(self):
        up, rm = ChangeList("updates", items(3), T, ticked=True), ChangeList("removed", items(3), T, ticked=False)
        mv = ChangeList("moved", [{"path": "B/a", "src": "A/a", "size": 0}], T)
        self.assertEqual((len(up.ticked()), len(rm.ticked())), (3, 0))
        mv.set_all(True)
        mv.set_on("B/a", True)
        self.assertEqual(mv.ticked(), set())
        self.assertFalse(mv.tickable)

    def test_search_narrows_and_tick_all_acts_on_what_was_found(self):
        cl = ChangeList("removed", items(5, prefix="Books/Rome/") + items(5, prefix="Books/Greece/"), T)
        cl.set_query("rome")
        self.assertEqual(len(cl.matches()), 5)
        self.assertIn("5", cl.scope_line())
        cl.set_all(True)
        self.assertTrue(all(p.startswith("Books/Rome/") for p in cl.ticked()))
        self.assertEqual(len(cl.ticked()), 5)
        cl.set_query("")
        self.assertEqual(cl.scope_line(), "")
        cl.set_all(False)                                    # no search: everything
        self.assertEqual(cl.ticked(), set())
        cl.set_query("rome greece")                          # every word must match
        self.assertEqual(cl.matches(), [])
        cl.set_query("things")                               # the collection's title is searched too
        self.assertEqual(len(cl.matches()), 10)

    def test_a_long_list_shows_a_page_but_select_all_reaches_every_line(self):
        cl = ChangeList("updates", items(CV.LIMIT + 300), T, ticked=False)
        shown, total = cl.shown()
        self.assertEqual((len(shown), total), (CV.LIMIT, CV.LIMIT + 300))
        self.assertIn("300", cl.more_line())
        cl.set_all(True)
        self.assertEqual(len(cl.ticked()), CV.LIMIT + 300)
        cl.set_query("file0007")
        self.assertEqual(cl.more_line(), "")

    def test_counts_and_rows(self):
        cl = ChangeList("updates", items(4, size=1000), T, ticked=True)
        cl.toggle("Books/x/file0001.epub")
        self.assertEqual(cl.count_line(), "3 of 4 ticked (3 KB)")
        name, where, size, note, on = cl.row(cl.items[0])
        self.assertEqual((name, where, size, note, on), ("file0000.epub", "Books/x", "1 KB", "was 999 bytes", True))
        self.assertFalse(cl.row(cl.items[1])[4])
        self.assertEqual(ChangeList("updates", items(1), Translator("es"), ticked=True).count_line(), "1 de 1 marcados (10 bytes)")

    def test_accept_updates_is_a_set_whenever_there_was_something_to_choose(self):
        class Ch(object):
            updated, removed, moved = items(2), [], []
        cs = ChangeSet(Ch(), T)
        cs.updates.set_all(False)
        self.assertEqual(cs.accept_updates(), set())                  # refuse all: a set, never None
        self.assertTrue(cs.needs_review)

        class Empty(object):
            updated, removed, moved = [], [], []
        cs = ChangeSet(Empty(), T)
        self.assertIsNone(cs.accept_updates())
        self.assertFalse(cs.needs_review)

    def test_the_publishers_system_files_are_not_listed_but_new_editions_are_accepted(self):
        sysf = {"path": "System/bridges.json", "title": "bridges.json", "type": "json", "col": "sys", "col_title": "S",
                "size": 5, "old_size": 4}

        class Ch(object):
            updated, removed, moved = items(1) + [sysf], [dict(sysf, size=3)], []
        cs = ChangeSet(Ch(), T, hide=["sys"])
        self.assertEqual(len(cs.updates.items), 1)
        self.assertEqual(cs.removed.items, [])
        cs.updates.set_all(False)
        self.assertEqual(cs.accept_updates(), {"System/bridges.json"})


# ---- real changes, real apply ----------------------------------------------------------------------------------------
class Screens(unittest.TestCase):
    def setUp(self):
        self.env = H.Env(self)
        self.src = self.env.source()
        self.lib, self.v1 = self.env.installed(source=self.src)
        _e, self.L = make_launcher(self, lib=self.lib, env=self.env)
        self.hist = os.path.join(self.src, HIST)
        H.write(os.path.join(self.hist, "modern", "ww2.txt"), "a corrected edition of ww2")       # updated
        os.remove(os.path.join(self.hist, "ancient", "greece.txt"))                                  # removed
        os.makedirs(os.path.join(self.hist, "rome"))                                                 # moved
        os.rename(os.path.join(self.hist, "ancient", "rome.txt"), os.path.join(self.hist, "rome", "rome.txt"))
        self.v2 = self.env.build(source=self.src, version=2)

    def p(self, rel):
        return os.path.join(self.lib, *rel.split("/"))

    def review(self):
        r = self.L.review_changes(self.v2)
        self.assertTrue(r.ok, r.error and r.error.detail)
        return r.value

    def test_the_three_groups_with_their_defaults(self):
        cs = self.review()
        self.assertEqual([i["path"] for i in cs.updates.items], [WW2])
        self.assertEqual([i["path"] for i in cs.removed.items], [GREECE])
        self.assertEqual([(i["src"], i["path"]) for i in cs.moved.items], [(ROME, ROME2)])
        self.assertEqual(cs.updates.ticked(), {WW2})                  # ticked by default
        self.assertEqual(cs.removed.ticked(), set())                  # keep by default
        self.assertEqual(cs.accept_updates(), {WW2})
        self.assertEqual(cs.delete_removed(), set())
        self.assertIsNone(self.L.delete_removed_text(cs))             # nothing ticked, so nothing to confirm
        self.assertEqual(self.review().changes.bytes("moved"), len(H.read(self.p(ROME))))   # a move costs no download

    def test_reviewing_changes_nothing_on_the_drive(self):
        before = H.snapshot(self.lib)
        self.review()
        self.assertEqual(H.snapshot(self.lib), before)

    def test_defaults_replace_keep_and_move(self):
        cs = self.review()
        r = self.L.run_import(self.v2, accept_updates=cs.accept_updates(), delete_removed=cs.delete_removed())
        self.assertTrue(r.ok, r.error and r.error.detail)
        self.assertEqual(H.read(self.p(WW2)), b"a corrected edition of ww2")
        self.assertTrue(os.path.isfile(self.p(GREECE)))               # kept: never deleted by default
        self.assertTrue(os.path.isfile(self.p(ROME2)))
        self.assertFalse(os.path.exists(self.p(ROME)))
        v = r.value
        self.assertEqual([(m["src"], m["dst"]) for m in v.moved], [(ROME, ROME2)])
        text = "\n".join(v.lines)
        self.assertIn("Replaced by a new edition: 1", text)
        self.assertIn("Kept although the publisher stopped listing them: 1", text)
        self.assertNotIn("Set aside", text)                           # kept files are not "retired" any more
        ml = self.L.moved_list(v)
        self.assertEqual([(i["src"], i["path"]) for i in ml.items], [(ROME, ROME2)])
        self.assertFalse(ml.tickable)

    def test_unticking_an_update_keeps_the_old_edition_and_ticking_a_removal_moves_it_to_removed(self):
        cs = self.review()
        old = H.read(self.p(WW2))
        cs.updates.set_all(False)
        cs.removed.toggle(GREECE)
        title, body, yes = self.L.delete_removed_text(cs)
        self.assertIn("1 files", body)
        self.assertIn("_Removed", body)
        r = self.L.run_import(self.v2, accept_updates=cs.accept_updates(), delete_removed=cs.delete_removed())
        self.assertTrue(r.ok, r.error and r.error.detail)
        self.assertEqual(H.read(self.p(WW2)), old)
        self.assertFalse(os.path.exists(self.p(GREECE)))
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "_Removed", *GREECE.split("/"))))   # recoverable
        text = "\n".join(r.value.lines)
        self.assertIn("Older editions you chose to keep: 1", text)
        self.assertIn("Moved to the _Removed folder: 1", text)

    def test_the_summary_is_in_both_languages_and_has_no_raw_keys(self):
        cs = self.review()
        r = self.L.run_import(self.v2, accept_updates=set(), delete_removed={GREECE})
        self.assertTrue(r.ok)
        for lang in ("en", "es"):
            L = make_launcher(self, lib=self.lib, env=self.env, lang=lang)[1]
            view = model.ImportView(r.value.result, L.t)
            for line in view.lines:
                self.assertNotIn("import.", line)
                self.assertNotIn("{", line)

    def test_a_pack_that_is_not_genuine_is_an_error_screen_not_a_traceback(self):
        bad = self.env.clone(self.v2)
        with open(os.path.join(bad, "manifest.json"), "ab") as f:
            f.write(b" ")
        r = self.L.review_changes(bad)
        self.assertFalse(r.ok)
        self.assertEqual(r.error.key, "fake")

    def test_fit_is_checked_with_the_choices(self):
        cs = self.review()
        small = make_launcher(self, lib=self.lib, env=self.env, free=10)[1]
        r = small.check_choices(self.v2, None, cs, online=False)
        self.assertTrue(r.ok, r.error and r.error.detail)
        self.assertFalse(r.value.fits)
        r = self.L.check_choices(self.v2, None, cs, online=False)
        self.assertTrue(r.value.fits)

    def test_fit_check_reports_its_phase_in_both_languages(self):
        cs = self.review()
        for lang in ("en", "es"):
            self.L.set_language(lang)
            seen = []
            r = self.L.check_choices(self.v2, None, cs, online=False, progress=lambda f, text: seen.append(text))
            self.assertTrue(r.ok)
            self.assertEqual(seen, [self.L.t("progress.preview")])
            self.assertNotEqual(self.L.t("changes.updates.checking"), "changes.updates.checking")


# ---- the online flow, with the real core fetcher and the fake onion server --------------------------------------------
class OnlineChoices(Base):
    def setUp(self):
        self.env = H.Env(self)
        self.src = self.env.source()
        v1 = self.env.build(source=self.src)
        self.lib = self.env.lib()
        self.env.do_import(self.lib, v1)
        hist = os.path.join(self.src, HIST)
        H.write(os.path.join(hist, "modern", "ww2.txt"), "a corrected edition of ww2")
        os.remove(os.path.join(hist, "ancient", "greece.txt"))
        os.makedirs(os.path.join(hist, "rome"))
        os.rename(os.path.join(hist, "ancient", "rome.txt"), os.path.join(hist, "rome", "rome.txt"))
        self.pack = self.env.build(source=self.src, version=2)
        from fetch_tests.servers import FakeOnion, FakeSocks
        self.onion = FakeOnion(self, self.pack)
        self.socks = FakeSocks(self, self.onion.port)
        from launcher import online
        _e, self.L = make_launcher(self, lib=self.lib, env=self.env)
        self.L.fetcher = online.CoreFetcher(self.L.config, {"onion": "abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcd.onion"},
                                            now=H.NOW, free_bytes=10 ** 9, sleep=lambda s: None, backoff=0,
                                            connect=self.connect())

    def p(self, rel):
        return os.path.join(self.lib, *rel.split("/"))

    def start(self):
        plan = self.L.online_preview().value
        ch = self.L.catalogue_view(plan)
        selection = ch.selection()
        cs = self.L.review_changes(plan.pack_dir, selection)
        self.assertTrue(cs.ok, cs.error and cs.error.detail)
        return plan, selection, cs.value

    def test_the_review_after_the_chooser_finds_the_three_groups(self):
        _plan, _sel, cs = self.start()
        self.assertEqual([i["path"] for i in cs.updates.items], [WW2])
        self.assertEqual([i["path"] for i in cs.removed.items], [GREECE])
        self.assertEqual(len(cs.moved.items), 1)
        self.assertEqual(self.store_requests(), [])                    # looking costs nothing

    def test_a_refused_update_is_not_downloaded_and_the_old_file_stays(self):
        plan, selection, cs = self.start()
        old = H.read(self.p(WW2))
        cs.updates.set_all(False)
        r = self.L.online_apply(plan, selection=selection, accept_updates=cs.accept_updates(),
                                delete_removed=cs.delete_removed())
        self.assertTrue(r.ok, r.error and r.error.detail)
        self.assertEqual(self.store_requests(), [])                    # nothing was asked of the server
        self.assertEqual(H.read(self.p(WW2)), old)
        self.assertTrue(os.path.isfile(self.p(GREECE)))
        self.assertTrue(os.path.isfile(self.p(ROME2)))
        self.assertIn("Older editions you chose to keep: 1", "\n".join(r.value.lines))

    def test_an_accepted_update_is_downloaded_and_a_ticked_removal_goes_to_removed(self):
        plan, selection, cs = self.start()
        cs.removed.toggle(GREECE)
        r = self.L.online_apply(plan, selection=selection, accept_updates=cs.accept_updates(),
                                delete_removed=cs.delete_removed())
        self.assertTrue(r.ok, r.error and r.error.detail)
        self.assertEqual(len(self.store_requests()), 1)
        self.assertEqual(H.read(self.p(WW2)), b"a corrected edition of ww2")
        self.assertFalse(os.path.exists(self.p(GREECE)))
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "_Removed", *GREECE.split("/"))))
        self.assertEqual(len(r.value.moved), 1)

    def test_a_kept_file_is_not_offered_again_next_time(self):
        plan, selection, cs = self.start()
        r = self.L.online_apply(plan, selection=selection, accept_updates=cs.accept_updates(),
                                delete_removed=cs.delete_removed())
        self.assertTrue(r.ok)
        self.assertTrue(os.path.isfile(self.p(GREECE)))
        self.onion.requests[:] = []
        plan = self.L.online_preview().value
        cs2 = self.L.review_changes(plan.pack_dir, self.L.catalogue_view(plan).selection()).value
        self.assertFalse(cs2.needs_review)
        self.assertEqual([k["path"] for k in changesmod.kept_files(self.lib)], [GREECE])


# ---- the check picker ---------------------------------------------------------------------------------------------
class CheckPicker(unittest.TestCase):
    def setUp(self):
        self.env = H.Env(self)
        self.lib, self.pack = self.env.installed()
        self.L = make_launcher(self, lib=self.lib, env=self.env)[1]

    def options(self, L=None):
        r = (L or self.L).check_options()
        self.assertTrue(r.ok, r.error and r.error.detail)
        return r.value

    def test_quick_sample_full_are_offered_with_quick_preselected_and_each_says_what_it_proves(self):
        o = self.options()
        self.assertEqual([x.key for x in o.options], ["quick", "sample", "full"])
        self.assertEqual(o.default, "quick")
        quick, sample, full = (o.get(k) for k in ("quick", "sample", "full"))
        self.assertIn("cannot prove", quick.says)
        self.assertIn("cannot prove", sample.says)
        self.assertIn("5%", sample.says)
        self.assertIn("only way to prove", full.says)
        self.assertEqual((quick.mode, sample.mode, full.mode), ("quick", "sample", "full"))

    def test_resume_is_offered_only_when_a_record_exists(self):
        self.assertEqual(self.options().recorded, 0)
        r = self.L.check_drive(mode="full", resume=True, fresh=True)
        self.assertTrue(r.ok)
        o = self.options()
        self.assertEqual(o.recorded, len(H.ALL_PATHS))
        self.assertEqual([x.key for x in o.options], ["quick", "sample", "full", "resume"])
        self.assertIn(str(len(H.ALL_PATHS)), o.get("resume").says)
        self.assertEqual((o.get("resume").mode, o.get("resume").resume, o.get("resume").fresh), ("full", True, False))

    def test_both_languages_have_every_sentence(self):
        _e, es = make_launcher(self, lib=self.lib, env=self.env, lang="es")
        self.L.check_drive(mode="full", resume=True, fresh=True)
        for L in (self.L, es):
            for o in self.options(L).options:
                self.assertTrue(o.label and o.says)
                self.assertNotIn("check.mode", o.label + o.says)
                self.assertNotIn("{", o.says)
        self.assertNotEqual(self.options().get("quick").says, self.options(es).get("quick").says)

    def test_quick_finds_a_missing_and_a_truncated_file_and_says_it_is_not_proof(self):
        os.remove(os.path.join(self.lib, *H.GREECE.split("/")))
        with open(os.path.join(self.lib, *H.ROME.split("/")), "ab") as f:
            f.write(b"x")
        v = self.L.check_drive(mode="quick").value
        self.assertEqual((len(v.report.missing), len(v.report.damaged)), (1, 1))
        self.assertTrue(v.can_repair)
        self.assertFalse(v.proven)
        self.assertEqual(v.mode, "quick")
        self.assertIn("did not read every file", " ".join(v.lines))

    def test_a_clean_quick_check_says_the_contents_were_not_read(self):
        v = self.L.check_drive(mode="quick").value
        self.assertTrue(v.report.clean)
        self.assertEqual(v.report.hashed_files, 0)
        self.assertIn("not read", v.lines[0])
        self.assertIn("does not prove", v.lines[0])

    def test_quick_misses_a_same_size_change_and_full_finds_it(self):
        H.tamper(os.path.join(self.lib, *H.ROME.split("/")))             # same size, different bytes
        quick = self.L.check_drive(mode="quick").value
        self.assertTrue(quick.report.clean)                               # honest limit: it cannot see this
        self.assertFalse(quick.proven)
        full = self.L.check_drive(mode="full").value
        self.assertFalse(full.report.clean)
        self.assertTrue(full.proven)
        self.assertNotIn("did not read every file", " ".join(full.lines))

    def test_sample_reads_a_share_and_says_how_many(self):
        v = self.L.check_drive(mode="sample").value
        n = len(H.ALL_PATHS)
        import math
        self.assertEqual(v.report.hashed_files, int(math.ceil(n * model.SAMPLE_SHARE)))
        self.assertIn("were read in full", v.lines[0])
        self.assertIn("does not prove", v.lines[0])

    def test_quick_progress_counts_files_not_bytes(self):
        got = []
        self.L.check_drive(mode="quick", progress=lambda f, t: got.append(t))
        self.assertTrue(got)
        self.assertTrue(all("bytes" not in t and "KB" not in t and not t.startswith("progress.") for t in got), got)
        self.assertTrue(any("of %d" % len(H.ALL_PATHS) in t for t in got), got)

    def test_resume_skips_what_an_earlier_full_check_proved_and_says_so(self):
        self.assertTrue(self.L.check_drive(mode="full", resume=True, fresh=True).ok)
        v = self.L.check_drive(mode="full", resume=True).value
        self.assertEqual(v.report.skipped_verified, len(H.ALL_PATHS))
        self.assertEqual(v.report.hashed_files, 0)
        self.assertIn("were not read again", " ".join(v.lines))
        self.assertTrue(v.proven)

    def test_a_fresh_full_check_forgets_the_old_record_and_reads_everything(self):
        self.L.check_drive(mode="full", resume=True, fresh=True)
        v = self.L.check_drive(mode="full", resume=True, fresh=True).value
        self.assertEqual((v.report.skipped_verified, v.report.hashed_files), (0, len(H.ALL_PATHS)))

    def test_a_changed_file_is_rechecked_by_resume(self):
        self.L.check_drive(mode="full", resume=True, fresh=True)
        H.tamper(os.path.join(self.lib, *H.ROME.split("/")))
        v = self.L.check_drive(mode="full", resume=True).value
        self.assertFalse(v.report.clean)
        self.assertEqual(v.report.hashed_files, 1)

    def test_a_cancelled_full_check_keeps_what_it_proved_so_it_can_be_continued(self):
        token, seen = CancelToken(), []

        def progress(f, t):
            seen.append(t)
            if len(seen) > 4:
                token.set()
        r = self.L.check_drive(progress=progress, cancel=token, mode="full", resume=True, fresh=True)
        self.assertFalse(r.ok)
        self.assertEqual(r.error.key, "stopped")
        recorded = self.options().recorded
        self.assertGreater(recorded, 0)
        self.assertLess(recorded, len(H.ALL_PATHS))
        v = self.L.check_drive(mode="full", resume=True).value
        self.assertEqual(v.report.skipped_verified, recorded)

    def test_the_default_of_the_model_call_stays_full(self):
        H.tamper(os.path.join(self.lib, *H.ROME.split("/")))
        self.assertFalse(self.L.check_drive().value.report.clean)

    def test_no_library_is_not_an_error(self):
        _e, L = make_launcher(self)
        self.assertEqual([o.key for o in self.options(L).options], ["quick", "sample", "full"])
        self.assertTrue(L.check_drive(mode="quick").ok)


# ---- help ------------------------------------------------------------------------------------------------------------
class Help(unittest.TestCase):
    ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    def test_six_topics_in_both_languages(self):
        for lang in ("en", "es"):
            pages = make_launcher(self, lang=lang)[1].help_pages()
            self.assertEqual([k for k, _t, _x in pages], ["update", "chooser", "changes", "check", "privacy", "program"])
            for _k, title, text in pages:
                self.assertTrue(title and len(text) > 200, (lang, title))
                self.assertNotIn("help.", title + text)
                self.assertNotIn("{", text)

    def test_the_privacy_paragraph_says_what_the_server_sees_and_what_it_does_not(self):
        en = dict((k, x) for k, _t, x in make_launcher(self)[1].help_pages())["privacy"]
        self.assertIn("which files you ask for", en)
        self.assertIn("never whose connection", en)
        self.assertIn("Slow mode", en)
        es = dict((k, x) for k, _t, x in make_launcher(self, lang="es")[1].help_pages())["privacy"]
        self.assertIn("qué archivos pide", es)
        self.assertIn("modo lento", es.lower())

    def test_the_check_topic_names_all_four_modes_and_the_limit(self):
        en = dict((k, x) for k, _t, x in make_launcher(self)[1].help_pages())["check"]
        for word in ("Quick", "Sample", "Full", "Continue", "cannot prove", "5%"):
            self.assertIn(word, en)

    def test_the_change_topic_names_the_three_screens(self):
        en = dict((k, x) for k, _t, x in make_launcher(self)[1].help_pages())["changes"]
        for word in ("New editions", "No longer offered", "Moved", "_Removed", "not erased", "Tick all"):
            self.assertIn(word, en)

    def test_the_drive_readme_carries_the_same_text(self):
        """Docs/drive-readme.md is the README that goes on the drive; it must not drift from the in-app Help."""
        with open(os.path.join(self.ROOT, "docs", "drive-readme.md"), encoding="utf-8") as f:
            doc = f.read()
        for lang in ("en", "es"):
            for _k, title, text in make_launcher(self, lang=lang)[1].help_pages():
                self.assertIn(title, doc, (lang, title))
                self.assertIn(text, doc, (lang, title))


# ---- strings ---------------------------------------------------------------------------------------------------------
class Strings(unittest.TestCase):
    PREFIXES = ("changes.", "check.mode.", "check.clean.", "check.notproven", "check.skipped", "help.",
                "import.done.updated", "import.done.refused", "import.done.kept", "import.done.deleted",
                "progress.check.files")

    def keys(self):
        return [k for k in strings.EN if k.startswith(self.PREFIXES)]

    def test_every_new_string_exists_in_both_languages(self):
        self.assertGreater(len(self.keys()), 50)
        for k in self.keys():
            self.assertIn(k, strings.ES)
            self.assertTrue(strings.ES[k].strip(), k)
            self.assertNotEqual(strings.ES[k], strings.EN[k], k)

    def test_spanish_labels_stay_short_enough_for_the_widgets(self):
        short = [k for k in strings.EN if k.startswith(("changes.col.", "help.topic.", "check.mode."))
                 and not k.endswith(".says")]
        short += ["changes.all", "changes.none", "changes.go", "changes.delete.yes", "changes.moved.show", "help.btn",
                  "changes.was"]
        for k in short:
            self.assertLessEqual(len(strings.ES[k]), 36, k)
            self.assertLessEqual(len(strings.ES[k]), len(strings.EN[k]) * 2 + 8, k)
        for k in ("changes.col.replace", "changes.col.delete", "changes.col.size", "changes.col.note"):       # column headings
            self.assertLessEqual(len(strings.ES[k]), 12, k)
        for k in self.keys():
            self.assertLessEqual(len(strings.ES[k]), int(len(strings.EN[k]) * 1.6) + 12, k)

    def test_the_old_wording_about_waiting_for_the_update_is_gone(self):
        for lang in strings.LANGS:
            for k in ("lib.status.kept", "lib.kept.title", "lib.kept.note"):
                low = strings.TABLES[lang][k].lower()
                for old in ("until the update finishes", "hasta terminar la actualización", "hasta que termine la actualización"):
                    self.assertNotIn(old, low, (lang, k))

    def test_the_statement_that_deleting_is_a_move_not_an_erase_is_in_every_deleting_string(self):
        for lang in strings.LANGS:
            tab = strings.TABLES[lang]
            for k in ("changes.removed.intro", "changes.delete.body", "help.text.changes", "help.text.update"):
                self.assertIn("_Removed", tab[k], (lang, k))


if __name__ == "__main__":
    unittest.main()
