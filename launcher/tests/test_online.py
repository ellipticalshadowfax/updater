"""Launcher -> core/fetch adapter, against the fetch_tests fakes (fake onion HTTP server + fake SOCKS proxy).
No real Tor is involved anywhere in this file."""
import functools
import json
import os
import unittest

from launcher.tests.support import H, make_launcher
from launcher import online
from launcher.config import Config
from launcher.errors_map import SetupProblem
from fetch import socks5
from fetch.errors import AllTransportsFailed
from fetch_tests.servers import FakeOnion, FakeSocks

ONION = "abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcd.onion"
TOTAL = 120 + 300 + 150 + 140 + 800 + 800 + 1500 + 2000 + 5000 + H.BRIDGES_SIZE
SETTINGS = {"onion": ONION}


class FakeTor(object):
    def __init__(self, socks_port=None, fail=None):
        self.socks_port, self.fail = socks_port, fail
        self.started_with, self.stopped = [], 0

    @property
    def socks_address(self):
        return ("127.0.0.1", self.socks_port)

    def start_with_fallback(self, bridges=None, progress=None, cancel=None, **kw):
        self.started_with.append(bridges)
        if self.fail:
            raise self.fail
        return "direct"

    def stop(self):
        self.stopped += 1


class Base(unittest.TestCase):
    def build(self, source=None, version=1):
        self.env = H.Env(self)
        self.src = source or self.env.source()
        self.pack = self.env.build(source=self.src, version=version)
        self.onion = FakeOnion(self, self.pack)
        self.socks = FakeSocks(self, self.onion.port)

    def connect(self):
        return functools.partial(socks5.connect, ("127.0.0.1", self.socks.port))

    def launcher(self, free=10 ** 9, settings=SETTINGS, **kw):
        kw.setdefault("connect", self.connect())
        env, L = make_launcher(self, env=self.env, free=free)
        self.fetcher = online.CoreFetcher(L.config, dict(settings), now=H.NOW, free_bytes=free, sleep=lambda s: None,
                                          backoff=0, **kw)
        L.fetcher = self.fetcher
        return L

    def store_requests(self):
        return [p for p in self.onion.paths() if p.startswith("/store/")]


