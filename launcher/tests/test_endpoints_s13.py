"""Launcher side: the endpoints list in the adapter, backup-server notes in the preview, the warning and
confirmation for clearnet backup servers in both languages, the Python 3.8 rule, and Tor-blocked direct fallback.
Fakes only (fake onion, routing fake SOCKS proxy, local TLS server with a throwaway certificate, fake Tor)."""
import functools
import json
import os
import ssl
import tempfile
import threading
import time
import unittest

from launcher.tests.support import H, make_launcher
from launcher import online, strings
from launcher.errors_map import OnlineSettingsProblem, describe_error
from launcher.model import AskBroker, Translator
from libsync import endpoints as ep
from libsync.errors import BadSignature
from fetch import socks5
from fetch.errors import AllTransportsFailed, NetworkError
from fetch_tests.servers import FakeOnion
from fetch_tests.servers_s13 import (FAKE_KEY_BODY, MIRROR, Publisher, RoutedSocks, TlsMirror, auth_line, make_cert,
                                     need_openssl, onion)

try:
    import tkinter as tk
    _r = tk.Tk()
    _r.destroy()
    HAVE_DISPLAY = True
except Exception:
    HAVE_DISPLAY = False


class FakeTor(object):
    def __init__(self, socks_port=None, fail=None):
        self.socks_port, self.fail, self.stopped = socks_port, fail, 0

    @property
    def socks_address(self):
        return ("127.0.0.1", self.socks_port)

    def start_with_fallback(self, bridges=None, progress=None, cancel=None, **kw):
        if self.fail:
            raise self.fail
        return "direct"

    def stop(self):
        self.stopped += 1


