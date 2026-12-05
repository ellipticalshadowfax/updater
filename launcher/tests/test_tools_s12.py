"""The operator-run measurement harness (tools/measure_modes.py) is kept out of builds and refuses unsafe
use. The harness itself is never run here; only its argument checks and counting are exercised."""
import importlib.util
import json
import os
import shutil
import tempfile
import unittest

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(_REPO, *rel.split("/")))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mm = load("measure_modes_s12", "tools/measure_modes.py")
cb = load("check_build_s12", "packaging/check_build.py")
ONION = "abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcd.onion"


class Harness(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)

    def args(self, **kw):
        a = ["--onion", ONION, "--tor", "/x/tor", "--auth-dir", self.d, "--data-dir", os.path.join(self.d, "t"),
             "--path", "/store/" + "0" * 64, "--size", "100", "--mode", "slow", "--out", os.path.join(self.d, "o.json"),
             "--confirm-test-onion"]
        for k, v in kw.items():
            a[a.index(k) + 1] = v
        return a

    def test_it_lives_outside_every_shipped_package(self):
        self.assertTrue(os.path.isfile(os.path.join(_REPO, "tools", "measure_modes.py")))
        for pkg in ("core", "launcher", "packaging"):
            self.assertFalse(os.path.exists(os.path.join(_REPO, pkg, "measure_modes.py")))
        with open(os.path.join(_REPO, "packaging", "launcher.spec"), encoding="utf-8") as f:
            self.assertNotIn("tools", f.read())

    def test_the_build_checker_refuses_a_build_that_contains_it(self):
        build = os.path.join(self.d, "b")
        os.makedirs(os.path.join(build, "tools"))
        with open(os.path.join(build, "Launcher.exe"), "wb") as f:
            f.write(b"MZ")
        self.assertEqual(cb.check(build, ["secretname"]), [])
        with open(os.path.join(build, "tools", "measure_modes.py"), "wb") as f:
            f.write(b"print(1)")
        problems = cb.check(build, ["secretname"])
        self.assertTrue(any("tools/measure_modes.py" in p for p in problems), problems)
        self.assertIn("tools", cb.BAD_DIRS)

    def test_a_missing_or_malformed_onion_is_refused_and_none_is_read_from_the_environment(self):
        os.environ["ONION"] = ONION
        self.addCleanup(os.environ.pop, "ONION", None)
        with self.assertRaises(SystemExit):
            mm.main([x for x in self.args() if x not in ("--onion", ONION)])
        for bad in ("", "example.com", ONION[:-1], ONION.replace(".onion", ".onio")):
            with self.assertRaises(mm.Refused):
                mm.check_args(bad, os.path.join(self.d, "o"), os.path.join(self.d, "t"))
        mm.check_args(ONION, os.path.join(self.d, "o"), os.path.join(self.d, "t"))

    def test_it_refuses_to_write_inside_a_drive_or_library(self):
        for marker in (".library", "trust.json", "online.json"):
            drive = os.path.join(self.d, "drive-" + marker.strip("."))
            os.makedirs(os.path.join(drive, "sub", "deeper"))
            if marker == ".library":
                os.makedirs(os.path.join(drive, marker))
            else:
                open(os.path.join(drive, marker), "w").close()
            for inner in (drive, os.path.join(drive, "sub", "deeper")):
                with self.assertRaises(mm.Refused, msg=(marker, inner)):
                    mm.check_args(ONION, os.path.join(inner, "out.json"), os.path.join(self.d, "t"))
                with self.assertRaises(mm.Refused):
                    mm.check_args(ONION, os.path.join(self.d, "out.json"), os.path.join(inner, "tor"))

    def test_main_refuses_before_doing_anything(self):
        called = []
        mm.run = lambda a: called.append(a)
        out = os.path.join(self.d, "o.json")
        self.assertEqual(mm.main([x for x in self.args() if x != "--confirm-test-onion"]), 2)
        self.assertEqual(mm.main(self.args(**{"--onion": "nope"})), 2)
        drive = os.path.join(self.d, "drive")
        os.makedirs(os.path.join(drive, ".library"))
        self.assertEqual(mm.main(self.args(**{"--out": os.path.join(drive, "o.json")})), 2)
        self.assertEqual((called, os.path.exists(out)), ([], False))

    def test_counts_and_the_row_hold_no_addresses_or_relay_data(self):
        events = [("STREAM", "NEW"), ("STREAM", "SUCCEEDED"), ("CIRC", "LAUNCHED"), ("CIRC", "BUILT"), ("CIRC", "BUILT"),
                  ("STREAM", "NEW"), ("STREAM", "CLOSED")]
        self.assertEqual(mm.count_events(events), (2, 2))
        row = mm.record("slow", "keepalive", 100, 100, 1.234, events, 12.5)
        self.assertEqual(sorted(row), ["bytes", "circuits_built", "connection", "file_bytes", "mode", "pi_cpu_percent",
                                       "seconds", "streams_opened"])
        self.assertNotIn("onion", json.dumps(row))


if __name__ == "__main__":
    unittest.main()
