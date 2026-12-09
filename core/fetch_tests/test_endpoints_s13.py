"""Client side: loading and remembering the root-signed endpoints file, fallbacks, client-key delivery,
TLS for clearnet kinds, and the fetcher moving between endpoints. Local fakes only: fake onion servers, a routing
fake SOCKS proxy, a local TLS server with a throwaway certificate. Nothing here says anything about real Tor."""
import functools
import json
import logging
import os
import re
import ssl
import stat
import tempfile
import unittest

from tests.helpers import Env, NOW, SYSTEM, read, write
from libsync import check, endpoints as ep, state
from libsync.util import canonical
from fetch import endpoints as client
from fetch import socks5
from fetch.downloader import SWITCH_RETRIES, Fetcher
from fetch.errors import HashMismatch, NetworkError
from fetch.httpget import Transport
from .base import BIG, BIG_COL, ONION, big_source
from .servers import FakeOnion
from .servers_s13 import (FAKE_KEY_BODY, MIRROR, Publisher, RoutedSocks, TlsMirror, auth_line, doc, make_cert,
                          need_openssl, onion, sign)
from .test_blocks_s11b import SIZE, Onion, flip, make_data

LATER = NOW + 100 * 86400
ONION_RE = re.compile(r"^ep-[a-z2-7]{16}\.auth_private$")


class World(unittest.TestCase):
    """A library, a publisher that imports signed releases into it, and an auth folder."""

    def setUp(self):
        self.env = Env(self)
        self.lib = self.env.lib()
        self.pub = Publisher(self.env, self.lib)
        self.auth = self.env.path("ClientAuth")

    def resolve(self, online=None, now=NOW, auth=True):
        return client.resolve(self.lib, self.env.anchors, online_onion=online if online is not False else None,
                              auth_dir=self.auth if auth else None, now=now)

    def hosts(self, r):
        return [e.host for e in r.endpoints]

    def codes(self, r):
        return [c for c, _t in r.notes]