class Base(unittest.TestCase):
    def setUp(self):
        self.env = H.Env(self)
        self.pack = self.env.build(version=50)
        self.A, self.B = FakeOnion(self, self.pack), FakeOnion(self, self.pack)
        self.mirror = self.ctx = None
        self.direct_log = []

    def tls_mirror(self):
        need_openssl(self)
        d = tempfile.mkdtemp(prefix="s13-tls-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        cert, key = make_cert(d)
        self.mirror = TlsMirror(self, self.pack, cert, key)
        self.ctx = ssl.create_default_context(cafile=cert)

    def direct(self, host, port, timeout=30):
        import socket
        self.direct_log.append((host, port))
        return socket.create_connection(("127.0.0.1", self.mirror.port))

    def launcher(self, routes, settings=None, lib_endpoints=None, lang="en", python_version=None, tor=None, **kw):
        self.proxy = RoutedSocks(self, routes)
        env, L = make_launcher(self, env=self.env, lang=lang)
        os.makedirs(L.config.library, exist_ok=True)
        self.pub = Publisher(self.env, L.config.library)
        if lib_endpoints is not None:
            self.pub.signed(1, endpoints=lib_endpoints)
        s = {"onion": onion(0)}
        s.update(settings or {})
        kw.setdefault("connect", None if tor else functools.partial(socks5.connect, ("127.0.0.1", self.proxy.port)))
        if tor:
            os.makedirs(os.path.join(L.config.app_dir, online.AUTH_DIRNAME), exist_ok=True)
            H.write(os.path.join(L.config.app_dir, online.AUTH_DIRNAME, "old.auth_private"), "x:descriptor:x25519:y")
            H.write(os.path.join(L.config.app_dir, "Tor", online.tor_name()), "")
            kw["tor_factory"] = lambda **a: tor
        self.fetcher = online.CoreFetcher(L.config, s, anchors=self.env.anchors, now=H.NOW, sleep=lambda s: None,
                                          backoff=0, python_version=python_version or (3, 12, 0), direct_connect=self.direct,
                                          tls=self.ctx, **kw)
        L.fetcher = self.fetcher
        return L

    def answer_in_background(self, L, yes):
        """What the Tk thread does: take the question from the broker and answer it."""
        asked = []

        def loop():
            end = time.time() + 20
            while time.time() < end:
                r = L.broker.take()
                if r is not None:
                    asked.append((r.kind, r.host))
                    r.answer(yes)
                time.sleep(0.01)
        t = threading.Thread(target=loop)
        t.daemon = True
        t.start()
        return asked

    def text(self, r):
        return "\n".join(r.value.view.lines)


class Notes(Base):
    def test_a_verified_list_is_used_first_and_a_conflict_with_online_json_is_reported_in_both_languages(self):
        for lang, word in (("en", "signed server list"), ("es", "lista firmada")):
            self.setUp()
            L = self.launcher({onion(0): self.A.port, onion(1): self.B.port}, lang=lang,
                              lib_endpoints=[{"kind": "onion", "host": onion(1)}])
            r = L.online_preview()
            self.assertTrue(r.ok, r.error and r.error.detail)
            self.assertIn(word, self.text(r))
            self.assertEqual(self.fetcher.endpoint_notes[0][0], "conflict")
            self.assertEqual(set(h for h, _p in self.proxy.connects), {onion(1)})      # the signed list won
            self.assertEqual(self.A.requests, [])
            self.assertFalse(self.fetcher.on_backup)

    def test_a_refused_list_is_reported_and_the_update_goes_on_with_online_json(self):
        L = self.launcher({onion(0): self.A.port})
        self.pub.signed(1, signer="signing", endpoints=[{"kind": "onion", "host": onion(5)}])
        r = L.online_preview()
        self.assertTrue(r.ok)
        self.assertIn("was not accepted", self.text(r))
        self.assertEqual(self.fetcher.endpoint_notes[0][0], "refused")
        self.assertEqual(set(h for h, _p in self.proxy.connects), {onion(0)})

    def test_a_backup_server_is_named_in_the_preview_and_slow_mode_is_flagged(self):
        L = self.launcher({onion(1): self.B.port}, lib_endpoints=[{"kind": "onion", "host": onion(0)},
                                                                  {"kind": "onion", "host": onion(1)}])
        r = L.online_preview()
        self.assertTrue(r.ok, r.error and r.error.detail)
        t = self.text(r)
        self.assertIn("backup server: another hidden server", t)
        self.assertIn("Slow mode is made for the main hidden server", t)
        self.assertTrue(r.value.backup)
        self.assertTrue(self.fetcher.on_backup)

    def test_nothing_is_said_when_the_main_server_works(self):
        L = self.launcher({onion(0): self.A.port})
        t = self.text(L.online_preview())
        self.assertNotIn("backup", t)
        self.assertNotIn("not accepted", t)

    def test_a_delivered_client_key_lands_in_client_auth_and_nowhere_near_the_screen(self):
        h = onion(0)
        L = self.launcher({h: self.A.port}, lib_endpoints=[{"kind": "onion", "host": h, "auth": auth_line(h)}])
        r = L.online_preview()
        self.assertTrue(r.ok)
        d = os.path.join(L.config.app_dir, online.AUTH_DIRNAME)
        self.assertEqual(os.listdir(d), [ep.auth_filename(h)])
        self.assertNotIn(FAKE_KEY_BODY, self.text(r))
        self.assertNotIn(FAKE_KEY_BODY, repr(self.fetcher.endpoint_notes))

    def test_the_spanish_backup_texts_exist_and_match_the_english_fields(self):
        for kind in ep.KINDS:
            self.assertTrue(strings.ES["endpoint.where." + kind])


class Clearnet(Base):
    def kinds(self, *k):
        return [{"kind": "onion", "host": onion(0)}] + [{"kind": x, "host": MIRROR} for x in k]

    def test_the_user_says_yes_and_the_mirror_is_reached_through_tor_after_the_onion_failed(self):
        self.tls_mirror()
        L = self.launcher({MIRROR: self.mirror.port}, lib_endpoints=self.kinds("clearnet-via-tor"))
        asked = self.answer_in_background(L, True)
        r = L.online_preview()
        self.assertTrue(r.ok, r.error and r.error.detail)
        self.assertEqual(asked, [("clearnet-via-tor", MIRROR)])
        self.assertIn(onion(0), [h for h, _p in self.proxy.connects])
        self.assertLess(self.proxy.connects.index((onion(0), 80)), self.proxy.connects.index((MIRROR, 443)))
        self.assertIn("reached through Tor", self.text(r))
        self.assertEqual(self.direct_log, [])

    def test_the_user_says_no_and_nothing_connects(self):
        self.tls_mirror()
        L = self.launcher({MIRROR: self.mirror.port}, lib_endpoints=self.kinds("clearnet-via-tor", "clearnet-direct"))
        asked = self.answer_in_background(L, False)
        r = L.online_preview()
        self.assertFalse(r.ok)
        self.assertEqual(r.error.key, "offline")
        self.assertEqual([k for k, _h in asked], ["clearnet-via-tor", "clearnet-direct"])
        self.assertNotIn((MIRROR, 443), self.proxy.connects)
        self.assertEqual((self.mirror.requests, self.direct_log), ([], []))

    def test_direct_connections_do_not_use_tor_and_are_asked_for_separately(self):
        self.tls_mirror()
        L = self.launcher({}, lib_endpoints=self.kinds("clearnet-direct"))
        asked = self.answer_in_background(L, True)
        r = L.online_preview()
        self.assertTrue(r.ok, r.error and r.error.detail)
        self.assertEqual(asked, [("clearnet-direct", MIRROR)])
        self.assertEqual(set(self.direct_log), {(MIRROR, 443)})
        self.assertIn("without Tor", self.text(r))

    def test_the_cancel_button_answers_no_to_a_waiting_question(self):
        self.tls_mirror()
        L = self.launcher({MIRROR: self.mirror.port}, lib_endpoints=self.kinds("clearnet-via-tor"))
        from launcher.model import CancelToken
        tok = CancelToken()
        threading.Timer(0.3, tok.set).start()
        r = L.online_preview(cancel=tok.is_set)
        self.assertFalse(r.ok)
        self.assertEqual(self.mirror.requests, [])

    def test_python_3_8_keeps_clearnet_off_so_nobody_is_asked(self):
        self.tls_mirror()
        L = self.launcher({MIRROR: self.mirror.port}, lib_endpoints=self.kinds("clearnet-via-tor", "clearnet-direct"),
                          python_version=(3, 8, 18))
        self.assertFalse(self.fetcher.clearnet)
        asked = self.answer_in_background(L, True)
        r = L.online_preview()
        self.assertFalse(r.ok)
        self.assertEqual(asked, [])
        self.assertEqual((self.mirror.requests, self.direct_log), ([], []))

    def test_python_3_8_with_the_operator_switch_on_asks_like_any_other(self):
        self.tls_mirror()
        L = self.launcher({MIRROR: self.mirror.port}, settings={"clearnet": True},
                          lib_endpoints=self.kinds("clearnet-via-tor"), python_version=(3, 8, 18))
        self.assertTrue(self.fetcher.clearnet)
        asked = self.answer_in_background(L, True)
        self.assertTrue(L.online_preview().ok)
        self.assertEqual(len(asked), 1)

    def test_the_operator_can_switch_clearnet_off_on_a_new_python(self):
        self.tls_mirror()
        L = self.launcher({MIRROR: self.mirror.port}, settings={"clearnet": False},
                          lib_endpoints=self.kinds("clearnet-via-tor"), python_version=(3, 12, 3))
        self.assertFalse(self.fetcher.clearnet)

    def test_the_clearnet_setting_must_be_true_or_false(self):
        for v in ("yes", 1, [], {}):
            with self.assertRaises(OnlineSettingsProblem):
                online.clearnet_setting({"clearnet": v})
        self.assertIsNone(online.clearnet_setting({}))
        self.assertIs(online.clearnet_setting({"clearnet": True}), True)

    def test_tor_that_cannot_start_leaves_a_direct_mirror_after_the_question(self):
        self.tls_mirror()
        tor = FakeTor(fail=AllTransportsFailed([("direct", "blocked")]))
        L = self.launcher({}, lib_endpoints=self.kinds("clearnet-via-tor", "clearnet-direct"), tor=tor)
        asked = self.answer_in_background(L, True)
        r = L.online_preview()
        self.assertTrue(r.ok, r.error and r.error.detail)
        self.assertEqual(asked, [("clearnet-direct", MIRROR)])
        self.assertEqual(self.proxy.connects, [])

    def test_tor_that_cannot_start_with_no_direct_mirror_is_the_old_offline_error(self):
        tor = FakeTor(fail=AllTransportsFailed([("direct", "blocked")]))
        L = self.launcher({}, lib_endpoints=self.kinds("clearnet-via-tor"), tor=tor)
        r = L.online_preview()
        self.assertFalse(r.ok)
        self.assertEqual(r.error.key, "offline")

    def test_tor_that_cannot_start_on_python_3_8_never_uses_direct(self):
        tor = FakeTor(fail=AllTransportsFailed([("direct", "blocked")]))
        L = self.launcher({}, lib_endpoints=self.kinds("clearnet-direct"), tor=tor, python_version=(3, 8, 0))
        asked = self.answer_in_background(L, True)
        self.assertFalse(L.online_preview().ok)
        self.assertEqual(asked, [])


class Words(unittest.TestCase):
    def test_each_warning_names_who_sees_what_in_both_languages(self):
        for lang in strings.LANGS:
            t = Translator(lang)
            via = t("clearnet.ask.clearnet-via-tor", host=MIRROR)
            direct = t("clearnet.ask.clearnet-direct", host=MIRROR)
            for text in (via, direct):
                self.assertIn(MIRROR, text)
            self.assertNotEqual(via, direct)
        en, es = Translator("en"), Translator("es")
        via, direct = en("clearnet.ask.clearnet-via-tor", host="h.example"), en("clearnet.ask.clearnet-direct", host="h.example")
        self.assertIn("cannot see where you are", via)
        self.assertIn("last Tor relay", via)
        self.assertIn("see which files you ask for", via)
        self.assertIn("Tor will NOT be used", direct)
        self.assertIn("internet address", direct)
        self.assertIn("internet provider", direct)
        self.assertIn("server's name", direct)                      # DNS lookup and the TLS server name
        self.assertIn("looked up", direct)
        self.assertIn("proveedor de internet", es("clearnet.ask.clearnet-direct", host="h"))
        self.assertIn("NO se usará Tor", es("clearnet.ask.clearnet-direct", host="h"))
        self.assertIn("último relé", es("clearnet.ask.clearnet-via-tor", host="h"))
        self.assertIn("nombre del servidor", es("clearnet.ask.clearnet-direct", host="h"))

    def test_no_text_claims_more_than_it_knows(self):
        for lang in strings.LANGS:
            for k, v in strings.TABLES[lang].items():
                if k.startswith("clearnet.") or k.startswith("online.backup"):
                    low = v.lower()
                    for bad in ("anonym", "anónim", "safe", "seguro de que", "untraceable", "invisible"):
                        self.assertNotIn(bad, low, (lang, k))

    def test_a_refused_list_error_has_a_screen_in_both_languages(self):
        for lang in strings.LANGS:
            ev = describe_error(ep.EndpointsRefused("The server list was not accepted: x"), Translator(lang))
            self.assertEqual(ev.key, "endpoints")
            self.assertTrue(ev.title and ev.body and ev.hint)

    def test_the_model_builds_the_warning_screen_text(self):
        env, L = make_launcher(self)
        for lang in strings.LANGS:
            L.set_language(lang)
            title, lines, yes, no = L.clearnet_text("clearnet-direct", MIRROR)
            self.assertTrue(title and yes and no and yes != no)
            self.assertIn(MIRROR, "\n".join(lines))


class Broker(unittest.TestCase):
    def test_a_question_waits_for_the_answer_and_is_handed_out_once(self):
        b = AskBroker()
        out = []
        t = threading.Thread(target=lambda: out.append(b.ask("clearnet-direct", MIRROR)))
        t.start()
        for _ in range(200):
            r = b.take()
            if r:
                break
            time.sleep(0.01)
        self.assertEqual((r.kind, r.host), ("clearnet-direct", MIRROR))
        self.assertIsNone(b.take())
        self.assertEqual(out, [])
        r.answer(True)
        t.join(5)
        self.assertEqual(out, [True])

    def test_cancel_means_no(self):
        flag = []
        b = AskBroker()
        threading.Timer(0.1, lambda: flag.append(1)).start()
        self.assertFalse(b.ask("clearnet-direct", MIRROR, cancel=lambda: bool(flag), poll=0.01))


@unittest.skipUnless(HAVE_DISPLAY, "no display: the Tk warning dialog is not constructed")
class Dialog(unittest.TestCase):
    def test_the_app_asks_with_the_warning_and_only_connect_means_yes(self):
        from launcher.app import App
        env, L = make_launcher(self)
        root = tk.Tk()
        try:
            app = App(L, root)
            seen, answer = [], [None]

            def fake_message(lines, icon="ok", title=None, parent=None, buttons=None, choice=None):
                seen.append((lines, [b[0] for b in buttons]))
                return answer[0]
            app.message = fake_message
            for a, want in ((True, True), (False, False), (None, False)):
                answer[0] = a
                self.assertIs(app.ask_clearnet("clearnet-direct", MIRROR), want)
            lines, labels = seen[0]
            self.assertEqual(labels, ["Do not connect", "Connect"])
            self.assertIn(MIRROR, "\n".join(lines))
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
