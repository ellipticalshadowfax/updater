import errno
import unittest

from launcher import errors_map as EM
from launcher import strings
from launcher.config import Config, detect_language
from libsync import errors as E
import string
import os
import inspect


def fields(s):
    return sorted(f for _, f, _, _ in string.Formatter().parse(s) if f)


class Strings(unittest.TestCase):
    def test_same_keys_and_placeholders(self):
        self.assertEqual(sorted(strings.EN), sorted(strings.ES))
        for k in strings.EN:
            self.assertEqual(fields(strings.EN[k]), fields(strings.ES[k]), k)
            self.assertTrue(strings.ES[k].strip(), k)

    def test_no_jargon(self):
        bad = ("manifest", "hash", "signature", "tombstone", "sha", "ed25519", "delegat", "json", "serial",
               "atomic", "stderr", "exception")
        for lang in strings.LANGS:
            for k, v in strings.TABLES[lang].items():
                if k.startswith("lib.status") or k == "lib.atomic_note":
                    pass
                low = v.lower()
                for b in bad:
                    self.assertNotIn(b, low, (lang, k))

    def test_size_formatting(self):
        en, es = strings.Translator("en"), strings.Translator("es")
        self.assertEqual(en.size(1500000000), "1.5 GB")
        self.assertEqual(es.size(1500000000), "1,5 GB")
        self.assertEqual(en.size(5000), "5 KB")
        self.assertEqual(en.size(20 * 10 ** 6), "20 MB")
        self.assertEqual(en.size(12), "12 bytes")

    def test_fallback_to_english_then_key(self):
        t = strings.Translator("xx")
        self.assertEqual(t.lang, "en")
        self.assertEqual(t("nonexistent.key"), "nonexistent.key")


class Errors(unittest.TestCase):
    def all_libsync_classes(self):
        return [c for _n, c in inspect.getmembers(E, inspect.isclass) if issubclass(c, E.LibsyncError)]

    def test_every_libsync_class_has_a_friendly_message_in_both_languages(self):
        samples = {E.InsufficientSpace: E.InsufficientSpace(5 * 10 ** 9, 10 ** 9, 16 << 20)}
        for lang in strings.LANGS:
            t = strings.Translator(lang)
            for cls in self.all_libsync_classes():
                exc = samples.get(cls) or cls("raw internal detail /secret/path")
                v = EM.describe_error(exc, t)
                self.assertTrue(v.title and v.body and v.icon, cls)
                self.assertNotIn("secret", v.title + v.body + v.hint, cls)
                self.assertNotIn("Traceback", v.body)
                if cls is not E.LibsyncError:
                    self.assertNotEqual(v.key, "default", cls)      # no libsync class falls to the generic text

    def test_space_error_offers_free_up(self):
        v = EM.describe_error(E.InsufficientSpace(5 * 10 ** 9, 10 ** 9, 0), strings.Translator("en"))
        self.assertTrue(v.free_up)
        self.assertEqual(v.shortfall, 4 * 10 ** 9)
        self.assertIn("5.0 GB", v.body)

    def test_os_errors(self):
        t = strings.Translator("en")
        self.assertEqual(EM.describe_error(OSError(errno.ENOSPC, "x"), t).key, "disk_full")
        self.assertEqual(EM.describe_error(PermissionError(13, "x"), t).key, "denied")
        self.assertEqual(EM.describe_error(FileNotFoundError(2, "x"), t).key, "drive")
        self.assertEqual(EM.describe_error(ValueError("boom"), t).key, "default")
        self.assertEqual(EM.describe_error(EM.FetchFailed("x"), t).key, "offline")
        self.assertEqual(EM.describe_error(EM.SetupProblem("x"), t).key, "setup")

    def test_every_error_stem_has_all_strings(self):
        for stem in EM.all_known_stems():
            for part in ("title", "body"):
                self.assertIn("err.%s.%s" % (stem, part), strings.EN)


class Layout(unittest.TestCase):
    def test_portable_layout(self):
        c = Config(app_dir="/x/drive")
        self.assertEqual(c.library, os.path.abspath("/x/drive/Library"))
        self.assertEqual(c.trust_path, os.path.abspath("/x/drive/trust.json"))
        self.assertTrue(c.fetch_dir.startswith(c.library))

    def test_language_detection(self):
        self.assertEqual(detect_language({"LANG": "es_MX.UTF-8"}), "es")
        self.assertEqual(detect_language({"LANG": "en_US.UTF-8"}), "en")
        self.assertEqual(detect_language({"LC_ALL": "es_ES", "LANG": "en_US"}), "es")


if __name__ == "__main__":
    unittest.main()
