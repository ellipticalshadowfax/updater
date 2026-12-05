import json
import os
import unittest

from nacl.signing import SigningKey

from tests.helpers import Env, NOW, YEAR, read, write, tamper
from libsync import keys, manifest
from libsync.errors import (BadSignature, ExpiredKey, KeyRevoked, LibsyncError,
                            UnsupportedFormat)


class Chain(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.pack = self.env.build()

    def load(self, pack=None, **kw):
        kw.setdefault("now", NOW)
        return manifest.load_verified(pack or self.pack, self.env.anchors, **kw)

    def test_valid_chain(self):
        v = self.load()
        self.assertEqual(v.man["version"], 1)
        self.assertEqual(v.deleg["serial"], 1)
        self.assertEqual(v.deleg["key"], self.env.pub["signing"])

    def test_backup_root_can_delegate(self):
        pack = self.env.build(deleg=self.env.issue(signer="backup", serial=5))
        self.assertEqual(self.load(pack).deleg["serial"], 5)

    def test_unknown_root_rejected(self):
        pack = self.env.build(deleg=self.env.issue(signer="rogue_root"))
        with self.assertRaises(BadSignature) as cm:
            self.load(pack)
        self.assertIn("Nothing was changed", str(cm.exception))

    def test_tampered_manifest(self):
        tamper(os.path.join(self.pack, "manifest.json"))
        with self.assertRaises(BadSignature):
            self.load()

    def test_manifest_signed_by_undelegated_key(self):
        data = read(os.path.join(self.pack, "manifest.json"))
        write(os.path.join(self.pack, "manifest.json.sig"),
              SigningKey(read(self.env.key["rogue"])).sign(data).signature)
        with self.assertRaises(BadSignature):
            self.load()

    def test_tampered_delegation(self):
        path = os.path.join(self.pack, "delegation.json")
        d = json.loads(read(path).decode())
        d["serial"] = 99
        write(path, json.dumps(d, sort_keys=True, separators=(",", ":")))
        with self.assertRaises(BadSignature):
            self.load()

    def test_attacker_swaps_in_own_delegation(self):
        evil = self.env.issue(signer="rogue_root", signing="rogue")
        pack = self.env.build(signing="rogue", deleg=evil)
        with self.assertRaises(BadSignature):
            self.load(pack)

    def test_truncated_signature(self):
        p = os.path.join(self.pack, "manifest.json.sig")
        write(p, read(p)[:63])
        with self.assertRaises(BadSignature):
            self.load()

    def test_missing_file(self):
        os.remove(os.path.join(self.pack, "delegation.json.sig"))
        with self.assertRaises(LibsyncError):
            self.load()

    def test_expired_delegation(self):
        pack = self.env.build(deleg=self.env.issue(expires=NOW - 1))
        with self.assertRaises(ExpiredKey) as cm:
            self.load(pack)
        self.assertIn("Nothing was changed", str(cm.exception))

    def test_expiry_boundary(self):
        self.load(self.env.build(deleg=self.env.issue(expires=NOW + 1)))
        with self.assertRaises(ExpiredKey):
            self.load(self.env.build(deleg=self.env.issue(expires=NOW)))

    def test_expiry_check_can_be_skipped(self):
        pack = self.env.build(deleg=self.env.issue(expires=NOW - 1))
        self.assertEqual(self.load(pack, check_expiry=False).man["version"], 1)

    def test_serial_below_minimum_is_revoked(self):
        with self.assertRaises(KeyRevoked):
            self.load(min_serial=2)
        self.load(min_serial=1)

    def test_rotation_new_key_higher_serial(self):
        pack = self.env.build(deleg=self.env.issue(signing="rogue", serial=2), signing="rogue")
        self.assertEqual(self.load(pack, min_serial=1).deleg["serial"], 2)

    def test_format_gate(self):
        self.env.rewrite_manifest(self.pack, lambda m: m.update(format=2))
        with self.assertRaises(UnsupportedFormat) as cm:
            self.load()
        self.assertIn("newer version", str(cm.exception))

    def test_unsigned_newer_format_is_just_a_bad_signature(self):
        p = os.path.join(self.pack, "manifest.json")
        write(p, read(p).replace(b'"format":1', b'"format":2'))
        with self.assertRaises(BadSignature):
            self.load()


class Anchors(unittest.TestCase):
    def test_round_trip(self):
        env = Env(self)
        p = env.path("trust.json")
        env.anchors.save(p)
        a = keys.TrustAnchors.load(p)
        self.assertEqual((a.root, a.backup_root), (env.pub["root"], env.pub["backup"]))

    def test_bad_hex_rejected(self):
        with self.assertRaises(LibsyncError):
            keys.TrustAnchors("zz", "00" * 32)
        with self.assertRaises(LibsyncError):
            keys.TrustAnchors("00" * 32, "abcd")

    def test_keygen_refuses_overwrite(self):
        env = Env(self)
        with self.assertRaises(LibsyncError):
            keys.generate_key(env.key["root"])

    def test_issue_rejects_bad_fields(self):
        env = Env(self)
        for serial, exp in ((0, NOW), (1.5, NOW), (1, -1), (True, NOW)):
            with self.subTest(serial=serial, exp=exp):
                with self.assertRaises(LibsyncError):
                    keys.issue_delegation(env.key["root"], env.pub["signing"], serial, exp, env.path("x", "d.json"))


if __name__ == "__main__":
    unittest.main()


class MissingTrustFile(unittest.TestCase):
    def test_missing_file_raises_trust_file_missing(self):
        import tempfile
        from libsync.errors import LibsyncError, TrustFileMissing
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        with self.assertRaises(TrustFileMissing) as cm:
            keys.TrustAnchors.load(os.path.join(d, "trust.json"))
        self.assertIsInstance(cm.exception, LibsyncError)
        self.assertNotIn(d, str(cm.exception))             # plain message, no path

    def test_unreadable_file_raises_trust_file_missing(self):
        import tempfile
        from libsync.errors import TrustFileMissing
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        with self.assertRaises(TrustFileMissing):
            keys.TrustAnchors.load(d)                      # a folder, not a file

    def test_damaged_file_is_still_a_damaged_error(self):
        import tempfile
        from libsync.errors import LibsyncError, TrustFileMissing
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        p = os.path.join(d, "trust.json")
        with open(p, "w") as f:
            f.write("{nope")
        with self.assertRaises(LibsyncError) as cm:
            keys.TrustAnchors.load(p)
        self.assertNotIsInstance(cm.exception, TrustFileMissing)
