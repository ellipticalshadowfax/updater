"""Launcher side: the "download" settings in online.json, the per-update Normal/Slow choice, the
estimate, the waiting text, and the guard-state rule. Fakes only (fake onion, fake SOCKS proxy, fake Tor)."""
import functools
import json
import os
import shutil
import unittest
from unittest import mock

from launcher.tests.support import H, make_launcher
from launcher import online, strings
from launcher.config import Config
from launcher.errors_map import OnlineSettingsProblem, OnlineSetupProblem, describe_error
from launcher.model import CancelToken, Translator
from fetch import socks5
from fetch.downloader import SLOW
from fetch_tests.servers import FakeSocks
from fetch_tests.servers_s12 import RangeOnion, ScriptedRandom

ONION = "abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcd.onion"
BIG = "placeholder-video-480p"
MIB = 1 << 20
SIZE = 5 * MIB                                   # 2 full 2 MiB blocks and a 1 MiB tail


class FakeTor(object):
    def __init__(self, socks_port=None):
        self.socks_port, self.stopped, self.signals = socks_port, 0, 0

    @property
    def socks_address(self):
        return ("127.0.0.1", self.socks_port)

    def start_with_fallback(self, bridges=None, progress=None, cancel=None, **kw):
        return "direct"

    def newnym(self):
        self.signals += 1
        return True

    def stop(self):
        self.stopped += 1


def cfg(tmp, data):
    app = os.path.join(tmp, "app")
    os.makedirs(app, exist_ok=True)
    with open(os.path.join(app, "online.json"), "w") as f:
        json.dump(data, f)
    return Config(app_dir=app, library=os.path.join(app, "Library"))


class Settings(unittest.TestCase):
    def setUp(self):
        self.tmp = H.Env(self).path("s")
        os.makedirs(self.tmp, exist_ok=True)

    def settings(self, download=None, **extra):
        d = {"onion": ONION}
        if download is not None:
            d["download"] = download
        d.update(extra)
        return online.load_settings(cfg(self.tmp, d))

    def parsed(self, download):
        return online.download_settings(self.settings(download))

    def refused(self, download, word=""):
        with self.assertRaises(OnlineSettingsProblem) as cm:
            self.settings(download)
        self.assertIn(word, str(cm.exception))
        self.assertIsInstance(cm.exception, OnlineSetupProblem)
        return cm.exception

    def test_absent_means_fast(self):
        mode, slow = online.download_settings(self.settings())
        self.assertEqual(mode, "fast")
        self.assertEqual((slow.blocks_min, slow.blocks_max, slow.delay_min, slow.delay_max), (16, 16, 5, 15))

    def test_modes_and_custom_values(self):
        self.assertEqual(self.parsed({})[0], "fast")
        self.assertEqual(self.parsed({"mode": "fast"})[0], "fast")
        self.assertEqual(self.parsed({"mode": "slow"})[0], "slow")
        mode, slow = self.parsed({"mode": "custom", "custom": {"blocks_min": 2, "blocks_max": 3, "delay_min": 1,
                                                                 "delay_max": 5}})
        self.assertEqual((mode, slow.blocks_min, slow.blocks_max, slow.delay_min, slow.delay_max), ("slow", 2, 3, 1, 5))
        mode, slow = self.parsed({"mode": "fast", "custom": {"blocks_min": 1, "blocks_max": 1, "delay_min": 3,
                                                              "delay_max": 3}})
        self.assertEqual((mode, slow.delay_max), ("fast", 3))               # slow, when chosen, uses the operator's values

    def test_a_circuit_key_is_refused_with_a_plain_message(self):
        e = self.refused({"circuit": "interval"}, "circuit")
        self.assertIn("not", str(e).lower())
        self.refused({"mode": "slow", "custom": {"circuit": "new"}}, "circuit")

    def test_per_chunk_settings_and_unknown_keys_are_refused(self):
        for k in ("chunk_size", "per_chunk", "interval", "newnym", "stall", "preset"):
            self.refused({"mode": "slow", k: 1}, k)

    def test_bad_values_are_refused(self):
        good = {"blocks_min": 1, "blocks_max": 2, "delay_min": 2, "delay_max": 5}
        self.refused({"mode": "turbo"}, "turbo")
        self.refused({"mode": 3})
        self.refused([])
        self.refused({"mode": "custom"}, "custom")                           # custom mode needs its values
        for key, val in (("blocks_min", 0), ("blocks_min", 3), ("blocks_max", 0), ("delay_min", 9), ("delay_min", -1),
                         ("blocks_max", "2"), ("delay_max", 10 ** 6), ("blocks_min", 1.5)):
            c = dict(good)
            c[key] = val
            self.refused({"mode": "custom", "custom": c})
        self.refused({"mode": "custom", "custom": dict(good, extra=1)}, "extra")
        c = dict(good)
        del c["delay_max"]
        self.refused({"mode": "custom", "custom": c}, "delay_max")

    def test_the_error_screen_exists_in_both_languages(self):
        e = self.refused({"mode": "turbo"})
        seen = []
        for lang in ("en", "es"):
            v = describe_error(e, Translator(lang))
            self.assertEqual(v.key, "online_settings")
            self.assertTrue(v.title and v.body and v.hint)
            self.assertIn("turbo", v.detail)
            seen.append(v.title)
        self.assertNotEqual(seen[0], seen[1])

    def test_a_refused_setting_shows_when_update_is_pressed(self):
        c = cfg(self.tmp, {"onion": ONION, "download": {"circuit": "x"}})
        f = online.make_fetcher(c)
        with self.assertRaises(OnlineSettingsProblem):
            f.fetch_manifest(self.tmp)