class Loading(World):
    def test_no_file_means_online_json_only_and_nothing_is_written(self):
        r = self.resolve(online=onion(9))
        self.assertEqual(self.hosts(r), [onion(9)])
        self.assertEqual(r.notes, [])
        self.assertFalse(os.path.exists(client._state_path(self.lib)))
        self.assertFalse(os.path.exists(self.auth))

    def test_valid_root_signed_file_is_accepted_and_used_first(self):
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": onion(0)}, {"kind": "onion", "host": onion(1)}])
        r = self.resolve(online=onion(0))
        self.assertEqual(self.hosts(r), [onion(0), onion(1)])
        self.assertEqual(r.notes, [])
        self.assertEqual(r.serial, 1)
        self.assertEqual(client.load_memory(self.lib).serial, 1)

    def test_backup_root_signed_file_is_accepted(self):
        self.pub.signed(1, signer="backup", endpoints=[{"kind": "onion", "host": onion(2)}])
        self.assertEqual(self.hosts(self.resolve(online=onion(2))), [onion(2)])

    def test_delegated_key_signed_file_is_refused_and_changes_nothing(self):
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": onion(1)}])
        before = read(client._state_path(self.lib)) if os.path.exists(client._state_path(self.lib)) else None
        self.resolve(online=onion(0))
        self.pub.signed(2, signer="signing", endpoints=[{"kind": "onion", "host": onion(5), "auth": auth_line(onion(5))}])
        r = self.resolve(online=onion(0))
        self.assertEqual(self.codes(r), ["refused", "conflict"])
        self.assertIn("main key", r.notes[0][1])
        self.assertNotIn(onion(5), self.hosts(r))
        self.assertEqual(self.hosts(r), [onion(1), onion(0)])        # the accepted list, then online.json's address
        self.assertEqual(r.serial, 1)
        self.assertFalse(os.path.exists(os.path.join(self.auth, ep.auth_filename(onion(5)))))
        self.assertIsNotNone(client.load_memory(self.lib).sha)
        self.assertNotEqual(before, read(client._state_path(self.lib)))   # memory is from the first accepted list only

    def test_delegated_key_signed_first_file_leaves_online_json_alone(self):
        self.pub.signed(1, signer="signing")
        r = self.resolve(online=onion(0))
        self.assertEqual((self.hosts(r), self.codes(r)), ([onion(0)], ["refused"]))
        self.assertFalse(os.path.exists(client._state_path(self.lib)))

    def test_a_file_that_changed_after_import_is_refused(self):
        self.pub.signed(1)
        write(os.path.join(self.lib, "System", "endpoints.json"), canonical(doc(9, LATER, [{"kind": "onion", "host": onion(7)}])))
        r = self.resolve(online=onion(0))
        self.assertEqual(self.codes(r), ["refused"])
        self.assertIn("changed", r.notes[0][1])
        self.assertEqual(self.hosts(r), [onion(0)])

    def test_missing_signature_file_is_refused(self):
        self.pub.publish(canonical(doc(1, LATER)), None)
        r = self.resolve(online=onion(0))
        self.assertEqual(self.codes(r), ["refused"])
        self.assertIn("no signature", r.notes[0][1])

    def test_replayed_lower_serial_is_refused_and_the_newer_list_stays(self):
        self.pub.signed(5, endpoints=[{"kind": "onion", "host": onion(5)}])
        self.resolve()
        self.pub.signed(3, endpoints=[{"kind": "onion", "host": onion(3)}])
        r = self.resolve()
        self.assertEqual(self.codes(r), ["refused"])
        self.assertIn("older", r.notes[0][1])
        self.assertEqual((self.hosts(r), r.serial), ([onion(5)], 5))

    def test_the_same_serial_with_different_content_is_refused(self):
        self.pub.signed(5, endpoints=[{"kind": "onion", "host": onion(5)}])
        self.resolve()
        self.pub.signed(5, endpoints=[{"kind": "onion", "host": onion(6)}])
        r = self.resolve()
        self.assertEqual(self.codes(r), ["refused"])
        self.assertEqual(self.hosts(r), [onion(5)])

    def test_the_same_file_loaded_again_is_fine(self):
        self.pub.signed(5, endpoints=[{"kind": "onion", "host": onion(5)}])
        self.resolve()
        r = self.resolve()
        self.assertEqual((self.codes(r), self.hosts(r)), ([], [onion(5)]))

    def test_an_expired_file_is_refused_and_the_remembered_list_stays(self):
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": onion(1)}], expires=NOW + 10)
        self.resolve()
        r = self.resolve(now=NOW + 11)
        self.assertEqual(self.codes(r), ["refused"])
        self.assertIn("expired", r.notes[0][1])
        self.assertEqual(self.hosts(r), [onion(1)])

    def test_malformed_oversized_http_and_unknown_kind_files_are_refused_with_plain_messages(self):
        good = {"kind": "onion", "host": onion(1)}
        for n, d in enumerate((
                {"nonsense": 1},
                {"format": 1, "serial": 1, "expires": LATER, "endpoints": [dict(good, pad="x" * ep.MAX_BYTES)]},
                doc(1, LATER, [{"kind": "clearnet-direct", "host": MIRROR, "port": 80}]),
                doc(1, LATER, [{"kind": "clearnet-via-tor", "host": "http://" + MIRROR}]),
                doc(1, LATER, [{"kind": "carrier-pigeon", "host": MIRROR}]))):
            data = canonical(d)
            self.pub.publish(data, sign(self.env, "root", data))
            r = self.resolve(online=onion(0))
            self.assertEqual((self.codes(r), self.hosts(r)), (["refused"], [onion(0)]), n)
            self.assertTrue(r.notes[0][1].startswith("The server list was not accepted"), r.notes[0][1])

    def test_garbage_in_the_signature_file_is_refused(self):
        self.pub.publish(canonical(doc(1, LATER)), b"\x00" * 64)
        self.assertEqual(self.codes(self.resolve()), ["refused"])

    def test_kinds_are_tried_onion_first_whatever_the_file_order(self):
        self.pub.signed(1, endpoints=[{"kind": "clearnet-direct", "host": MIRROR}, {"kind": "clearnet-via-tor", "host": MIRROR},
                                      {"kind": "onion", "host": onion(1)}, {"kind": "onion", "host": onion(2)}])
        self.assertEqual([e.kind for e in self.resolve().endpoints],
                         ["onion", "onion", "clearnet-via-tor", "clearnet-direct"])
        self.assertEqual(self.hosts(self.resolve())[:2], [onion(1), onion(2)])


