"""Key rotation / recovery rehearsals and the one-command release (tested against a local fake destination;
nothing here touches a real server)."""
import os
import shutil
import subprocess
import unittest

from tests.helpers import Env, NOW, YEAR, SAMPLES, CORE, read, write
from libsync import keys, manifest, release
from libsync.errors import (BadSignature, ExpiredKey, KeyRevoked, LibsyncError)
from libsync import cli

PUSH = os.path.join(os.path.dirname(CORE), "server", "scripts", "push.sh")
DAY = 86400


class Rotation(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)

    def load(self, pack, **kw):
        kw.setdefault("now", NOW)
        return manifest.load_verified(pack, self.env.anchors, **kw)

    def test_new_signing_key_higher_serial_accepted_old_rejected(self):
        e = self.env
        old = e.build(version=1)
        new = e.build(version=2, signing="rogue", deleg=e.issue(signing="rogue", serial=2))
        self.assertEqual(self.load(new, min_serial=1).deleg["serial"], 2)
        # a client that has seen serial 2 refuses packs still signed under the retired key (serial 1)
        with self.assertRaises(KeyRevoked):
            self.load(old, min_serial=2)

    def test_backup_root_issues_after_root_is_lost(self):
        e = self.env
        os.remove(e.key["root"])                       # the root key is gone for good
        d = e.issue(signer="backup", signing="rogue", serial=2)
        self.assertEqual(self.load(e.build(signing="rogue", deleg=d)).deleg["serial"], 2)

    def test_compromised_root_replaced_needs_backup_chain_only(self):
        # an attacker holding a *different* root cannot issue anything, whatever the serial
        d = self.env.issue(signer="rogue_root", signing="rogue", serial=99)
        with self.assertRaises(BadSignature):
            self.load(self.env.build(signing="rogue", deleg=d))

    def test_expired_refused_then_renewal_restores_service(self):
        e = self.env
        stale = e.build(deleg=e.issue(expires=NOW - 1))
        with self.assertRaises(ExpiredKey) as cm:
            self.load(stale)
        self.assertIn("Check the date", str(cm.exception))
        renewed = e.build(version=2, deleg=e.issue(serial=2, expires=NOW + YEAR))
        self.assertEqual(self.load(renewed, min_serial=1).man["version"], 2)

    def test_lower_serial_refused(self):
        e = self.env
        pack = e.build(deleg=e.issue(serial=3))
        with self.assertRaises(KeyRevoked):
            self.load(pack, min_serial=4)
        self.load(pack, min_serial=3)

    def test_client_with_state_serial_5_refuses_serial_4_pack(self):
        e = self.env
        lib = e.lib()
        e.do_import(lib, e.build(version=1, deleg=e.issue(serial=5)))
        with self.assertRaises(KeyRevoked):
            e.do_import(lib, e.build(version=2, deleg=e.issue(serial=4)))
        # and the library is still usable with a serial >= 5 pack
        e.do_import(lib, e.build(version=2, deleg=e.issue(serial=5)))


