"""Launcher side of the supersedes feature (plan SESSION 7): the Updates row note for a replacement, the done screen's
replaced line and report button, the language passed to both import_pack calls, and the strings in both languages.
No Tk here; the screens are built from the view objects the tests can reach."""
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

from launcher import model, strings
from launcher.changes_view import ChangeList
from launcher.model import ImportView
from launcher.strings import Translator
from launcher.tests.support import make_launcher
from libsync import changes as changesmod
from libsync import report

T = Translator("en")
ES = Translator("es")


def replacing_item(olds=("Lib/A/x.pdf",), path="Lib/Author/X.pdf"):
    return {"path": path, "title": "X.pdf", "type": "pdf", "col": "c", "col_title": "Things", "size": 20,
            "old_size": 10, "replaces": list(olds)}


class FakeResult(object):
    """The attributes ImportView reads from an ImportResult, with a real Summary built from a plan-shaped object."""
    added, moved, retired, skipped_removed = 0, 0, 0, 0
    missing, damaged, deferred = [], [], []
    adopted_manifest = True

    def __init__(self, plan=None):
        if plan is None:
            plan = types.SimpleNamespace(moves=[], updated=[], refused=[], kept=[], deleted=[], replaced=[], retire=[])
        self.summary = changesmod.Summary(plan)


def replaced_plan():
    old, new = "Lib/A/x.pdf", "Lib/Author/X.pdf"
    return types.SimpleNamespace(moves=[], updated=[], refused=[], kept=[], deleted=[],
                                 replaced=[(old, new, 10)], retire=[(old, 10)])


# ---- the Updates row ----------------------------------------------------------------------------------------------
class UpdatesRow(unittest.TestCase):
    def test_updates_row_names_old_file(self):
        item = replacing_item()
        cl = ChangeList("updates", [item], T, ticked=True)
        name, where, size, note, on = cl.row(item)
        self.assertEqual(name, "X.pdf")
        self.assertEqual(where, "Lib/Author")
        self.assertIn("x.pdf", note)
        self.assertEqual(note, "Replaces: x.pdf")
        self.assertTrue(on, "a replacement starts ticked (C3)")

    def test_two_old_files_are_both_named_once_each(self):
        item = replacing_item(olds=("Lib/B/y.pdf", "Lib/B2/y.pdf"), path="Lib/Author/Y.pdf")
        cl = ChangeList("updates", [item], T, ticked=True)
        self.assertEqual(cl.row(item)[3], "Replaces: y.pdf")

    def test_spanish_row_note(self):
        item = replacing_item()
        cl = ChangeList("updates", [item], ES, ticked=True)
        self.assertEqual(cl.row(item)[3], "Reemplaza a: x.pdf")

    def test_plain_update_keeps_the_was_note(self):
        item = {"path": "Lib/B/plain.pdf", "title": "plain.pdf", "col": "c", "col_title": "Things", "size": 20,
                "old_size": 10}
        cl = ChangeList("updates", [item], T, ticked=True)
        self.assertEqual(cl.row(item)[3], "was 10 bytes")


# ---- the done screen -------------------------------------------------------------------------------------------------
class DoneScreen(unittest.TestCase):
    def test_done_view_counts_replaced(self):
        view = ImportView(FakeResult(replaced_plan()), T)
        self.assertIn("Replaced by a new layout or edition: 1", view.lines)
        self.assertEqual(view.summary.counts()["replaced"], 1)

    def test_replaced_line_only_when_there_is_one(self):
        view = ImportView(FakeResult(), T)
        self.assertFalse(any(line.startswith("Replaced by a new layout") for line in view.lines))

    def test_retired_line_excludes_replaced(self):
        view = ImportView(FakeResult(replaced_plan()), T)
        self.assertEqual(len(view.summary.retired), 0)
        self.assertFalse(any(line.startswith("Set aside to make room") for line in view.lines))

    def test_replaced_line_in_spanish(self):
        view = ImportView(FakeResult(replaced_plan()), ES)
        self.assertIn("Reemplazados por otra distribución o edición nueva: 1", view.lines)