class Fallbacks(World):
    def test_old_endpoints_stay_as_fallbacks_after_a_new_list(self):
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": onion(0)}, {"kind": "clearnet-via-tor", "host": MIRROR}])
        self.resolve()
        self.pub.signed(2, endpoints=[{"kind": "onion", "host": onion(1)}])
        r = self.resolve()
        self.assertEqual([(e.kind, e.host) for e in r.endpoints],
                         [("onion", onion(1)), ("onion", onion(0)), ("clearnet-via-tor", MIRROR)])

    def test_fallbacks_are_capped_at_five_and_the_oldest_is_dropped(self):
        for i in range(8):
            self.pub.signed(i + 1, endpoints=[{"kind": "onion", "host": onion(i)}])
            r = self.resolve()
        self.assertEqual(self.hosts(r), [onion(7), onion(6), onion(5), onion(4), onion(3), onion(2)])
        self.assertEqual(len(client.load_memory(self.lib).fallbacks), client.MAX_FALLBACKS)

    def test_a_bad_list_never_leaves_a_client_with_nothing(self):
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": onion(1)}])
        self.resolve()
        for signer in ("signing", "rogue_root"):
            self.pub.signed(2, signer=signer, endpoints=[{"kind": "onion", "host": onion(8)}])
            self.assertEqual(self.hosts(self.resolve()), [onion(1)])

    def test_an_endpoint_that_returns_is_not_listed_twice(self):
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": onion(0)}])
        self.resolve()
        self.pub.signed(2, endpoints=[{"kind": "onion", "host": onion(1)}])
        self.resolve()
        self.pub.signed(3, endpoints=[{"kind": "onion", "host": onion(0)}])
        self.assertEqual(self.hosts(self.resolve()), [onion(0), onion(1)])

    def test_a_damaged_memory_file_is_ignored(self):
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": onion(1)}])
        self.resolve()
        write(client._state_path(self.lib), b"{not json")
        self.assertEqual(self.hosts(self.resolve(online=onion(0))), [onion(1), onion(0)])   # re-read from the library file
        write(client._state_path(self.lib), json.dumps({"format": 1, "serial": 1, "sha": None, "fallbacks": [],
                                                       "current": [{"kind": "onion", "host": "bad", "port": 80}]}))
        self.assertEqual(client.load_memory(self.lib).current, [])


class OnlineJson(World):
    def test_online_json_never_silently_overrides_a_verified_list_and_the_conflict_is_reported(self):
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": onion(1)}])
        r = self.resolve(online=onion(0))
        self.assertEqual(self.hosts(r), [onion(1), onion(0)])
        self.assertEqual(self.codes(r), ["conflict"])
        self.assertIn("signed server list", r.notes[0][1])

    def test_no_conflict_when_online_json_agrees(self):
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": onion(1)}, {"kind": "onion", "host": onion(0)}])
        r = self.resolve(online=onion(0))
        self.assertEqual((self.codes(r), self.hosts(r)), ([], [onion(1), onion(0)]))

    def test_a_refused_list_does_not_make_online_json_win_over_the_remembered_one(self):
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": onion(1)}])
        self.resolve(online=onion(1))
        self.pub.signed(2, signer="signing", endpoints=[{"kind": "onion", "host": onion(4)}])
        r = self.resolve(online=onion(0))
        self.assertEqual(self.hosts(r), [onion(1), onion(0)])
        self.assertEqual(sorted(self.codes(r)), ["conflict", "refused"])


