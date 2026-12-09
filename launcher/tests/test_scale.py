"""The model at scale: one snapshot of the library shared by home / browse / free-up, a home screen that reads almost
nothing, a removal estimate computed once, and the batch remove behind apply_remove. A synthetic library (no pack)."""
import importlib.util
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from launcher import tree as treemod
from launcher.config import Config
from launcher.model import Launcher
from libsync import library, manifest, state

_p = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "core", "tests",
                  "synth.py")
_spec = importlib.util.spec_from_file_location("core_synth", _p)
synth = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(synth)


def make(test, **kw):
    base = tempfile.mkdtemp(prefix="scale-")
    test.addCleanup(shutil.rmtree, base, True)
    lib = os.path.join(base, "Library")
    info = synth.build(lib, **kw)
    L = Launcher(Config(app_dir=os.path.join(base, "app"), library=lib), free_bytes=10 ** 9)
    return lib, info, L


class Snapshot(unittest.TestCase):
    def test_home_browse_and_free_up_parse_the_manifest_once(self):
        lib, info, L = make(self, n_files=300, n_cols=10)
        with mock.patch.object(manifest, "parse_manifest", wraps=manifest.parse_manifest) as parse:
            self.assertTrue(L.browse().ok)
            self.assertTrue(L.free_up_suggestions().ok)
            self.assertTrue(L.status().ok)
            L.set_language("es")                                    # a language toggle re-reads nothing
            self.assertTrue(L.browse().ok)
        self.assertEqual(parse.call_count, 1)

    def test_snapshot_is_language_aware_for_the_kept_group_title_only(self):
        lib, info, L = make(self, n_files=30, n_cols=3)
        st = state.load_state(lib)
        man = library._local_manifest(lib)
        gone = man["files"][0]["path"]
        man["files"] = [e for e in man["files"] if e["path"] != gone]      # dropped from the list, still on the drive
        import json
        from libsync.util import canonical
        with open(os.path.join(lib, ".library", "manifest.json"), "wb") as f:
            f.write(canonical(man))
        en = L.status().value[treemod.KEPT_ID]["title"]
        L.set_language("es")
        es = L.status().value[treemod.KEPT_ID]["title"]
        self.assertNotEqual(en, es)
        self.assertEqual([f["path"] for f in L.status().value[treemod.KEPT_ID]["files"]], [gone])

    def test_it_follows_a_change_to_the_records(self):
        lib, info, L = make(self, n_files=60, n_cols=3)
        before = L.status().value["col-000"]["have_bytes"]
        self.assertGreater(before, 0)
        self.assertTrue(L.apply_remove(treemod.plan_remove(L.browse().value[:1])).ok)
        self.assertEqual(L.status().value["col-000"]["have_bytes"], 0)      # apply_remove invalidated it
        library.restore_collection(lib, "col-000")                          # changed behind the model's back
        self.assertEqual(L.status().value["col-000"]["removed_bytes"], 0)

    def test_invalidate_sees_a_file_deleted_outside(self):
        lib, info, L = make(self, n_files=30, n_cols=3)
        have = L.status().value["col-001"]["have_bytes"]
        os.remove(os.path.join(lib, *info["paths"]["col-001"][0].split("/")))
        L.invalidate()
        self.assertLess(L.status().value["col-001"]["have_bytes"], have)

    def test_home_info_does_not_read_the_library(self):
        lib, info, L = make(self, n_files=300, n_cols=10)
        with mock.patch.object(Launcher, "_status_raw", side_effect=AssertionError("home read the status")), \
                mock.patch.object(manifest, "parse_manifest", side_effect=AssertionError("home parsed")), \
                mock.patch.object(state, "load_state", side_effect=AssertionError("home loaded state")):
            r = L.home_info()
        self.assertTrue(r.ok, r.error)
        self.assertTrue(r.value["has_library"])
        self.assertIn("free", r.value["free_text"].lower())

    def test_home_info_without_a_library(self):
        base = tempfile.mkdtemp(prefix="scale-")
        self.addCleanup(shutil.rmtree, base, True)
        L = Launcher(Config(app_dir=base, library=os.path.join(base, "none")), free_bytes=10 ** 9)
        self.assertFalse(L.home_info().value["has_library"])


