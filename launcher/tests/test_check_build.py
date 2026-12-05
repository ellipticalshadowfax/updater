"""Packaging/check_build.py: finds identifiers and unexpected files in a built folder."""
import importlib.util
import os
import shutil
import tempfile
import unittest
import zipfile
import zlib

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_spec = importlib.util.spec_from_file_location("check_build", os.path.join(_REPO, "packaging", "check_build.py"))
cb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cb)


class CheckBuild(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.put("Launcher.exe", b"MZ plain program bytes")

    def put(self, rel, data):
        path = os.path.join(self.d, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)

    def run_check(self):
        return cb.check(self.d, ["secretname"])

    def test_clean_build(self):
        self.assertEqual(self.run_check(), [])

    def test_plain_utf16_and_mixed_case(self):
        for data in (b"xx SecretName yy", u"secretname".encode("utf-16-le")):
            self.put("_internal/a.dll", data)
            self.assertEqual(len(self.run_check()), 1, data)

    def test_inside_zlib_stream_and_zip(self):
        self.put("_internal/a.pyz", b"junk" + zlib.compress(b"path secretname here") + b"junk")
        self.assertEqual(len(self.run_check()), 1)
        os.remove(os.path.join(self.d, "_internal", "a.pyz"))
        with zipfile.ZipFile(os.path.join(self.d, "_internal", "base.zip"), "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("m.pyc", b"secretname")
        self.assertEqual(len(self.run_check()), 1)

    def test_name_in_a_file_name(self):
        self.put("_internal/secretname.txt", b"")
        self.assertEqual(len(self.run_check()), 1)

    def test_unexpected_files(self):
        for rel in ("root.key", "trust.json", "online.json", "debug.log", "ClientAuth/x.auth_private",
                    "_internal/fetch_tests/t.pyc", "NOTES.md", ".git/config"):
            self.put(rel, b"")
            self.assertTrue(self.run_check(), rel)
            os.remove(os.path.join(self.d, *rel.split("/")))

    def test_missing_exe_and_missing_folder(self):
        os.remove(os.path.join(self.d, "Launcher.exe"))
        self.assertTrue(self.run_check())
        self.assertTrue(cb.check(os.path.join(self.d, "nope"), []))

    def test_default_identifiers_cover_this_machine(self):
        ids = cb.default_identifiers()
        self.assertIn(os.path.expanduser("~").lower(), [i.lower() for i in ids])
        self.assertTrue(all(len(i) >= 3 for i in ids))


if __name__ == "__main__":
    unittest.main()
