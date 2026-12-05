"""Packaging/build.py: choosing a build by name (modern or py38) and refusing the wrong interpreter."""
import importlib.util
import os
import unittest

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_spec = importlib.util.spec_from_file_location("build_script", os.path.join(_REPO, "packaging", "build.py"))
bs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bs)


class BuildSelect(unittest.TestCase):
    def test_two_builds_with_own_pin_files(self):
        self.assertEqual(sorted(bs.BUILDS), ["modern", "py38"])
        for name in bs.BUILDS:
            pins = bs.pin_file(name)
            self.assertTrue(os.path.isfile(pins), pins)
            self.assertIn(name, os.path.basename(pins))
        self.assertNotEqual(bs.pin_file("modern"), bs.pin_file("py38"))

    def test_old_single_pin_file_is_gone(self):
        self.assertFalse(os.path.exists(os.path.join(_REPO, "packaging", "requirements-build.txt")))

    def test_py38_needs_exactly_3_8(self):
        self.assertIsNone(bs.interpreter_problem("py38", (3, 8)))
        self.assertTrue(bs.interpreter_problem("py38", (3, 12)))
        self.assertTrue(bs.interpreter_problem("py38", (3, 7)))

    def test_modern_refuses_3_8_and_older(self):
        self.assertIsNone(bs.interpreter_problem("modern", (3, 12)))
        self.assertTrue(bs.interpreter_problem("modern", (3, 8)))

    def test_unknown_name_is_refused(self):
        self.assertEqual(bs.main(["nonsense"]), 2)
        self.assertEqual(bs.main([]), 2)

    def test_each_build_has_its_own_output_folder(self):
        self.assertNotEqual(bs.output_dir("modern"), bs.output_dir("py38"))

    def test_pins_are_exact(self):
        for name in bs.BUILDS:
            with open(bs.pin_file(name)) as f:
                lines = [l.strip() for l in f if l.strip() and not l.startswith("#")]
            self.assertTrue(lines)
            for l in lines:
                self.assertIn("==", l)
            names = [l.split("==")[0].lower() for l in lines]
            for need in ("pyinstaller", "pynacl", "stem"):
                self.assertIn(need, names)


if __name__ == "__main__":
    unittest.main()
