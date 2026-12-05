import os
import unittest

from launcher.tests.support import H, make_launcher

TOTAL = 120 + 300 + 150 + 140 + 800 + 800 + 1500 + 2000 + 5000 + H.BRIDGES_SIZE


class ProgressText(unittest.TestCase):
    def test_fractions_and_text_in_both_languages(self):
        for lang in ("en", "es"):
            _e, L = make_launcher(self, lang=lang)
            f, text = L.progress_view("stage", 500, 1000)
            self.assertAlmostEqual(f, 0.5)
            self.assertNotIn("{", text)
            self.assertNotEqual(text, "progress.stage")
            for phase in ("verify", "stage", "apply", "copy", "download"):
                f, text = L.progress_view(phase, 0, 10)
                self.assertTrue(0 <= f <= 1)
                self.assertFalse(text.startswith("progress."), (lang, phase))

    def test_unknown_total_gives_indeterminate(self):
        _e, L = make_launcher(self)
        self.assertIsNone(L.progress_view("verify", 5, None)[0])
        self.assertIsNone(L.progress_view("stage", 0, 0)[0])

    def test_unknown_phase_is_harmless(self):
        _e, L = make_launcher(self)
        self.assertIsNone(L.progress_view("import-whatever", 1, 2)[0])

    def test_fraction_is_clamped(self):
        _e, L = make_launcher(self)
        self.assertEqual(L.progress_view("stage", 5, 2)[0], 1.0)


class ImportProgress(unittest.TestCase):
    def test_run_import_reports_progress(self):
        env, L = make_launcher(self)
        pack = env.build()
        got = []
        r = L.run_import(pack, progress=lambda f, text: got.append((f, text)))
        self.assertTrue(r.ok, r.error)
        self.assertTrue(got)
        self.assertEqual(got[-1][0], 1.0)
        self.assertTrue(all(isinstance(t, str) and t for _f, t in got))

    def test_a_failing_progress_callback_cannot_break_the_import(self):
        env, L = make_launcher(self)

        def bad(f, text):
            raise RuntimeError("ui died")
        r = L.run_import(env.build(), progress=bad)
        self.assertTrue(r.ok, r.error)

    def test_online_apply_reports_download_and_import(self):
        from launcher.model import OnlinePlan

        class F(object):
            def fetch_files(self, pack_dir, wanted, progress=None):
                progress(5, 10)
                progress(10, 10)
        env, L = make_launcher(self, fetcher=F())
        pack = env.build()
        got = []
        r = L.online_apply(OnlinePlan(pack, None, None), progress=lambda f, text: got.append((f, text)))
        self.assertTrue(r.ok, r.error)
        self.assertGreater(len(got), 3)


class FillPreview(unittest.TestCase):
    def setUp(self):
        self.env = H.Env(self)
        self.donor, _ = self.env.installed()
        _e, self.friend = make_launcher(self, env=self.env)
        self.req = self.env.path("req.json")
        self.assertTrue(self.friend.make_request(self.req, max_gb=1).ok)

    def donor_launcher(self, free):
        return make_launcher(self, lib=self.donor, env=self.env, free=free)[1]

    def test_preview_states_the_size_and_allows_go(self):
        D = self.donor_launcher(10 ** 9)
        r = D.preview_fill(self.req, self.env.path("out"))
        self.assertTrue(r.ok, r.error)
        pv = r.value
        self.assertEqual(pv.send_bytes, TOTAL)
        self.assertTrue(pv.can_make)
        self.assertIn(D.t.size(TOTAL), " ".join(pv.lines))
        self.assertFalse(os.path.exists(self.env.path("out")))

    def test_preview_flags_a_stick_that_is_too_small(self):
        D = self.donor_launcher(TOTAL - 1)
        pv = D.preview_fill(self.req, self.env.path("out"), reserve=0).value
        self.assertFalse(pv.can_make)
        self.assertEqual(pv.shortfall, 1)
        self.assertTrue(any(D.t.size(1) in ln for ln in pv.lines))

    def test_nothing_to_send(self):
        D = self.donor_launcher(10 ** 9)
        own = self.env.path("own.json")
        self.assertTrue(D.make_request(own, max_gb=1).ok)             # the donor already has everything
        pv = D.preview_fill(own, self.env.path("out")).value
        self.assertFalse(pv.can_make)
        self.assertEqual(pv.lines, [D.t("share.nothing")])

    def test_bad_request_is_mapped(self):
        D = self.donor_launcher(10 ** 9)
        bad = self.env.path("bad.json")
        H.write(bad, "nope")
        self.assertEqual(D.preview_fill(bad, self.env.path("o")).error.key, "request")

    def test_make_pack_reports_progress_and_refuses_when_too_small(self):
        D = self.donor_launcher(10 ** 9)
        got = []
        r = D.make_pack(self.req, self.env.path("out"), progress=lambda f, t: got.append(f))
        self.assertTrue(r.ok, r.error)
        self.assertEqual(got[-1], 1.0)
        small = self.donor_launcher(TOTAL - 1)
        r = small.make_pack(self.req, self.env.path("out2"), reserve=0)
        self.assertFalse(r.ok)
        self.assertGreater(r.error.shortfall, 0)
        self.assertFalse(os.path.exists(self.env.path("out2")))


if __name__ == "__main__":
    unittest.main()