class Scan(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.pack = self.env.build()

    def test_clean_pack(self):
        self.assertEqual(release.scan_pack(self.pack, ["pubhost", "pubuser"]), [])

    def test_name_in_manifest_found(self):
        p = os.path.join(self.pack, "manifest.json")
        write(p, read(p) + b" built-on-PubHost")
        found = release.scan_pack(self.pack, ["pubhost"])
        self.assertEqual(found, ["manifest.json"])

    def test_name_in_store_content_and_file_name_found(self):
        h = sorted(os.listdir(os.path.join(self.pack, "store")))[0]
        write(os.path.join(self.pack, "store", h), b"x" * 70000 + b"/home/pubuser/book" + b"y" * 10)
        write(os.path.join(self.pack, "notes-pubuser.txt"), b"hi")
        found = release.scan_pack(self.pack, ["pubuser"])
        self.assertIn("store/" + h, found)
        self.assertIn("notes-pubuser.txt", found)

    def test_match_across_read_chunk_boundary(self):
        h = sorted(os.listdir(os.path.join(self.pack, "store")))[0]
        n = release.CHUNK
        write(os.path.join(self.pack, "store", h), b"a" * (n - 3) + b"pubhost" + b"b" * 5)
        self.assertEqual(release.scan_pack(self.pack, ["pubhost"]), ["store/" + h])

    def test_short_identifier_rejected(self):
        with self.assertRaises(LibsyncError):
            release.scan_pack(self.pack, ["ab"])

    def test_metadata_only_scan_skips_store_content(self):
        h = sorted(os.listdir(os.path.join(self.pack, "store")))[0]
        write(os.path.join(self.pack, "store", h), b"the root of all evil")
        self.assertEqual(release.scan_pack(self.pack, ["root"], content=False), [])
        self.assertEqual(release.scan_pack(self.pack, ["root"], content=True), ["store/" + h])


class Days(unittest.TestCase):
    def test_days_left(self):
        env = Env(self)
        d = env.issue(expires=NOW + 10 * DAY + 5)
        self.assertEqual(release.delegation_days_left(os.path.dirname(d), now=NOW), 10)


class Release(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.out = self.env.path("server_root")

    def run_release(self, **kw):
        e = self.env
        args = dict(spec=e.spec(2), source=e.source(), signing_key=e.key["signing"],
                    delegation=e.deleg, anchors=e.anchors, out_dir=self.out, now=NOW)
        args.update(kw)
        return release.release(**args)

    def test_builds_and_verifies(self):
        r = self.run_release()
        self.assertEqual(r.version, 2)
        self.assertEqual(r.warnings, [])
        self.assertTrue(os.path.isfile(os.path.join(self.out, "manifest.json")))
        self.assertEqual(r.days_left, 365)

    def test_warns_when_delegation_nearly_expired(self):
        d = self.env.issue(expires=NOW + 10 * DAY)
        r = self.run_release(delegation=d, warn_days=30)
        self.assertEqual(len(r.warnings), 1)
        self.assertIn("10 day", r.warnings[0])
        self.assertEqual(self.run_release(delegation=d, warn_days=5, out_dir=self.env.path("o2")).warnings, [])

    def test_expired_delegation_stops_release_and_pushes_nothing(self):
        called = []
        d = self.env.issue(expires=NOW - 1)
        with self.assertRaises(ExpiredKey):
            self.run_release(delegation=d, push=lambda p: called.append(p))
        self.assertEqual(called, [])

    def test_serial_below_minimum_stops_release(self):
        with self.assertRaises(KeyRevoked):
            self.run_release(min_serial=2)

    def test_wrong_trust_anchors_stop_release(self):
        other = keys.TrustAnchors(self.env.pub["rogue_root"], self.env.pub["backup"])
        with self.assertRaises(BadSignature):
            self.run_release(anchors=other)

    def test_leak_stops_release_before_push(self):
        called = []
        src = self.env.source()
        write(os.path.join(src, "placeholder-history-en", "x.txt"), "written on pubhost-9")
        with self.assertRaises(LibsyncError) as cm:
            self.run_release(source=src, forbid=["pubhost-9"], push=lambda p: called.append(p))
        self.assertIn("publisher", str(cm.exception))
        self.assertNotIn("Traceback", str(cm.exception))
        self.assertEqual(called, [])

    def test_refuses_nonempty_out_dir(self):
        write(os.path.join(self.out, "stale.txt"), "old")
        with self.assertRaises(LibsyncError):
            self.run_release()

    def test_push_called_with_verified_dir(self):
        called = []
        r = self.run_release(push=lambda p: called.append(p))
        self.assertEqual(called, [self.out])
        self.assertTrue(r.pushed)

    def test_default_identifiers_are_current_host_and_user(self):
        ids = release.default_identifiers(user="pubuser", host="pubhost.example.net")
        self.assertIn("pubuser", ids)
        self.assertIn("pubhost.example.net", ids)
        self.assertIn("pubhost", ids)
        self.assertEqual(release.default_identifiers(user="ab", host="x"), [])


@unittest.skipUnless(shutil.which("rsync") and shutil.which("sh"), "rsync not available")
class LocalPush(unittest.TestCase):
    """Push.sh in its documented local test mode (PUSH_LOCAL_DIR): no ssh, no network."""

    def test_cli_release_to_local_destination(self):
        e = Env(self)
        trust = e.path("trust.json")
        e.anchors.save(trust)
        dest = e.path("fake-pi")
        for sub in ("store", "releases"):          # the runbook creates this layout on the real Pi
            os.makedirs(os.path.join(dest, sub))
        out = e.path("server_root")
        rc = cli.main(["release", "--spec", os.path.join(SAMPLES, "spec.json"),
                       "--source", os.path.join(SAMPLES, "source"), "--key", e.key["signing"],
                       "--delegation", e.deleg, "--trust", trust, "--out", out,
                       "--local-dest", dest, "--now", str(NOW), "--forbid", "pubhost-9"])
        self.assertEqual(rc, 0)
        cur = os.path.join(dest, "current")
        self.assertTrue(os.path.islink(cur))
        self.assertTrue(os.path.isfile(os.path.join(cur, "manifest.json")))
        self.assertEqual(read(os.path.join(cur, "manifest.json")), read(os.path.join(out, "manifest.json")))
        # the destination holds only the four files and hex-named store files, never a key
        names = set(os.listdir(os.path.join(dest, "store")))
        self.assertTrue(all(len(n) == 64 for n in names))
        self.assertFalse(any(n.endswith(".key") for n in os.listdir(os.path.join(dest, "releases", os.listdir(os.path.join(dest, "releases"))[0]))))

    def test_cli_release_failure_exit_code_and_no_push(self):
        e = Env(self)
        trust = e.path("trust.json")
        e.anchors.save(trust)
        dest = e.path("fake-pi")
        for sub in ("store", "releases"):
            os.makedirs(os.path.join(dest, sub))
        d = e.issue(expires=NOW - 1)
        rc = cli.main(["release", "--spec", os.path.join(SAMPLES, "spec.json"),
                       "--source", os.path.join(SAMPLES, "source"), "--key", e.key["signing"],
                       "--delegation", d, "--trust", trust, "--out", e.path("sr"),
                       "--local-dest", dest, "--now", str(NOW)])
        self.assertEqual(rc, 1)
        self.assertEqual(os.listdir(os.path.join(dest, "store")), [])
        self.assertFalse(os.path.lexists(os.path.join(dest, "current")))


if __name__ == "__main__":
    unittest.main()