class ClientKeys(World):
    def lines(self):
        return sorted(os.listdir(self.auth)) if os.path.isdir(self.auth) else []

    def test_a_key_from_a_verified_file_is_written_under_the_fixed_name_and_nowhere_else(self):
        h = onion(3)
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": h, "auth": auth_line(h)}])
        r = self.resolve()
        self.assertEqual(r.keys_written, 1)
        self.assertEqual(self.lines(), ["ep-dddddddddddddddd.auth_private"])
        self.assertRegex(self.lines()[0], ONION_RE)
        path = os.path.join(self.auth, self.lines()[0])
        self.assertEqual(read(path), (auth_line(h) + "\n").encode())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual([n for n in os.listdir(self.env.tmp) if n.endswith(".auth_private")], [])

    def test_the_key_file_is_a_single_line_in_the_expected_format(self):
        h = onion(3)
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": h, "auth": auth_line(h)}])
        self.resolve()
        text = read(os.path.join(self.auth, self.lines()[0])).decode()
        self.assertRegex(text, r"^[a-z2-7]{56}:descriptor:x25519:[A-Z2-7]{52}\n$")
        self.assertEqual(text.count("\n"), 1)

    def test_nothing_is_written_from_a_refused_file(self):
        h = onion(3)
        for signer in ("signing", "rogue_root"):
            self.pub.signed(1, signer=signer, endpoints=[{"kind": "onion", "host": h, "auth": auth_line(h)}])
            self.resolve()
            self.assertEqual(self.lines(), [])
        self.pub.signed(1, expires=NOW - 1, endpoints=[{"kind": "onion", "host": h, "auth": auth_line(h)}])
        self.resolve()
        self.assertEqual(self.lines(), [])

    def test_nothing_is_written_without_an_auth_folder_argument(self):
        h = onion(3)
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": h, "auth": auth_line(h)}])
        self.assertEqual(self.resolve(auth=False).keys_written, 0)
        self.assertFalse(os.path.exists(self.auth))

    def test_a_rotated_key_replaces_the_file_of_the_same_address_and_an_unchanged_one_is_left_alone(self):
        h = onion(3)
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": h, "auth": auth_line(h)}])
        self.resolve()
        path = os.path.join(self.auth, self.lines()[0])
        os.utime(path, (1, 1))
        self.assertEqual(self.resolve().keys_written, 0)
        self.assertEqual(os.stat(path).st_mtime, 1)
        new = auth_line(h, "B" * 51 + "Q")
        self.pub.signed(2, endpoints=[{"kind": "onion", "host": h, "auth": new}])
        self.assertEqual(self.resolve().keys_written, 1)
        self.assertEqual(self.lines(), ["ep-dddddddddddddddd.auth_private"])
        self.assertEqual(read(path), (new + "\n").encode())

    def test_a_deleted_key_file_comes_back_from_the_remembered_verified_file(self):
        h = onion(3)
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": h, "auth": auth_line(h)}])
        self.resolve()
        os.remove(os.path.join(self.auth, self.lines()[0]))
        self.assertEqual(self.resolve().keys_written, 1)

    def test_a_key_for_another_address_gets_another_file_and_the_old_one_stays(self):
        a, b = onion(3), onion(4)
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": a, "auth": auth_line(a)}])
        self.resolve()
        self.pub.signed(2, endpoints=[{"kind": "onion", "host": b, "auth": auth_line(b, "C" * 51 + "A")}])
        self.resolve()
        self.assertEqual(self.lines(), ["ep-dddddddddddddddd.auth_private", "ep-eeeeeeeeeeeeeeee.auth_private"])

    def test_a_key_line_with_path_tricks_never_reaches_the_disk(self):
        h = onion(3)
        for bad in ("../../x:descriptor:x25519:" + FAKE_KEY_BODY, auth_line(h) + "\n../../evil",
                    auth_line(h) + "/../../evil", auth_line(onion(5))):
            data = canonical(doc(1, LATER, [{"kind": "onion", "host": h, "auth": bad}]))
            self.pub.publish(data, sign(self.env, "root", data))
            self.assertEqual(self.codes(self.resolve()), ["refused"])
        self.assertEqual(self.lines(), [])
        self.assertTrue(all(ONION_RE.match(ep.auth_filename(onion(i))) for i in range(26)))

    def test_the_key_is_never_logged_shown_or_remembered(self):
        h = onion(3)
        records = []

        class Grab(logging.Handler):
            def emit(self, rec):
                records.append(rec.getMessage())
        handler, root = Grab(), logging.getLogger()
        root.addHandler(handler)
        old = root.level
        root.setLevel(1)
        self.addCleanup(root.removeHandler, handler)
        self.addCleanup(root.setLevel, old)
        self.pub.signed(1, endpoints=[{"kind": "onion", "host": h, "auth": auth_line(h)}])
        r = self.resolve()
        self.pub.signed(2, signer="signing", endpoints=[{"kind": "onion", "host": h, "auth": auth_line(h)}])
        r2 = self.resolve()
        seen = [repr(r.endpoints), repr(r2.endpoints), repr(r.notes), repr(r2.notes), " ".join(records),
                read(client._state_path(self.lib)).decode()]
        seen += [str(e) for e in r.endpoints] + [repr(x) for x in r.endpoints]
        for text in seen:
            self.assertNotIn(FAKE_KEY_BODY, text)


