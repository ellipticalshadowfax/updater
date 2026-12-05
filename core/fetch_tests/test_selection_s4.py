import os
import unittest

from tests.helpers import ALL_PATHS, ATLAS, ATLAS1, AUDIO, TALK, content_files
from libsync import selection, state
from .base import Base


class FetcherSelection(Base, unittest.TestCase):
    """The downloader asks for the selected files only (a selection from the chooser, or the one on the drive)."""

    def setUp(self):
        self.setup_world()

    def test_explicit_selection_downloads_and_records_only_that(self):
        sel = selection.Selection([AUDIO], [])
        res = self.fetcher(selection=sel).run()
        self.assertEqual(res.status, "imported")
        self.assertEqual(sorted(k for k in content_files(self.lib) if not k.endswith("/")), [TALK])
        self.assertEqual(len(self.store_requests()), 1)
        self.assertEqual(selection.load_selection(self.lib), sel)

    def test_recorded_selection_is_used_when_none_is_passed(self):
        selection.save_selection(self.lib, selection.Selection([ATLAS], []))
        self.assertEqual(self.fetcher().run().status, "imported")
        self.assertEqual(sorted(p for p in content_files(self.lib) if not p.endswith("/")),
                         sorted(p for p in ALL_PATHS if p.startswith("Data/")))

    def test_no_selection_downloads_everything_as_before(self):
        self.assertEqual(self.fetcher().run().status, "imported")
        self.assertEqual(len(state.load_state(self.lib)["have"]), len(ALL_PATHS))
        self.assertIsNone(selection.load_selection(self.lib))