class Estimate(unittest.TestCase):
    def test_confirm_texts_do_not_recompute_the_estimate(self):
        lib, info, L = make(self, n_files=300, n_cols=10)
        roots = L.browse().value
        with mock.patch.object(library, "estimate_freed", wraps=library.estimate_freed) as est:
            plan = L.plan_remove(roots[:3])
            self.assertEqual(est.call_count, 1)
            t1 = L.confirm_remove_text(plan)
            t2 = L.confirm_remove_text(plan)
        self.assertEqual(est.call_count, 1)
        self.assertEqual(t1, t2)
        self.assertIn(L.t.size(plan.bytes), t1[1])

    def test_confirm_for_a_plan_made_by_the_tree_computes_once(self):
        lib, info, L = make(self, n_files=60, n_cols=3)
        plan = treemod.plan_remove(L.browse().value[:2])
        with mock.patch.object(library, "estimate_freed", wraps=library.estimate_freed) as est:
            L.confirm_remove_text(plan)
            L.confirm_remove_text(plan)
        self.assertEqual(est.call_count, 1)

    def test_apply_remove_is_one_batch_and_reports_progress(self):
        lib, info, L = make(self, n_files=300, n_cols=10)
        plan = L.plan_remove(L.browse().value[:5])
        seen = []
        with mock.patch.object(state, "save_state", wraps=state.save_state) as save:
            r = L.apply_remove(plan, progress=lambda f, text: seen.append((f, text)))
        self.assertTrue(r.ok, r.error)
        self.assertEqual(save.call_count, 1)
        self.assertEqual(r.value, plan.bytes)
        self.assertTrue(seen and all(isinstance(text, str) and text for _f, text in seen))
        self.assertNotEqual(seen[-1][1], L.t("common.working"))             # the phase has its own words

    def test_the_remove_phase_has_words_in_both_languages(self):
        _lib, _info, L = make(self, n_files=30, n_cols=3)
        texts = []
        for lang in ("en", "es"):
            L.set_language(lang)
            frac, text = L.progress_view("remove", 3, 10)
            self.assertEqual(frac, 0.3)
            self.assertNotEqual(text, "progress.remove")
            self.assertNotEqual(text, L.t("common.working"))
            texts.append(text)
        self.assertNotEqual(texts[0], texts[1])


class SlowEstimate(unittest.TestCase):
    """The slow-mode line in the preview: honest at large sizes (days and hours; a warning past a day)."""

    class Plan(object):
        def __init__(self):
            self.view = type("V", (), {"lines": []})()
            self.can_choose_mode = False
            self.mode = ""
            self.slow_text = self.slow_warning = ""

    def plan(self, rate, size, lang="en", speed=float("inf")):
        base = tempfile.mkdtemp(prefix="scale-")
        self.addCleanup(shutil.rmtree, base, True)

        class F(object):
            slow_capable = True
            default_mode = "fast"

            def slow_rate(self):
                return rate

            def transfer_rate(self):
                return speed                    # inf: the transfer takes no time, only the pauses count
        L = Launcher(Config(app_dir=base, library=os.path.join(base, "L")), lang=lang, fetcher=F())
        plan = self.Plan()
        L._offer_modes(plan, type("P", (), {"missing_bytes": size})())
        return plan

    def test_duration_text(self):
        from launcher.model import duration_text
        self.assertEqual(duration_text(30), "1 min")
        self.assertEqual(duration_text(3 * 3600 + 5 * 60), "3 h 05 min")
        self.assertEqual(duration_text(23 * 3600 + 59 * 60), "23 h 59 min")
        self.assertEqual(duration_text(24 * 3600), "1 d 0 h")
        self.assertEqual(duration_text(25 * 3600 + 20 * 60), "1 d 1 h")
        self.assertEqual(duration_text(5 * 86400 + 7 * 3600), "5 d 7 h")

    def test_a_short_estimate_has_no_warning(self):
        p = self.plan(rate=1000, size=1000 * 3600)                           # one hour
        self.assertIn("1 h 00 min", p.slow_text)
        self.assertEqual(p.slow_warning, "")
        self.assertEqual(len(p.view.lines), 1)

    def test_more_than_a_day_shows_days_and_one_warning_line_in_both_languages(self):
        for lang, word in (("en", "more than a day"), ("es", "más de un día")):
            p = self.plan(rate=3.2 * 2 ** 20, size=300 * 10 ** 9, lang=lang)      # 300 GB at the 3.2 MiB/s preset: ~1 d 2 h
            self.assertIn(" d ", p.slow_text)
            self.assertIn(word, p.slow_warning)
            self.assertEqual(p.view.lines, [p.slow_text, p.slow_warning])
        self.assertNotEqual(self.plan(1, 10 ** 9, "en").slow_warning, self.plan(1, 10 ** 9, "es").slow_warning)

    def test_exactly_a_day_is_not_over_a_day(self):
        self.assertEqual(self.plan(rate=100, size=100 * 86400).slow_warning, "")

    def test_the_estimate_is_the_pauses_plus_the_transfer(self):
        p = self.plan(rate=1000, size=1000 * 3600, speed=1000)               # an hour of pauses and an hour of transfer
        self.assertIn("2 h 00 min", p.slow_text)
        self.assertIn("roughly", p.slow_text)
        p = self.plan(rate=1000, size=1000 * 3600, speed=500)                # a slower transfer: three hours in all
        self.assertIn("3 h 00 min", p.slow_text)

    def test_a_fetcher_that_cannot_say_gets_the_floor_rate(self):
        from fetch.downloader import FLOOR_RATE
        base = tempfile.mkdtemp(prefix="scale-")
        self.addCleanup(shutil.rmtree, base, True)

        class F(object):
            slow_capable = True
            default_mode = "fast"

            def slow_rate(self):
                return 10 ** 12
        L = Launcher(Config(app_dir=base, library=os.path.join(base, "L")), fetcher=F())
        plan = self.Plan()
        L._offer_modes(plan, type("P", (), {"missing_bytes": FLOOR_RATE * 7200})())
        self.assertIn("2 h 00 min", plan.slow_text)

    def test_the_wording_is_an_estimate_in_both_languages(self):
        en = self.plan(rate=1000, size=10 ** 6, lang="en").slow_text
        es = self.plan(rate=1000, size=10 ** 6, lang="es").slow_text
        self.assertIn("roughly", en)
        self.assertIn("estimate", en)
        self.assertIn("aproximadamente", es)
        self.assertIn("estimación", es)

    def test_the_transfer_time_alone_can_push_it_over_a_day_in_both_languages(self):
        for lang, word in (("en", "more than a day"), ("es", "más de un día")):
            p = self.plan(rate=10 ** 12, size=1000 * 90000, speed=1000, lang=lang)    # 25 h of transfer, no pause to speak of
            self.assertIn("1 d 1 h", p.slow_text)
            self.assertIn(word, p.slow_warning)
        self.assertEqual(self.plan(rate=10 ** 12, size=1000 * 86000, speed=1000).slow_warning, "")   # 23 h 53 min


