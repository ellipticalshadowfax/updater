"""PreviewView with a copy-on-import drive: the shortfall counts the second copy and the preview says so."""
import unittest
from types import SimpleNamespace

from launcher.model import PreviewView
from launcher.strings import Translator


def _pv(free):
    return SimpleNamespace(need_bytes=0, free_bytes=free, missing_bytes=100, shortfall=0, moved=0, reserve=10,
                           fits_with_download=free >= 110, fits=True)


class CopyTwice(unittest.TestCase):
    def test_no_extra_changes_nothing(self):
        v = PreviewView(_pv(150), Translator("en"), online=True)
        self.assertTrue(v.fits)
        self.assertEqual(v.shortfall, 0)
        self.assertFalse([x for x in v.lines if "link" in x])

    def test_extra_copy_makes_it_not_fit_and_says_why(self):
        for lang in ("en", "es"):
            v = PreviewView(_pv(150), Translator(lang), online=True, extra_bytes=100)
            self.assertFalse(v.fits)
            self.assertEqual(v.shortfall, 60)                 # 100 + 100 + 10 - 150
            self.assertTrue(any("{" not in x and x.strip() for x in v.lines))

    def test_extra_copy_that_still_fits(self):
        v = PreviewView(_pv(500), Translator("en"), online=True, extra_bytes=100)
        self.assertTrue(v.fits)
        self.assertEqual(v.shortfall, 0)


if __name__ == "__main__":
    unittest.main()