class Texts(unittest.TestCase):
    def test_slow_mode_is_never_described_as_privacy(self):
        words = ("anonym", "privacy", "private", "hide", "hidden", "secret", "anónim", "privad", "ocult", "secreto",
                 "protec")
        for lang in strings.LANGS:
            for k, v in strings.TABLES[lang].items():
                if k.startswith(("online.mode", "online.slow", "progress.wait")):
                    for w in words:
                        self.assertNotIn(w, v.lower(), (lang, k))

    def test_texts_exist_in_both_languages(self):
        for k in ("progress.wait", "online.slow.note", "online.mode.normal", "online.mode.slow",
                  "online.streams.label", "online.streams.note",
                  "err.online_settings.title", "err.online_settings.body", "err.online_settings.hint"):
            self.assertIn(k, strings.EN)
            self.assertIn(k, strings.ES)
        self.assertIn("Waiting (slow mode)", strings.EN["progress.wait"])


OLD_PRESET = {"blocks_min": 1, "blocks_max": 4, "delay_min": 2, "delay_max": 30}


class Flow(unittest.TestCase):
    def setUp(self):
        self.env = H.Env(self)
        self.src = self.env.source()
        self.data = bytes(bytearray((i * 7 + (i >> 8)) & 255 for i in range(SIZE)))
        H.write(os.path.join(self.src, BIG, "big.mp4"), self.data)
        self.pack = self.env.build(source=self.src)
        self.onion = RangeOnion(self, self.pack)
        self.socks = FakeSocks(self, self.onion.port)
        self.h = self.env.entry(self.pack, "Video/480p/big.mp4")["h"]
        self.url = "/store/" + self.h

    def launcher(self, download=None, lang="en", **kw):
        settings = {"onion": ONION}
        # these tests count 2 MiB chunks, so Slow means 1 to 4 blocks, 2 to 30 s here (a drive's own custom numbers)
        settings["download"] = download if download is not None else {"mode": "fast", "custom": OLD_PRESET}
        kw.setdefault("connect", functools.partial(socks5.connect, ("127.0.0.1", self.socks.port)))
        env, L = make_launcher(self, env=self.env, lang=lang)
        self.sleeps = []
        self.rng = ScriptedRandom(sizes=[1, 1, 1, 1, 1], delays=[4, 4, 4, 4])
        self.fetcher = online.CoreFetcher(L.config, settings, now=H.NOW, free_bytes=10 ** 9,
                                          sleep=self.sleeps.append, backoff=0, **kw)
        self.fetcher.fetcher_kwargs = {"rng": self.rng}
        L.fetcher = self.fetcher
        return L

    def ranges(self):
        return [h.get("range") for p, h in self.onion.requests if p == self.url]

    def test_default_comes_from_online_json_and_nothing_changes_for_fast(self):
        L = self.launcher()
        r = L.online_preview()
        self.assertTrue(r.ok, r.error and r.error.detail)
        self.assertEqual((r.value.mode, r.value.can_choose_mode), ("fast", True))
        done = L.online_apply(r.value)
        self.assertTrue(done.ok, done.error and done.error.detail)
        self.assertEqual(self.ranges(), [None])
        self.assertEqual(self.sleeps, [])

    def test_online_json_can_make_slow_the_default(self):
        L = self.launcher({"mode": "slow", "custom": OLD_PRESET})
        r = L.online_preview()
        self.assertEqual(r.value.mode, "slow")
        self.assertTrue(L.online_apply(r.value).ok)
        self.assertEqual(len(self.ranges()), 3)

    def test_the_built_in_slow_preset_asks_for_16_blocks_a_request(self):
        L = self.launcher({"mode": "slow"})                                  # no custom values: the preset
        self.fetcher.fetcher_kwargs = {}                                     # a real random source: the preset's 16..16
        r = L.online_preview()
        self.assertAlmostEqual(self.fetcher.slow_rate(), 3.2 * MIB, delta=1)
        self.assertTrue(L.online_apply(r.value, mode="slow").ok)
        self.assertEqual(self.ranges(), ["bytes=0-%d" % (SIZE - 1)])         # the whole file is under 16 blocks: one request

    def test_the_user_can_pick_slow_for_one_update_and_it_shows_waiting_text(self):
        L = self.launcher()
        r = L.online_preview()
        got = []
        done = L.online_apply(r.value, progress=lambda f, t: got.append((f, t)), mode="slow")
        self.assertTrue(done.ok, done.error and done.error.detail)
        self.assertEqual(self.ranges(), ["bytes=0-%d" % (2 * MIB - 1), "bytes=%d-%d" % (2 * MIB, 4 * MIB - 1),
                                         "bytes=%d-%d" % (4 * MIB, SIZE - 1)])
        texts = [t for _f, t in got]
        self.assertIn("Waiting (slow mode): 4 s", texts)
        self.assertIn("Waiting (slow mode): 1 s", texts)
        self.assertEqual(max(f for f, _t in got if f is not None), 1.0)
        with open(os.path.join(L.config.library, "Video", "480p", "big.mp4"), "rb") as f:
            self.assertEqual(f.read(), self.data)
        self.assertEqual(self.fetcher.default_mode, "fast")                  # the choice was for this update only

    def test_the_waiting_text_is_spanish_in_spanish(self):
        L = self.launcher(lang="es")
        r = L.online_preview()
        got = []
        L.online_apply(r.value, progress=lambda f, t: got.append(t), mode="slow")
        self.assertIn("Esperando (modo lento): 4 s", got)

    def test_the_preview_says_slow_mode_takes_longer_with_the_estimate(self):
        L = self.launcher()
        r = L.online_preview()
        secs = r.value.view.missing_bytes / SLOW.average_rate()
        text = r.value.slow_text
        self.assertTrue(text.startswith("Slow mode takes longer"), text)
        self.assertIn(text, r.value.view.lines)
        mins = max(1, int(round(secs / 60.0)))
        want = "%d min" % mins if mins < 60 else "%d h %02d min" % (mins // 60, mins % 60)
        self.assertIn(want, text)

    def test_estimate_follows_custom_values(self):
        L = self.launcher({"mode": "custom", "custom": {"blocks_min": 4, "blocks_max": 4, "delay_min": 1, "delay_max": 1}})
        r = L.online_preview()
        self.assertAlmostEqual(self.fetcher.slow_rate(), 8 * MIB, delta=1)
        self.assertIn("1 min", r.value.slow_text)

    def test_up_to_date_has_no_estimate(self):
        L = self.launcher()
        L.online_apply(L.online_preview().value)
        r = L.online_preview()
        self.assertEqual(r.value.slow_text, "")

    def test_a_fetcher_without_modes_gets_no_choice_and_still_works(self):
        class Plain(object):
            resumable = consume = True

            def __init__(self, inner):
                self.inner = inner

            def fetch_manifest(self, d, progress=None, cancel=None):
                return self.inner.fetch_manifest(d, progress, cancel=cancel)

            def fetch_files(self, p, w, progress=None, cancel=None):
                return self.inner.fetch_files(p, w, progress, cancel=cancel)

            def close(self):
                self.inner.close()
        L = self.launcher()
        L.fetcher = Plain(self.fetcher)
        r = L.online_preview()
        self.assertFalse(r.value.can_choose_mode)
        self.assertEqual(r.value.slow_text, "")
        self.assertTrue(L.online_apply(r.value, mode="slow").ok)
        self.assertEqual(self.ranges(), [None])

    def test_cancel_during_a_pause_stops_quickly(self):
        L = self.launcher()
        r = L.online_preview()
        tok = CancelToken()
        count = []

        def prog(f, t):
            if t.startswith("Waiting"):
                count.append(1)
                if len(count) == 2:
                    tok.set()
        done = L.online_apply(r.value, progress=prog, cancel=tok, mode="slow")
        self.assertFalse(done.ok)
        self.assertEqual(done.error.key, "stopped")
        self.assertLessEqual(len(self.sleeps), 3)

    def test_the_recovery_hook_is_tors_newnym_and_a_healthy_run_sends_nothing(self):
        tor = FakeTor(self.socks.port)
        L = self.launcher(tor_factory=lambda **kw: tor, connect=None)
        self.fetcher._injected_connect = None
        app = L.config.app_dir
        os.makedirs(os.path.join(app, "ClientAuth"))
        open(os.path.join(app, "ClientAuth", "a.auth_private"), "w").close()
        os.makedirs(os.path.join(app, "Tor"))
        open(os.path.join(app, "Tor", online.tor_name()), "w").close()
        r = L.online_preview()
        self.assertTrue(r.ok, r.error and r.error.detail)
        self.assertEqual(self.fetcher.fetcher.newnym, tor.newnym)
        self.assertTrue(L.online_apply(r.value, mode="slow").ok)
        self.assertEqual(tor.signals, 0)

    def test_a_run_leaves_the_tor_data_directory_alone(self):
        L = self.launcher()
        tor = os.path.join(L.config.library, ".library", "tor")
        H.write(os.path.join(tor, "state"), b"guards")
        r = L.online_preview()
        self.assertTrue(L.online_apply(r.value, mode="slow").ok)
        self.assertEqual(H.read(os.path.join(tor, "state")), b"guards")
        r = L.online_preview()
        L.online_cancel(r.value)                                             # and after a cancelled one
        self.assertEqual(H.read(os.path.join(tor, "state")), b"guards")
        shutil.rmtree(L.config.fetch_dir, ignore_errors=True)
        self.assertEqual(H.read(os.path.join(tor, "state")), b"guards")

    # -- parallel streams: a per-update choice like the mode, Normal only ---------------------------------
    def test_streams_default_to_one_and_the_choice_is_offered(self):
        L = self.launcher()
        r = L.online_preview()
        self.assertEqual((r.value.can_choose_streams, r.value.streams), (True, 1))
        self.assertIn("not used in Slow mode", r.value.streams_text)
        self.assertEqual(self.run_seen(L, r.value), [(1, None)])

    def run_seen(self, L, plan, **kw):
        """(streams, mode) of the Fetcher each time a download started."""
        seen, real = [], online.Fetcher.download_needed

        def spy(f, *a, **k):
            seen.append((f.streams, f.mode))
            return real(f, *a, **k)
        with mock.patch.object(online.Fetcher, "download_needed", spy):
            self.assertTrue(L.online_apply(plan, **kw).ok)
        return seen

    def test_the_chosen_streams_reach_the_fetcher_in_normal_mode_only(self):
        L = self.launcher()
        r = L.online_preview()
        r.value.streams = 4
        self.assertEqual(self.run_seen(L, r.value, mode="fast"), [(4, None)])
        r = L.online_preview()
        r.value.streams = 4
        seen = self.run_seen(L, r.value, mode="slow")
        self.assertEqual((seen[0][0], seen[0][1] is not None), (1, True))    # slow: one stream, whatever was ticked

    def test_streams_are_never_saved(self):
        L = self.launcher()
        r = L.online_preview()
        r.value.streams = 2
        self.assertEqual(self.run_seen(L, r.value), [(2, None)])
        self.assertEqual(online.CoreFetcher(L.config, {"onion": ONION}).streams, 1)

    def test_a_fetcher_without_streams_gets_no_choice(self):
        class Plain(object):
            slow_capable = True
            default_mode = "fast"

            def slow_rate(self):
                return 0
        L = self.launcher()
        L.fetcher = Plain()
        pv = type("PV", (), {"missing_bytes": 0})()
        plan = type("P", (), {})()
        plan.view = type("V", (), {"lines": []})()
        from launcher.model import OnlinePlan
        plan = OnlinePlan("x", plan.view, pv)
        L._offer_modes(plan, pv, 0)
        self.assertEqual((plan.can_choose_mode, plan.can_choose_streams), (True, False))

    def test_each_stream_gets_its_own_socks_credentials_through_tor(self):
        L = self.launcher()
        self.fetcher._injected_connect = None
        self.fetcher.tor = FakeTor(self.socks.port)
        make = self.fetcher._stream_connect()
        for _ in range(2):
            make(("u%d" % _, "p"))(ONION, 80).close()
        for _ in range(100):
            if len(self.socks.auths) == 2:
                break
            import time
            time.sleep(0.02)
        self.assertEqual(sorted(self.socks.auths), [("u0", "p"), ("u1", "p")])
        self.fetcher._injected_connect = lambda h, p: None
        self.assertIsNone(self.fetcher._stream_connect())                    # a test double's connect is shared


if __name__ == "__main__":
    unittest.main()
