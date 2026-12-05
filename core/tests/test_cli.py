import contextlib
import io
import json
import os
import unittest

from tests.helpers import Env, SAMPLES, ROME, LESSON, ALL_PATHS, tamper, read
from libsync import cli, state


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class EndToEnd(unittest.TestCase):
    def test_publisher_to_recipient_to_friend(self):
        env = Env(self)
        k = lambda n: env.path("cli-keys", n)
        keys = {}
        for n in ("root", "backup", "signing"):
            code, out, _ = run("keygen", k(n))
            self.assertEqual(code, 0)
            keys[n] = out.split()[-1]
            self.assertRegex(keys[n], "^[0-9a-f]{64}$")
        trust = env.path("trust.json")
        self.assertEqual(run("trust", "--root", keys["root"], "--backup-root", keys["backup"], trust)[0], 0)
        deleg = env.path("d", "delegation.json")
        self.assertEqual(run("delegate", "--root-key", k("root"), "--signing-pub", keys["signing"], "--serial", "1",
                             "--days", "365", "--out", deleg)[0], 0)
        pack = env.path("server_root")
        code, out, err = run("build", "--spec", os.path.join(SAMPLES, "spec.json"), "--source",
                             os.path.join(SAMPLES, "source"), "--key", k("signing"), "--delegation", deleg,
                             "--out", pack)
        self.assertEqual(code, 0, err)
        lib = env.lib()
        code, out, _ = run("preview", "--lib", lib, "--pack", pack, "--trust", trust)
        self.assertEqual(code, 0)
        self.assertIn("will add", out)
        self.assertEqual(run("import", "--lib", lib, "--pack", pack, "--trust", trust)[0], 0)
        self.assertEqual(sorted(state.load_state(lib)["have"]), sorted(ALL_PATHS))
        self.assertEqual(run("remove", "--lib", lib, LESSON)[0], 0)
        self.assertEqual(run("status", "--lib", lib)[0], 0)
        friend = env.lib()
        req, fp = env.path("req.json"), env.path("fill")
        self.assertEqual(run("request", "--lib", friend, "--out", req, "--max-gb", "1")[0], 0)
        self.assertEqual(run("fill", "--lib", lib, "--request", req, "--out", fp, "--trust", trust)[0], 0)
        self.assertEqual(run("import", "--lib", friend, "--pack", fp, "--trust", trust)[0], 0)
        self.assertTrue(os.path.isfile(os.path.join(friend, *ROME.split("/"))))
        self.assertFalse(os.path.exists(os.path.join(friend, *LESSON.split("/"))))   # the donor had removed it

    def test_bad_signature_prints_a_plain_message_and_fails(self):
        env = Env(self)
        pack = env.build(deleg=env.issue(expires=4102444800))      # real clock is used by the CLI
        tamper(os.path.join(pack, "manifest.json"))
        trust = env.path("trust.json")
        env.anchors.save(trust)
        lib = env.lib()
        code, out, err = run("import", "--lib", lib, "--pack", pack, "--trust", trust)
        self.assertEqual(code, 1)
        self.assertIn("not genuine", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(os.listdir(lib), [])


class FillAndProgress(unittest.TestCase):
    def setUp(self):
        from libsync import importer, request
        self.env = Env(self)
        self.pack = self.env.build(deleg=self.env.issue(expires=4102444800))   # CLI uses the real clock
        self.trust = self.env.path("trust.json")
        self.env.anchors.save(self.trust)
        self.donor = self.env.lib()
        importer.import_pack(self.donor, self.pack, self.env.anchors)
        self.req = self.env.path("req.json")
        request.write_request(self.env.lib(), self.req, types=["books", "data", "audio", "video"],
                              max_bytes=10 ** 9)

    def fill(self, *extra):
        out = self.env.uniq("fillout")
        return out, run("fill", "--lib", self.donor, "--request", self.req, "--out", out,
                        "--trust", self.trust, *extra)

    def test_fill_prints_preview_then_writes_when_it_fits(self):
        out, (code, so, _se) = self.fill()
        self.assertEqual(code, 0)
        self.assertIn("will make a pack of", so)
        self.assertIn("free space", so)
        self.assertIn("it fits", so)
        self.assertTrue(os.path.isfile(os.path.join(out, "manifest.json")))

    def test_fill_stops_nonzero_and_writes_nothing_when_it_does_not_fit(self):
        from unittest import mock
        with mock.patch("libsync.fill._free_at", return_value=10):
            out, (code, so, se) = self.fill()
        self.assertEqual(code, 1)
        self.assertIn("NOT fit", so)
        self.assertFalse(os.path.exists(out))

    def test_fill_yes_skips_the_preview(self):
        out, (code, so, _se) = self.fill("--yes")
        self.assertEqual(code, 0)
        self.assertNotIn("will make a pack of", so)
        self.assertTrue(os.path.isfile(os.path.join(out, "manifest.json")))

    def test_progress_on_fill_goes_to_stderr_as_percentages(self):
        out, (code, so, se) = self.fill("--progress")
        self.assertEqual(code, 0)
        self.assertIn("100%", se)
        self.assertNotIn("%", so)

    def test_no_progress_by_default(self):
        _out, (_c, _so, se) = self.fill()
        self.assertEqual(se, "")

    def test_progress_on_import(self):
        lib = self.env.lib()
        code, so, se = run("import", "--lib", lib, "--pack", self.pack, "--trust", self.trust, "--progress")
        self.assertEqual(code, 0)
        self.assertIn("100%", se)
        self.assertNotIn("%", so)
        lib2 = self.env.lib()
        _c, _so, se2 = run("import", "--lib", lib2, "--pack", self.pack, "--trust", self.trust)
        self.assertEqual(se2, "")

    def test_check_and_repair(self):
        from tests.helpers import tamper
        lib = self.donor
        code, so, _se = run("check", "--lib", lib, "--trust", self.trust)
        self.assertEqual((code, "0 damaged, 0 missing" in so), (0, True))
        tamper(os.path.join(lib, *LESSON.split("/")))
        code, so, _se = run("check", "--lib", lib, "--trust", self.trust)         # default quick: sizes only
        self.assertEqual((code, "Check mode: quick." in so, "not proven" in so), (0, True, True))
        code, so, se = run("check", "--lib", lib, "--trust", self.trust, "--progress", "--full")
        self.assertEqual(code, 1)
        self.assertIn("damaged: " + LESSON, so)
        self.assertIn("100%", se)
        code, so, _se = run("repair", "--lib", lib, "--trust", self.trust, "--full")       # no --yes: only shows
        self.assertEqual(code, 1)
        self.assertIn("Nothing was changed", so)
        self.assertTrue(os.path.isfile(os.path.join(lib, *LESSON.split("/"))))
        code, so, _se = run("repair", "--lib", lib, "--trust", self.trust, "--yes", "--full")
        self.assertEqual(code, 0)
        self.assertFalse(os.path.exists(os.path.join(lib, *LESSON.split("/"))))
        self.assertTrue(os.path.isfile(os.path.join(lib, *LESSON.split("/")) + ".yours"))
        self.assertEqual(run("check", "--lib", lib, "--trust", self.trust, "--resume")[0], 0)

    def test_missing_trust_file_is_a_plain_error(self):
        code, _so, se = run("import", "--lib", self.env.lib(), "--pack", self.pack,
                            "--trust", self.env.path("nope.json"))
        self.assertEqual(code, 1)
        self.assertIn("trust.json", se)
        self.assertNotIn("Traceback", se)


if __name__ == "__main__":
    unittest.main()