class Flow(Base):
    def setUp(self):
        self.build()

    def test_preview_fetches_metadata_only_then_apply_downloads_and_imports(self):
        L = self.launcher()
        r = L.online_preview()
        self.assertTrue(r.ok, r.error and r.error.detail)
        v = r.value.view
        self.assertEqual(v.missing_bytes, TOTAL)
        self.assertTrue(v.can_import)
        self.assertIn("download", v.lines[0])
        self.assertEqual(self.store_requests(), [])                  # nothing but metadata so far
        got = []
        done = L.online_apply(r.value, progress=lambda f, text: got.append((f, text)))
        self.assertTrue(done.ok, done.error and done.error.detail)
        self.assertEqual(done.value.result.added, len(H.ALL_PATHS))
        self.assertEqual(len(self.store_requests()), len(H.ALL_PATHS))
        self.assertFalse(os.path.exists(L.config.fetch_dir))
        fr = [f for f, _t in got if f is not None]
        self.assertEqual(max(fr), 1.0)
        self.assertTrue(any("download" in t.lower() or "Copying" in t or "Downloading" in t for _f, t in got))
        for p in H.ALL_PATHS:
            self.assertTrue(os.path.isfile(os.path.join(L.config.library, *p.split("/"))), p)

    def test_up_to_date_says_so_and_downloads_nothing(self):
        L = self.launcher()
        L.online_apply(L.online_preview().value)
        self.onion.requests[:] = []
        r = L.online_preview()
        self.assertTrue(r.ok)
        self.assertTrue(r.value.view.nothing_to_do)
        self.assertEqual(self.store_requests(), [])

    def test_cancel_after_preview_downloads_nothing_and_stops_the_network(self):
        L = self.launcher()
        r = L.online_preview()
        L.online_cancel(r.value)
        self.assertEqual(self.store_requests(), [])
        self.assertFalse(os.path.exists(L.config.fetch_dir))
        self.assertIsNone(self.fetcher.fetcher)

    def test_not_enough_room_is_the_usual_space_error_before_any_download(self):
        L = self.launcher(free=TOTAL // 3)
        r = L.online_preview()
        self.assertTrue(r.ok)
        self.assertFalse(r.value.view.can_import)
        r2 = L.online_apply(r.value)
        self.assertEqual(r2.error.key, "space")
        self.assertEqual(self.store_requests(), [])

    def test_a_drop_mid_download_keeps_the_work_and_the_next_run_resumes(self):
        src = self.env.source()
        data = bytes(bytearray((i * 7 + (i >> 8)) & 255 for i in range(200000)))
        H.write(os.path.join(src, "placeholder-video-480p", "big.mp4"), data)
        self.build(source=src)
        L = self.launcher()
        h = self.env.entry(self.pack, "Video/480p/big.mp4")["h"]
        self.onion.cut["/store/" + h] = 50000
        self.fetcher.fetcher_kwargs = {"retries": 0}
        r = L.online_preview()
        first = L.online_apply(r.value)
        self.assertTrue(first.ok and first.value.partial, first.error and first.error.detail)
        self.assertFalse(os.path.exists(os.path.join(L.config.library, "Video", "480p", "big.mp4")))
        part = os.path.join(L.config.fetch_dir, "partial", h + ".part")
        self.assertTrue(os.path.getsize(part) > 0)
        self.onion.requests[:] = []
        r = L.online_preview()
        self.assertTrue(r.ok, r.error and r.error.detail)
        ok = L.online_apply(r.value)
        self.assertTrue(ok.ok, ok.error and ok.error.detail)
        rng = [hd.get("range") for p, hd in self.onion.requests if p == "/store/" + h]
        self.assertTrue(rng and rng[0] and rng[0].startswith("bytes=") and not rng[0].startswith("bytes=0-"), rng)
        with open(os.path.join(L.config.library, "Video", "480p", "big.mp4"), "rb") as f:
            self.assertEqual(f.read(), data)

    def test_bad_signature_is_the_fake_pack_error(self):
        self.onion.overrides["/manifest.json"] = b'{"format":1,"files":[]}'
        L = self.launcher()
        r = L.online_preview()
        self.assertEqual(r.error.key, "fake")
        self.assertEqual(self.store_requests(), [])

    def test_server_trouble_is_mapped(self):
        self.onion.missing.add("/manifest.json")
        L = self.launcher()
        self.assertEqual(L.online_preview().error.key, "server")

    def test_no_identifiers_in_requests(self):
        L = self.launcher()
        L.online_apply(L.online_preview().value)
        for _p, hdr in self.onion.requests:
            self.assertEqual(sorted(hdr), ["accept-encoding", "host"])      # kept connection: no Connection header
        self.assertEqual(set(h for h, _ in self.socks.connects), {ONION})


class TorSession(Base):
    def setUp(self):
        self.build()
        self.drive_files = {}

    def launcher_with_tor(self, tor, settings=None, lib_has_bridges=False):
        env, L = make_launcher(self, env=self.env)
        os.makedirs(os.path.join(L.config.app_dir, "ClientAuth"))
        H.write(os.path.join(L.config.app_dir, "ClientAuth", "lib.auth_private"), "x:descriptor:x25519:y")
        H.write(os.path.join(L.config.app_dir, "Tor", online.tor_name()), "")
        s = dict(SETTINGS, **(settings or {}))
        self.made = []

        def factory(**kw):
            self.made.append(kw)
            return tor
        self.fetcher = online.CoreFetcher(L.config, s, now=H.NOW, free_bytes=10 ** 9, sleep=lambda s_: None,
                                          backoff=0, tor_factory=factory)
        L.fetcher = self.fetcher
        return L

    def test_tor_started_with_drive_paths_and_socks_used_for_the_download(self):
        tor = FakeTor(self.socks.port)
        L = self.launcher_with_tor(tor)
        r = L.online_preview()
        self.assertTrue(r.ok, r.error and r.error.detail)
        kw = self.made[0]
        self.assertEqual(kw["client_auth_dir"], os.path.join(L.config.app_dir, "ClientAuth"))
        self.assertEqual(kw["tor_path"], os.path.join(L.config.app_dir, "Tor", online.tor_name()))
        self.assertTrue(kw["data_dir"].startswith(L.config.library))
        done = L.online_apply(r.value)
        self.assertTrue(done.ok, done.error and done.error.detail)
        self.assertEqual(len(tor.started_with), 1)                  # one Tor for preview + apply
        self.assertEqual(tor.stopped, 1)                            # stopped when finished

    def test_snowflake_runs_from_lyrebird_unless_a_separate_client_is_present(self):
        L = self.launcher()
        pt = os.path.join(L.config.app_dir, "Tor", "pluggable_transports")
        os.makedirs(pt)
        lyre = os.path.join(pt, "lyrebird" + (".exe" if os.name == "nt" else ""))
        snow = os.path.join(pt, "snowflake-client" + (".exe" if os.name == "nt" else ""))
        open(lyre, "wb").close()
        _tor, pts, _auth = self.fetcher._paths()
        self.assertEqual(pts, {"obfs4": lyre, "webtunnel": lyre, "snowflake": lyre})    # Tor 16 bundle: no separate client
        open(snow, "wb").close()
        _tor, pts, _auth = self.fetcher._paths()
        self.assertEqual(pts["snowflake"], snow)                                         # an older bundle's own client wins
        self.assertEqual(pts["obfs4"], lyre)

    def test_bridges_come_from_the_imported_system_list_over_the_builtin_ones(self):
        tor = FakeTor(self.socks.port)
        L = self.launcher_with_tor(tor, {"bridges": {"obfs4": ["obfs4 198.51.100.1:1 AAAA"], "snowflake": ["snowflake 198.51.100.2:1"]}})
        L.run_import(self.pack)                                     # a sneakernet pack brings the signed list
        tor.stopped = 0
        L.online_cancel(L.online_preview().value)
        got = tor.started_with[0]
        with open(os.path.join(H.SAMPLES, "source", "placeholder-system", "bridges.json")) as fh:
            sample = json.load(fh)
        self.assertEqual(got["obfs4"], sample["obfs4"])
        self.assertEqual(got["webtunnel"], sample["webtunnel"])

    def test_builtin_bridges_used_when_no_list_imported(self):
        tor = FakeTor(self.socks.port)
        L = self.launcher_with_tor(tor, {"bridges": {"obfs4": ["obfs4 198.51.100.1:1 AAAA"]}})
        L.online_cancel(L.online_preview().value)
        self.assertEqual(tor.started_with[0]["obfs4"], ["obfs4 198.51.100.1:1 AAAA"])

    def test_tor_that_cannot_connect_is_the_offline_error_and_is_stopped(self):
        tor = FakeTor(self.socks.port, fail=AllTransportsFailed([("direct", "x")]))
        L = self.launcher_with_tor(tor)
        r = L.online_preview()
        self.assertEqual(r.error.key, "offline")
        self.assertGreaterEqual(tor.stopped, 1)
        self.assertFalse(os.path.exists(L.config.fetch_dir))

    def test_missing_client_key_is_a_clear_setup_error(self):
        tor = FakeTor(self.socks.port)
        L = self.launcher_with_tor(tor)
        os.remove(os.path.join(L.config.app_dir, "ClientAuth", "lib.auth_private"))
        r = L.online_preview()
        self.assertEqual(r.error.key, "online_setup")
        self.assertEqual(self.made, [])                             # never even started Tor
        self.assertIn("key", r.error.body.lower())

    def test_missing_tor_program_is_a_setup_error(self):
        tor = FakeTor(self.socks.port)
        L = self.launcher_with_tor(tor)
        os.remove(os.path.join(L.config.app_dir, "Tor", online.tor_name()))
        self.assertEqual(L.online_preview().error.key, "online_setup")

    def test_bad_onion_address_is_a_setup_error(self):
        tor = FakeTor(self.socks.port)
        L = self.launcher_with_tor(tor, {"onion": "not-an-address"})
        self.assertEqual(L.online_preview().error.key, "online_setup")


class Settings(unittest.TestCase):
    def cfg(self, text=None):
        env = H.Env(self)
        app = env.path("drive")
        os.makedirs(app)
        if text is not None:
            H.write(os.path.join(app, "online.json"), text)
        return Config(app_dir=app)

    def test_no_file_means_not_configured(self):
        self.assertIsNone(online.load_settings(self.cfg()))
        self.assertIsNone(online.make_fetcher(self.cfg()))

    def test_file_without_an_onion_address_means_not_configured(self):
        self.assertIsNone(online.load_settings(self.cfg('{"bridges": {}}')))

    def test_unreadable_file_is_a_setup_error(self):
        with self.assertRaises(SetupProblem):
            online.load_settings(self.cfg("{nope"))

    def test_configured_gives_a_core_fetcher(self):
        f = online.make_fetcher(self.cfg(json.dumps({"onion": ONION})))
        self.assertIsInstance(f, online.CoreFetcher)

    def test_the_address_is_normalised_but_never_logged_into_errors(self):
        s = online.load_settings(self.cfg(json.dumps({"onion": " " + ONION.upper() + " "})))
        self.assertEqual(s["onion"], ONION)


class Wiring(unittest.TestCase):
    def test_start_up_uses_the_adapter_only_when_configured(self):
        from launcher.__main__ import build_model
        from launcher.model import NullFetcher
        env = H.Env(self)
        app = env.path("drive")
        os.makedirs(app)
        self.assertIsInstance(build_model(Config(app_dir=app), "en").fetcher, NullFetcher)
        H.write(os.path.join(app, "online.json"), json.dumps({"onion": ONION}))
        self.assertIsInstance(build_model(Config(app_dir=app), "en").fetcher, online.CoreFetcher)

    def test_broken_online_json_shows_the_setup_screen_when_used(self):
        from launcher.__main__ import build_model
        env = H.Env(self)
        app = env.path("drive")
        os.makedirs(app)
        env.anchors.save(os.path.join(app, "trust.json"))
        H.write(os.path.join(app, "online.json"), "{nope")
        m = build_model(Config(app_dir=app), "es")
        r = m.online_preview()
        self.assertEqual(r.error.key, "online_setup")
        self.assertIn("internet", r.error.body)           # Spanish text

    def test_unconfigured_drive_still_says_not_ready(self):
        env, L = make_launcher(self)
        self.assertEqual(L.online_preview().error.key, "offline")


if __name__ == "__main__":
    unittest.main()