class Deferred(unittest.TestCase):
    def test_the_deferred_list_names_some_and_counts_the_rest(self):
        from launcher.model import DEFERRED_SHOWN, ImportView
        from launcher.strings import Translator
        r = type("R", (), dict(added=0, moved=0, retired=0, missing=[], skipped_removed=0, damaged=[],
                               deferred=["set-%03d" % i for i in range(150)], adopted_manifest=True, summary=None,
                               report_written=False))()
        for lang, tail in (("en", "... and 130 more"), ("es", "... y 130 más")):
            line = [x for x in ImportView(r, Translator(lang)).lines if "set-000" in x][0]
            self.assertTrue(line.endswith(tail), line)
            self.assertEqual(line.count("set-"), DEFERRED_SHOWN)
        r.deferred = ["b", "a"]
        self.assertTrue([x for x in ImportView(r, Translator("en")).lines if "a, b" in x])      # a short list is whole


class Timing(unittest.TestCase):
    def test_ten_thousand_files_one_hundred_collections(self):
        lib, info, L = make(self, n_files=10000, n_cols=100)
        t = time.time()
        L.home_info()
        t_home = time.time() - t
        self.assertLess(t_home, 0.1, "home_info %.3fs" % t_home)
        L.browse()                                                          # builds the snapshot
        t = time.time()
        L.browse()
        L.free_up_suggestions()
        t_again = time.time() - t
        self.assertLess(t_again, 1.5, "second browse + suggestions %.3fs" % t_again)
        t = time.time()
        plan = L.plan_remove(L.browse().value)
        L.confirm_remove_text(plan)
        t_plan = time.time() - t
        self.assertLess(t_plan, 2.0, "plan + confirm for 100 collections %.3fs" % t_plan)
        t = time.time()
        r = L.apply_remove(plan)
        t_rm = time.time() - t
        self.assertTrue(r.ok, r.error)
        self.assertLess(t_rm, 6.0, "apply_remove of 100 collections %.3fs (target < 2 s)" % t_rm)


if __name__ == "__main__":
    unittest.main()
