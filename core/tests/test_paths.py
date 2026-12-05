import unittest

from tests import helpers  # noqa: F401  (sets sys.path)
from libsync import paths
from libsync.errors import UnsafePath

GOOD = [
    "Books/History/rome.txt", "a.txt", "Libros/Historia/\u00d1and\u00fa.pdf",
    "Video/480p/intro (1).mp4", "x/y/z.tar.gz", "dir/file name with spaces.txt",
    "\u65e5\u672c\u8a9e/\u672c.txt", "a/.hidden", "COM/readme.txt", "console/x", "nul-device.txt",
]

BAD = {
    "empty": "", "dot": ".", "dotdot": "a/../b", "leading dotdot": "../a",
    "absolute": "/etc/passwd", "drive": "C:/x", "drive relative": "C:x", "unc": "//server/share/x",
    "backslash": "a\\b", "backslash unc": "\\\\server\\share", "empty component": "a//b",
    "trailing slash": "a/b/", "ads": "a/b.txt:stream", "colon dir": "a:b/c",
    "CON": "CON", "con ext": "a/con.txt", "NUL": "NUL", "reserved dir": "x/AUX/y.txt",
    "COM1": "COM1.log", "lpt9": "lpt9", "superscript com": "COM\u00b9",
    "trailing dot": "a/b.", "trailing space": "a/b ", "dir trailing dot": "a./b",
    "dir trailing space": "a /b", "ellipsis": "a/...",
    "star": "a/b*c", "question": "a/b?c", "quote": 'a/"b"', "lt": "a/<b>", "pipe": "a/b|c",
    "control": "a/b\x01", "nul byte": "a\x00b", "del": "a\x7fb", "c1 control": "a\x85b",
    "rlo spoof": "a/\u202etxt.exe", "zero width": "a/\u200bb", "lone surrogate": "a/\ud800",
    "meta dir": ".library/state.json", "meta upper": ".LIBRARY/x", "meta prefix": ".library2/x",
    "removed dir": "_Removed/x", "removed lower": "_removed/x",
    "yours": "a/b.yours", "yours upper": "a/b.YOURS",
    "component too long": "a/" + "x" * 256,
    "path too long": "/".join(["d" * 50] * 5),
    "int": 5, "none": None, "bytes": b"a/b",
}


class ValidatePath(unittest.TestCase):
    def test_good_paths_pass_unchanged(self):
        for p in GOOD:
            with self.subTest(p=p):
                self.assertEqual(paths.validate_rel(p), p)

    def test_bad_paths_rejected(self):
        for name, p in sorted(BAD.items()):
            with self.subTest(name):
                with self.assertRaises(UnsafePath):
                    paths.validate_rel(p)

    def test_max_length_boundary(self):
        ok = "d" * (paths.MAX_REL_PATH - 2) + "/x"
        self.assertEqual(paths.validate_rel(ok), ok)
        with self.assertRaises(UnsafePath):
            paths.validate_rel("d" * (paths.MAX_REL_PATH - 1) + "/x")


class Collisions(unittest.TestCase):
    def test_distinct_names_ok(self):
        paths.validate_paths(["A/b.txt", "a/c.txt", "a/b2.txt"])

    def test_case_collision(self):
        with self.assertRaises(UnsafePath):
            paths.validate_paths(["a/B.txt", "a/b.txt"])

    def test_case_collision_in_directories(self):
        with self.assertRaises(UnsafePath):
            paths.validate_paths(["Books", "books/x"])

    def test_file_vs_directory(self):
        with self.assertRaises(UnsafePath):
            paths.validate_paths(["a/b", "a/b/c"])

    def test_duplicate(self):
        with self.assertRaises(UnsafePath):
            paths.validate_paths(["a", "a"])

    def test_unicode_fold(self):
        with self.assertRaises(UnsafePath):
            paths.validate_paths(["Stra\u00dfe.txt", "STRASSE.txt"])

    def test_bad_path_in_list(self):
        with self.assertRaises(UnsafePath):
            paths.validate_paths(["ok.txt", "bad/../x"])


class FitsRoot(unittest.TestCase):
    def test_short_root_fits(self):
        paths.check_fits("C:\\Library", "a/b.txt")

    def test_long_root_does_not_fit(self):
        with self.assertRaises(UnsafePath):
            paths.check_fits("x" * 100, "d" * (paths.MAX_REL_PATH - 2) + "/x")

    def test_moderate_root_fits(self):
        paths.check_fits("x" * 30, "d" * (paths.MAX_REL_PATH - 2) + "/x")


if __name__ == "__main__":
    unittest.main()