class Rule38(unittest.TestCase):
    def test_clearnet_is_off_by_default_on_python_3_8_and_on_from_3_9(self):
        self.assertFalse(client.clearnet_allowed((3, 8, 18)))
        self.assertFalse(client.clearnet_allowed((3, 8, 0)))
        self.assertFalse(client.clearnet_allowed((3, 7, 9)))
        self.assertTrue(client.clearnet_allowed((3, 9, 0)))
        self.assertTrue(client.clearnet_allowed((3, 12, 3)))

    def test_the_operator_can_switch_it_either_way_in_online_json(self):
        self.assertTrue(client.clearnet_allowed((3, 8, 18), override=True))
        self.assertFalse(client.clearnet_allowed((3, 12, 3), override=False))

    def test_without_an_injected_version_the_running_interpreter_decides(self):
        import sys
        self.assertEqual(client.clearnet_allowed(), sys.version_info[:2] >= (3, 9))


class Tls(unittest.TestCase):
    def setUp(self):
        need_openssl(self)
        self.env = Env(self)
        self.pack = self.env.build()
        d = tempfile.mkdtemp(prefix="s13-tls-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        self.cert, key = make_cert(d)
        self.mirror = TlsMirror(self, self.pack, self.cert, key)
        self.ctx = ssl.create_default_context(cafile=self.cert)

    def connect(self, host, port):
        import socket
        self.asked = getattr(self, "asked", []) + [(host, port)]
        return socket.create_connection(("127.0.0.1", self.mirror.port))

    def test_https_get_over_a_connection_with_name_and_certificate_checked(self):
        t = Transport(MIRROR, 443, self.connect, self.ctx)
        r = t.open("/manifest.json")
        try:
            self.assertEqual(r.status, 200)
            self.assertEqual(r.read(10), read(os.path.join(self.pack, "manifest.json"))[:10])
        finally:
            r.close()
        self.assertEqual(self.asked, [(MIRROR, 443)])
        self.assertEqual(self.mirror.requests[0][1]["host"], MIRROR)                 # no :443 on the Host line
        self.assertEqual(sorted(self.mirror.requests[0][1]), ["accept-encoding", "connection", "host"])

    def test_an_untrusted_certificate_is_refused_before_any_request_is_sent(self):
        t = Transport(MIRROR, 443, self.connect, ssl.create_default_context())
        with self.assertRaises(NetworkError) as cm:
            t.open("/manifest.json")
        self.assertIn("certificate was not accepted", str(cm.exception))
        self.assertEqual(self.mirror.requests, [])

    def test_a_certificate_for_another_name_is_refused(self):
        t = Transport("other.example.org", 443, self.connect, self.ctx)
        with self.assertRaises(NetworkError):
            t.open("/manifest.json")
        self.assertEqual(self.mirror.requests, [])

    def test_a_server_that_only_speaks_plain_http_gets_nothing_sent_to_it(self):
        plain = FakeOnion(self, self.pack)
        t = Transport(MIRROR, 443, lambda h, p: __import__("socket").create_connection(("127.0.0.1", plain.port)), self.ctx)
        with self.assertRaises(NetworkError):
            t.open("/manifest.json")
        self.assertEqual(plain.requests, [])

    def test_onion_transport_stays_plain_http(self):
        plain = FakeOnion(self, self.pack)
        t = Transport(ONION, 80, lambda h, p: __import__("socket").create_connection(("127.0.0.1", plain.port)))
        r = t.open("/manifest.json")
        r.close()
        self.assertEqual(plain.requests[0][1]["host"], ONION)


class Switching(unittest.TestCase):
    """Three onion-style servers (A, B) and a TLS mirror, all serving the same sample pack."""

    def setUp(self):
        self.env = Env(self)
        self.pack = self.env.build()
        self.lib = self.env.lib()
        self.A, self.B = FakeOnion(self, self.pack), FakeOnion(self, self.pack)
        self.sleeps, self.asked = [], []
        self.answer = True
        self.mirror = self.direct_calls = None

    def mirror_up(self):
        need_openssl(self)
        d = tempfile.mkdtemp(prefix="s13-tls-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        cert, key = make_cert(d)
        self.mirror = TlsMirror(self, self.pack, cert, key)
        self.ctx = ssl.create_default_context(cafile=cert)
        return self.mirror

    def socks(self, **routes):
        self.proxy = RoutedSocks(self, routes)
        return self.proxy

    def fetcher(self, endpoints, confirm="default", clearnet=True, direct=None, **kw):
        self.direct_log = []

        def direct_connect(host, port):
            import socket
            self.direct_log.append((host, port))
            return socket.create_connection(("127.0.0.1", self.mirror.port))
        if confirm == "default":
            def confirm(kind, e):
                self.asked.append(kind)
                return self.answer
        kw.setdefault("tls", getattr(self, "ctx", None))
        return Fetcher(self.lib, self.env.anchors, functools.partial(socks5.connect, ("127.0.0.1", self.proxy.port)),
                       endpoints[0].host, now=NOW, free_bytes=10 ** 9, reserve=0, sleep=self.sleeps.append,
                       endpoints=endpoints, confirm=confirm, clearnet=clearnet, direct_connect=direct or direct_connect, **kw)

    def eps(self, *spec):
        return [ep.Endpoint(k, h) for k, h in spec]

    def hosts_connected(self):
        return [h for h, _p in self.proxy.connects]

    def installed(self):
        self.assertTrue(check.verify_library(self.lib, self.env.anchors).clean)

    # -- onion to onion --
    def test_a_dead_first_onion_moves_to_the_second_after_one_retry(self):
        self.socks(**{onion(1): self.B.port})
        res = self.fetcher(self.eps(("onion", onion(0)), ("onion", onion(1)))).run()
        self.assertEqual(res.status, "imported")
        self.installed()
        h = self.hosts_connected()
        self.assertEqual(h[:1 + SWITCH_RETRIES], [onion(0)] * (1 + SWITCH_RETRIES))
        self.assertEqual(set(h[1 + SWITCH_RETRIES:]), {onion(1)})
        self.assertEqual(self.A.requests, [])
        self.assertTrue(self.B.requests)
        self.assertEqual(self.asked, [])
        self.assertEqual(len(self.sleeps), SWITCH_RETRIES)          # one short backoff, not three

    def test_the_last_endpoint_still_gets_the_full_retry_budget(self):
        self.socks()
        with self.assertRaises(NetworkError):
            self.fetcher(self.eps(("onion", onion(0)), ("onion", onion(1)))).run()
        self.assertEqual(self.hosts_connected(), [onion(0)] * 2 + [onion(1)] * 4)

    def test_a_single_endpoint_behaves_as_before(self):
        self.socks()
        with self.assertRaises(NetworkError):
            self.fetcher(self.eps(("onion", onion(0)))).run()
        self.assertEqual(self.hosts_connected(), [onion(0)] * 4)

    def test_a_working_first_endpoint_is_the_only_one_ever_used(self):
        self.socks(**{onion(0): self.A.port, onion(1): self.B.port})
        f = self.fetcher(self.eps(("onion", onion(0)), ("onion", onion(1))))
        f.run()
        self.assertEqual(set(self.hosts_connected()), {onion(0)})
        self.assertEqual((f.on_backup, f.endpoint.host), (False, onion(0)))

    def test_on_backup_is_set_after_a_switch(self):
        self.socks(**{onion(1): self.B.port})
        f = self.fetcher(self.eps(("onion", onion(0)), ("onion", onion(1))))
        f.fetch_metadata()
        self.assertEqual((f.on_backup, f.endpoint.host), (True, onion(1)))

    # -- clearnet only after every onion failed, and only when the user agrees --
    def test_clearnet_via_tor_comes_after_every_onion_and_only_after_confirmation(self):
        m = self.mirror_up()
        self.socks(**{MIRROR: m.port})
        f = self.fetcher(self.eps(("onion", onion(0)), ("onion", onion(1)), ("clearnet-via-tor", MIRROR)))
        res = f.run()
        self.assertEqual(res.status, "imported")
        self.installed()
        self.assertEqual(self.hosts_connected(), [onion(0)] * 2 + [onion(1)] * 2 + [MIRROR] * self.hosts_connected().count(MIRROR))
        self.assertIn((MIRROR, 443), self.proxy.connects)
        self.assertEqual(self.asked, ["clearnet-via-tor"])
        self.assertTrue(m.requests)
        self.assertEqual(self.direct_log, [])
        self.assertTrue(f.on_backup)

    def test_no_confirm_function_means_clearnet_is_never_used(self):
        m = self.mirror_up()
        self.socks(**{MIRROR: m.port})
        with self.assertRaises(NetworkError):
            self.fetcher(self.eps(("onion", onion(0)), ("clearnet-via-tor", MIRROR)), confirm=None).run()
        self.assertNotIn(MIRROR, self.hosts_connected())
        self.assertEqual(m.requests, [])

    def test_a_refusal_means_no_connection_and_the_question_is_asked_once(self):
        m = self.mirror_up()
        self.socks(**{MIRROR: m.port})
        self.answer = False
        f = self.fetcher(self.eps(("onion", onion(0)), ("clearnet-via-tor", MIRROR), ("clearnet-via-tor", MIRROR + ".org")))
        with self.assertRaises(NetworkError):
            f.run()
        with self.assertRaises(NetworkError):
            f.fetch_metadata()
        self.assertEqual(self.asked, ["clearnet-via-tor"])
        self.assertNotIn(MIRROR, self.hosts_connected())
        self.assertEqual(m.requests, [])

    def test_clearnet_switched_off_asks_nothing_and_never_connects(self):
        m = self.mirror_up()
        self.socks(**{MIRROR: m.port})
        with self.assertRaises(NetworkError):
            self.fetcher(self.eps(("onion", onion(0)), ("clearnet-via-tor", MIRROR), ("clearnet-direct", MIRROR)),
                         clearnet=False).run()
        self.assertEqual((self.asked, self.direct_log, m.requests), ([], [], []))
        self.assertNotIn(MIRROR, self.hosts_connected())

    def test_a_working_onion_never_asks_and_never_goes_near_a_mirror(self):
        m = self.mirror_up()
        self.socks(**{onion(0): self.A.port, MIRROR: m.port})
        self.fetcher(self.eps(("onion", onion(0)), ("clearnet-via-tor", MIRROR), ("clearnet-direct", MIRROR))).run()
        self.assertEqual((self.asked, self.direct_log, m.requests), ([], [], []))

    def test_each_clearnet_kind_is_asked_separately_and_direct_does_not_use_tor(self):
        m = self.mirror_up()
        self.socks()
        answers = {"clearnet-via-tor": False, "clearnet-direct": True}
        asked = []

        def confirm(kind, e):
            asked.append((kind, e.host))
            return answers[kind]
        f = self.fetcher(self.eps(("onion", onion(0)), ("clearnet-via-tor", MIRROR), ("clearnet-direct", MIRROR)),
                         confirm=confirm)
        res = f.run()
        self.assertEqual(res.status, "imported")
        self.assertEqual(asked, [("clearnet-via-tor", MIRROR), ("clearnet-direct", MIRROR)])
        self.assertEqual(set(self.direct_log), {(MIRROR, 443)})
        self.assertNotIn(MIRROR, self.hosts_connected())            # direct: the proxy never saw the mirror
        self.assertTrue(m.requests)

    def test_a_clearnet_only_list_asks_before_the_first_connection(self):
        m = self.mirror_up()
        self.socks()
        order = []

        def confirm(kind, e):
            order.append(("ask", len(self.direct_log)))
            return True
        self.fetcher(self.eps(("clearnet-direct", MIRROR)), confirm=confirm).run()
        self.assertEqual(order, [("ask", 0)])

    # -- bad data moves on --
    def test_a_server_that_keeps_sending_a_bad_block_is_left_for_the_next_endpoint(self):
        env = self.env
        src = env.source()
        data = make_data(SIZE)
        write(os.path.join(src, BIG_COL, "big.mp4"), data)
        from libsync import build
        pack = env.uniq("pack")
        build.build_pack(env.spec(1), src, env.key["signing"], env.deleg, pack, block_size=65536)
        h = env.entry(pack, BIG)["h"]
        A, B = Onion(self, pack), Onion(self, pack)
        A.flaky["/store/" + h] = [99, flip(data, 70000)]
        self.socks(**{onion(0): A.port, onion(1): B.port})
        f = self.fetcher(self.eps(("onion", onion(0)), ("onion", onion(1))))
        res = f.run()
        self.assertEqual(res.status, "imported")
        self.installed()
        self.assertEqual(len([p for p, _h in A.requests if p == "/store/" + h]), 3)      # BLOCK_STRIKES + 1, then on
        self.assertTrue([p for p, _h in B.requests if p == "/store/" + h])
        self.assertTrue(f.on_backup)

    def test_without_another_endpoint_a_bad_block_ends_as_it_always_did(self):
        env = self.env
        src = env.source()
        data = make_data(SIZE)
        write(os.path.join(src, BIG_COL, "big.mp4"), data)
        from libsync import build
        pack = env.uniq("pack")
        build.build_pack(env.spec(1), src, env.key["signing"], env.deleg, pack, block_size=65536)
        h = env.entry(pack, BIG)["h"]
        A = Onion(self, pack)
        A.flaky["/store/" + h] = [99, flip(data, 70000)]
        self.socks(**{onion(0): A.port})
        res = self.fetcher(self.eps(("onion", onion(0)))).run()
        self.assertEqual((res.status, res.failed), ("partial", [h[:8]]))

    def test_a_whole_file_hash_mismatch_also_moves_to_the_next_endpoint(self):
        env = self.env
        src, data = big_source(env, 20000)
        pack = env.build(source=src)
        h = env.entry(pack, BIG)["h"]
        A, B = FakeOnion(self, pack), FakeOnion(self, pack)
        A.overrides["/store/" + h] = flip(data, 5)
        self.socks(**{onion(0): A.port, onion(1): B.port})
        f = self.fetcher(self.eps(("onion", onion(0)), ("onion", onion(1))))
        res = f.run()
        self.assertEqual(res.status, "imported")
        self.installed()
        self.assertEqual(len([p for p, _h in A.requests if p == "/store/" + h]), 3)      # refetches + 1
        self.assertTrue(f.on_backup)

    def test_metadata_served_by_a_mirror_goes_through_the_same_signature_checks(self):
        m = self.mirror_up()
        self.socks(**{MIRROR: m.port})
        m.overrides["/manifest.json.sig"] = b"\0" * 64
        with self.assertRaises(Exception) as cm:
            self.fetcher(self.eps(("clearnet-via-tor", MIRROR))).run()
        self.assertIn("not genuine", str(cm.exception))
        self.assertFalse(os.path.exists(os.path.join(self.lib, "Books")))


if __name__ == "__main__":
    unittest.main()