class ReportPath(unittest.TestCase):
    def setUp(self):
        self.lib = tempfile.mkdtemp(prefix="s15-lib-")
        self.addCleanup(shutil.rmtree, self.lib, True)

    def test_report_path_exposed_when_the_file_exists(self):
        path = os.path.join(self.lib, "_Removed", report.REPORT_NAME)
        self.assertEqual(report.REPORT_NAME, "WHAT CHANGED.txt")
        self.assertIsNone(ImportView(FakeResult(replaced_plan()), T, lib=self.lib).report_path)
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            f.write("=== report\n")
        res = FakeResult(replaced_plan())
        res.report_written = True
        view = ImportView(res, T, lib=self.lib)
        self.assertEqual(view.report_path, path)
        self.assertIn(T("report.where"), view.lines)

    def test_old_report_hidden_when_this_import_wrote_none(self):
        path = os.path.join(self.lib, "_Removed", report.REPORT_NAME)
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            f.write("=== an earlier update\n")
        view = ImportView(FakeResult(replaced_plan()), T, lib=self.lib)   # report_written is False
        self.assertIsNone(view.report_path)
        self.assertNotIn(T("report.where"), view.lines)

    def test_report_text_reads_the_file_and_is_empty_when_missing(self):
        _env, L = make_launcher(self, lib=self.lib)
        path = os.path.join(self.lib, "_Removed", report.REPORT_NAME)
        self.assertEqual(L.report_text(path), "")
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            f.write("=== 2026-12-05 10:00 UTC\n\nReplaced: A/x.pdf -> B/X.pdf\n")
        self.assertIn("Replaced: A/x.pdf", L.report_text(path))

    def test_report_path_none_without_lib_or_file(self):
        self.assertIsNone(ImportView(FakeResult(), T).report_path)
        self.assertIsNone(ImportView(FakeResult(), T, lib=self.lib).report_path)


# ---- the language reaches both import_pack calls -----------------------------------------------------------------
class LanguageReachesImport(unittest.TestCase):
    def setUp(self):
        self.seen = []

        def fake(*a, **kw):
            self.seen.append(kw)
            return FakeResult(replaced_plan())
        self.patch = mock.patch.object(model.importer, "import_pack", side_effect=fake)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_run_import_passes_the_launcher_language(self):
        _env, L = make_launcher(self, lang="es")
        r = L.run_import("/nonexistent/pack")
        self.assertTrue(r.ok, r.error)
        self.assertEqual(self.seen[-1]["lang"], "es")
        self.assertIsNone(r.value.report_path)

    def test_online_apply_passes_the_launcher_language(self):
        _env, L = make_launcher(self, lang="es")
        pack = tempfile.mkdtemp(prefix="s15-pack-")
        self.addCleanup(shutil.rmtree, pack, True)
        plan = types.SimpleNamespace(pack_dir=pack, wanted_hint=[], mode=None)

        class Fetcher(object):
            def fetch_files(self, *a, **kw):
                return None
        L.fetcher = Fetcher()
        r = L.online_apply(plan)
        self.assertTrue(r.ok, r.error)
        self.assertEqual(self.seen[-1]["lang"], "es")

    def test_english_is_the_default(self):
        _env, L = make_launcher(self)
        L.run_import("/nonexistent/pack")
        self.assertEqual(self.seen[-1]["lang"], "en")


# ---- strings -----------------------------------------------------------------------------------------------------------
class NewStrings(unittest.TestCase):
    KEYS = ("changes.replaces", "import.done.replaced", "report.show", "report.where")

    def test_every_new_key_exists_in_both_languages_and_differs(self):
        for k in self.KEYS:
            self.assertIn(k, strings.EN, k)
            self.assertIn(k, strings.ES, k)
            self.assertTrue(strings.ES[k].strip(), k)
            self.assertNotEqual(strings.ES[k], strings.EN[k], k)

    def test_placeholders_match(self):
        self.assertIn("{old}", strings.EN["changes.replaces"])
        self.assertIn("{old}", strings.ES["changes.replaces"])
        self.assertIn("{n}", strings.EN["import.done.replaced"])
        self.assertIn("{n}", strings.ES["import.done.replaced"])

    def test_button_label(self):
        self.assertEqual(T("report.show"), "Open the report")
        self.assertEqual(ES("report.show"), "Ver el informe")


if __name__ == "__main__":
    unittest.main()
