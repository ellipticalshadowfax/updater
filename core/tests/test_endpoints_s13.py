"""Publisher and format side: the root-signed endpoints file (libsync/endpoints.py), the detached
root-signature check in keys.py, the `endpoints` CLI command and the release hook. Local files only."""
import json
import os
import unittest

from tests.helpers import Env, NOW, SYSTEM, write, read
from libsync import cli, endpoints as ep, keys, release
from libsync.errors import BadSignature, LibsyncError
from libsync.util import canonical
from fetch_tests.servers_s13 import FAKE_KEY_BODY, MIRROR, auth_line, doc, onion, sign

LATER = NOW + 100 * 86400


def _flip_last(sig):
    """A certainly-wrong signature: flip one bit (replacing the last byte with 0x00 left it valid one run in 256)."""
    return sig[:-1] + bytes([sig[-1] ^ 1])


def raw(d):
    return canonical(d)


class RootSignature(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.data = b"anything at all"

    def test_root_and_backup_root_are_accepted_and_named(self):
        self.assertEqual(keys.verify_root_signature(self.env.anchors, self.data, sign(self.env, "root", self.data)), "root")
        self.assertEqual(keys.verify_root_signature(self.env.anchors, self.data, sign(self.env, "backup", self.data)),
                         "backup_root")

    def test_the_delegated_key_and_strangers_are_refused(self):
        for who in ("signing", "rogue", "rogue_root"):
            with self.assertRaises(BadSignature):
                keys.verify_root_signature(self.env.anchors, self.data, sign(self.env, who, self.data))

    def test_changed_data_and_odd_signatures_are_refused(self):
        sig = sign(self.env, "root", self.data)
        for d, s in ((self.data + b"x", sig), (self.data, sig[:-1]), (self.data, b""), (self.data, b"x" * 64),
                     (self.data, sig[::-1])):
            with self.assertRaises(BadSignature):
                keys.verify_root_signature(self.env.anchors, d, s)


class Verify(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.a = self.env.anchors

    def check(self, d=None, signer="root", now=NOW, min_serial=0, data=None):
        data = data if data is not None else raw(doc() if d is None else d)
        return ep.verify_endpoints(self.a, data, sign(self.env, signer, data), now=now, min_serial=min_serial)

    def refused(self, **kw):
        with self.assertRaises(ep.EndpointsRefused) as cm:
            self.check(**kw)
        msg = str(cm.exception)
        self.assertTrue(msg.startswith("The server list was not accepted"), msg)
        self.assertNotIn("Traceback", msg)
        return msg

    def test_root_signed_file_is_accepted(self):
        got = self.check(doc(3, endpoints=[{"kind": "onion", "host": onion(0)},
                                           {"kind": "clearnet-via-tor", "host": MIRROR},
                                           {"kind": "clearnet-direct", "host": MIRROR, "port": 8443}]))
        self.assertEqual((got.serial, got.signer), (3, "root"))
        self.assertEqual([(e.kind, e.host, e.port) for e in got.endpoints],
                         [("onion", onion(0), 80), ("clearnet-via-tor", MIRROR, 443), ("clearnet-direct", MIRROR, 8443)])

    def test_backup_root_signed_file_is_accepted(self):
        self.assertEqual(self.check(signer="backup").signer, "backup_root")

    def test_delegated_key_alone_is_refused(self):
        self.assertIn("main key", self.refused(signer="signing"))

    def test_bad_signature_is_refused(self):
        data = raw(doc())
        with self.assertRaises(ep.EndpointsRefused):
            ep.verify_endpoints(self.a, data, _flip_last(sign(self.env, "root", data)), now=NOW)
        with self.assertRaises(ep.EndpointsRefused):
            ep.verify_endpoints(self.a, data + b" ", sign(self.env, "root", data), now=NOW)

    def test_replayed_lower_serial_is_refused_and_equal_is_fine(self):
        self.refused(d=doc(4), min_serial=5)
        self.assertEqual(self.check(d=doc(5), min_serial=5).serial, 5)

    def test_expired_file_is_refused(self):
        self.assertIn("expired", self.refused(d=doc(1, expires=NOW - 1)))
        self.assertIn("expired", self.refused(d=doc(1, expires=NOW)))

    def test_malformed_files_are_refused_with_a_plain_message(self):
        for data in (b"", b"not json", b"[]", b"\xff\xfe", raw({"format": 1}), raw(doc(endpoints=[])),
                     raw(doc(endpoints="x")), raw(doc(endpoints=[5])), raw(doc(endpoints=[{}])),
                     raw(dict(doc(), format=2)), raw(dict(doc(), format=True)), raw(dict(doc(), serial=0)),
                     raw(dict(doc(), serial=True)), raw(dict(doc(), serial="1")), raw(dict(doc(), expires=1.5)),
                     raw(dict(doc(), extra=1))):
            self.refused(data=data)

    def test_oversized_file_is_refused_before_anything_else(self):
        pad = {"kind": "onion", "host": onion(0), "pad": "x" * ep.MAX_BYTES}
        self.assertIn("larger", self.refused(d=doc(endpoints=[pad])))
        with self.assertRaises(ep.EndpointsRefused):
            ep.parse_endpoints(b" " * (ep.MAX_BYTES + 1), now=NOW)

    def test_plain_http_clearnet_entries_are_refused(self):
        for e in ({"kind": "clearnet-via-tor", "host": MIRROR, "port": 80},
                  {"kind": "clearnet-direct", "host": MIRROR, "port": 8080},
                  {"kind": "clearnet-direct", "host": "http://" + MIRROR},
                  {"kind": "clearnet-via-tor", "host": "https://" + MIRROR},
                  {"kind": "clearnet-direct", "host": MIRROR, "scheme": "http"}):
            self.refused(d=doc(endpoints=[e]))
        self.assertIn("plain HTTP", self.refused(d=doc(endpoints=[{"kind": "clearnet-direct", "host": MIRROR, "port": 80}])))

    def test_unknown_kind_is_refused(self):
        for k in ("http", "clearnet", "ONION", "i2p", "", None, 5):
            self.refused(d=doc(endpoints=[{"kind": k, "host": onion(0)}]))

    def test_onion_addresses_must_be_exactly_56_base32_characters_plus_dot_onion(self):
        good = onion(0)
        for h in (good[:-len(".onion")], "a" * 55 + ".onion", "a" * 57 + ".onion", "A" * 56 + ".onion", "1" * 56 + ".onion",
                  "a" * 56 + ".onion ", " " + good, good + "\n", "a" * 56 + ".onion.example.org", "a" * 56 + ".onionx",
                  "u@" + good, "a" * 55 + "\u00e4.onion", 5, None):
            self.refused(d=doc(endpoints=[{"kind": "onion", "host": h}]))
        self.check(d=doc(endpoints=[{"kind": "onion", "host": "2" * 56 + ".onion"}]))

    def test_onion_port_must_be_the_allowed_one(self):
        for p in (0, 81, 443, "80", True, 80.0):
            self.refused(d=doc(endpoints=[{"kind": "onion", "host": onion(0), "port": p}]))
        self.check(d=doc(endpoints=[{"kind": "onion", "host": onion(0), "port": 80}]))

    def test_clearnet_hosts_must_be_plain_host_names(self):
        for h in ("user@" + MIRROR, "user:pw@" + MIRROR, MIRROR + ":443", MIRROR + "/x", MIRROR + "?a=1", "mir ror.example.org",
                  MIRROR + " ", "mirror.example.org\n", "mirror\x00.example.org", "mirror\x1b.example.org", "MIRROR.example.org",
                  "mirror", "127.0.0.1", "10.0.0.5", "[::1]", "-a.example.org", "a-.example.org", ".example.org",  # pii-ok: rejected-input fixture
                  "example..org", "a" * 64 + ".example.org", ("a." * 130) + "org", "m\u00fcller.example.org",
                  "x" * 56 + ".onion", "", 5, None):
            for kind in ("clearnet-via-tor", "clearnet-direct"):
                self.refused(d=doc(endpoints=[{"kind": kind, "host": h}]))
        for h in ("mirror.example.org", "a.b", "xn--mller-kva.example.org", "m-1.example.co.uk"):
            self.check(d=doc(endpoints=[{"kind": "clearnet-direct", "host": h}]))

    def test_clearnet_ports_must_be_allowed(self):
        for p in (0, 22, 8000, 65536, -1, "443", True, 443.0):
            self.refused(d=doc(endpoints=[{"kind": "clearnet-via-tor", "host": MIRROR, "port": p}]))
        for p in (443, 8443):
            self.check(d=doc(endpoints=[{"kind": "clearnet-via-tor", "host": MIRROR, "port": p}]))

    def test_duplicates_and_too_many_entries_are_refused(self):
        e = {"kind": "onion", "host": onion(0)}
        self.refused(d=doc(endpoints=[e, dict(e, port=80)]))
        many = [{"kind": "onion", "host": onion(i)} for i in range(ep.MAX_ENDPOINTS + 1)]
        self.refused(d=doc(endpoints=many))
        self.check(d=doc(endpoints=many[:ep.MAX_ENDPOINTS]))

    def test_client_key_line_must_match_the_exact_format(self):
        host = onion(1)
        good = auth_line(host)
        self.assertEqual(self.check(d=doc(endpoints=[{"kind": "onion", "host": host, "auth": good}])).endpoints[0].auth, good)
        bads = [good + "\n", good + " ", " " + good, good.lower(), good[:-1], good + "A", good.replace("x25519", "x25518"),
                good.replace("descriptor", "Descriptor"), auth_line(onion(2)), good.split(":", 1)[1], good.replace(":", ";"),
                good + "\n" + good, auth_line(host, "A" * 51 + "B"), auth_line(host, "A" * 51 + "1"),
                auth_line(host, "a" * 52), "", 5, [good]]
        for a in bads:
            self.refused(d=doc(endpoints=[{"kind": "onion", "host": host, "auth": a}]))
        self.refused(d=doc(endpoints=[{"kind": "clearnet-via-tor", "host": MIRROR, "auth": good}]))
        self.check(d=doc(endpoints=[{"kind": "onion", "host": host, "auth": auth_line(host, "A" * 51 + "Q")}]))

    def test_no_message_or_repr_ever_shows_a_client_key(self):
        host = onion(1)
        e = ep.Endpoint("onion", host, None, auth_line(host))
        for text in (repr(e), str(e), repr(e.to_dict()), repr(e.to_dict(include_auth=False))):
            self.assertNotIn(FAKE_KEY_BODY, text)
        self.assertIn(FAKE_KEY_BODY, repr(e.to_dict(include_auth=True)))
        d = doc(endpoints=[{"kind": "onion", "host": host, "auth": auth_line(host, "a" * 52)}])
        self.assertNotIn("a" * 52, self.refused(d=d))


class Publisher(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.out = self.env.path("out")
        self.draft = {"endpoints": [{"kind": "onion", "host": onion(0)}, {"kind": "clearnet-via-tor", "host": MIRROR}]}
        self.trust = self.env.path("trust.json")
        self.env.anchors.save(self.trust)

    def run_cli(self, *extra, **kw):
        draft = kw.get("draft", self.draft)
        path = self.env.path("draft.json")
        write(path, json.dumps(draft))
        args = ["endpoints", "--draft", path, "--root-key", kw.get("key", self.env.key["root"]), "--trust", self.trust,
                "--serial", str(kw.get("serial", 4)), "--out", self.out] + list(extra)
        return cli.main(args)

    def test_command_writes_a_file_and_signature_that_a_client_accepts(self):
        self.assertEqual(self.run_cli("--expires", str(LATER)), 0)
        data, sig = read(os.path.join(self.out, "endpoints.json")), read(os.path.join(self.out, "endpoints.json.sig"))
        got = ep.verify_endpoints(self.env.anchors, data, sig, now=NOW)
        self.assertEqual((got.serial, got.expires, got.signer, len(got.endpoints)), (4, LATER, "root", 2))

    def test_backup_root_key_works_too(self):
        self.assertEqual(self.run_cli("--expires", str(LATER), key=self.env.key["backup"]), 0)
        got = ep.verify_endpoints(self.env.anchors, read(os.path.join(self.out, "endpoints.json")),
                                  read(os.path.join(self.out, "endpoints.json.sig")), now=NOW)
        self.assertEqual(got.signer, "backup_root")

    def test_signing_key_is_refused_and_nothing_is_written(self):
        self.assertEqual(self.run_cli("--expires", str(LATER), key=self.env.key["signing"]), 1)
        self.assertFalse(os.path.exists(os.path.join(self.out, "endpoints.json")))

    def test_bad_drafts_are_refused_and_nothing_is_written(self):
        for d in ({"endpoints": [{"kind": "clearnet-direct", "host": MIRROR, "port": 80}]},
                  {"endpoints": [{"kind": "ftp", "host": MIRROR}]}, {"endpoints": []}, {"nothing": 1}):
            self.assertEqual(self.run_cli("--expires", str(LATER), draft=d), 1, d)
            self.assertFalse(os.path.exists(os.path.join(self.out, "endpoints.json")))

    def test_leak_scan_refuses_a_name_in_the_list(self):
        d = {"endpoints": [{"kind": "clearnet-via-tor", "host": "alice-laptop.example.org"}]}
        self.assertEqual(self.run_cli("--expires", str(LATER), "--forbid", "Alice-Laptop", draft=d), 1)
        self.assertFalse(os.path.exists(os.path.join(self.out, "endpoints.json")))
        self.assertEqual(self.run_cli("--expires", str(LATER), draft=d), 0)

    def test_leak_scan_default_names_are_this_machine_and_user(self):
        user = release.default_identifiers(user="carol-admin", host="")[0]
        d = {"endpoints": [{"kind": "clearnet-via-tor", "host": user + ".example.org"}]}
        data = ep.build_endpoints(d, 1, LATER)
        self.assertTrue(release.scan_bytes(data, [user]))
        self.assertFalse(release.scan_bytes(data, ["somebody-else"]))
        with self.assertRaises(LibsyncError):
            release.scan_bytes(data, ["ab"])             # too short to scan for

    def test_days_option_and_output_do_not_print_keys(self):
        host = onion(1)
        d = {"endpoints": [{"kind": "onion", "host": host, "auth": auth_line(host)}]}
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            self.assertEqual(self.run_cli("--days", "30", draft=d), 0)
        self.assertNotIn(FAKE_KEY_BODY, buf.getvalue())
        got = ep.parse_endpoints(read(os.path.join(self.out, "endpoints.json")), check_expiry=False)
        self.assertEqual(got.endpoints[0].auth, auth_line(host))      # the file itself carries it, as decided


class ReleaseHook(unittest.TestCase):
    """Release.release refuses a pack whose endpoints file was not root-signed, using client code."""

    def setUp(self):
        self.env = Env(self)
        self.src = self.env.source()
        self.sysdir = os.path.join(self.src, SYSTEM)
        self.data = canonical(doc(1, LATER))

    def go(self, sig=True, signer="root", data=None, forbid=(), sig_name="endpoints.json.sig"):
        data = data or self.data
        write(os.path.join(self.sysdir, "endpoints.json"), data)
        if sig:
            write(os.path.join(self.sysdir, sig_name), sign(self.env, signer, data))
        out = self.env.path("rel%d" % len(os.listdir(self.env.tmp)))
        return release.release(self.env.spec(1), self.src, self.env.key["signing"], self.env.deleg, self.env.anchors,
                               out, now=NOW, forbid=forbid)

    def test_a_root_signed_list_releases(self):
        self.assertEqual(self.go().version, 1)

    def test_a_backup_root_signed_list_releases(self):
        self.assertEqual(self.go(signer="backup").version, 1)

    def test_a_list_signed_by_the_delegated_key_is_refused(self):
        with self.assertRaises(ep.EndpointsRefused):
            self.go(signer="signing")

    def test_a_list_without_its_signature_file_is_refused(self):
        with self.assertRaises(LibsyncError) as cm:
            self.go(sig=False)
        self.assertIn("needs both", str(cm.exception))

    def test_an_expired_list_is_refused(self):
        with self.assertRaises(ep.EndpointsRefused):
            self.go(data=canonical(doc(1, NOW - 5)))

    def test_a_forbidden_name_inside_the_list_is_refused(self):
        d = canonical(doc(1, LATER, [{"kind": "clearnet-direct", "host": "dave-home.example.org"}]))
        with self.assertRaises(LibsyncError) as cm:
            self.go(data=d, forbid=["dave-home"])
        self.assertIn("name that identifies the publisher", str(cm.exception))

    def test_a_pack_with_no_list_is_unaffected(self):
        out = self.env.path("plain")
        self.assertEqual(release.release(self.env.spec(1), self.src, self.env.key["signing"], self.env.deleg,
                                         self.env.anchors, out, now=NOW).version, 1)


if __name__ == "__main__":
    unittest.main()
