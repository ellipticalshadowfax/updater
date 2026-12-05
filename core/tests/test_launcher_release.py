"""The root-signed launcher release (format, issue, verify, CLI). Throwaway test keys only."""
import json
import os
import unittest

from nacl.signing import SigningKey

from libsync import cli, keys
from libsync import launcher_release as LR
from libsync.errors import LibsyncError
from libsync.launcher_release import LauncherReleaseRefused
from libsync.util import canonical
from .helpers import Env, NOW, read, sha, write

LATER = NOW + 86400


def sign(env, who, data):
    return SigningKey(read(env.key[who])).sign(data).signature


def folder(env, files=None):
    d = env.uniq("launcher")
    for rel, data in (files or {"Launcher.exe": b"exe-1", "_internal/base.bin": b"base", "Tor/tor.exe": b"tor"}).items():
        write(os.path.join(d, *rel.split("/")), data)
    return d


def release_doc(files, version="5.0", serial=3, expires=LATER, **extra):
    d = {"format": 1, "version": version, "serial": serial, "expires": expires, "files": files}
    d.update(extra)
    return canonical(d)


def entry(path="Launcher.exe", data=b"x"):
    return {"path": path, "sha256": sha(data), "size": len(data)}


class Issue(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)

    def issue(self, who="root", **kw):
        out = self.env.uniq("out")
        os.makedirs(out)
        kw.setdefault("folder", folder(self.env))
        got = LR.issue_release(self.env.key[who], kw.pop("folder"), kw.pop("version", "5.0"), kw.pop("serial", 3),
                               kw.pop("expires", LATER), out, self.env.anchors, **kw)
        return got, read(os.path.join(out, "launcher-release.json")), read(os.path.join(out, "launcher-release.json.sig"))

    def test_the_root_signs_and_a_client_accepts(self):
        got, data, sig = self.issue()
        self.assertEqual((got.version, got.serial, got.signer), ("5.0", 3, "root"))
        self.assertEqual([f.path for f in got.files], ["Launcher.exe", "Tor/tor.exe", "_internal/base.bin"])
        again = LR.verify_release(self.env.anchors, data, sig, now=NOW)
        self.assertEqual(again.files, got.files)
        self.assertEqual(again.files[0].sha256, sha(b"exe-1"))

    def test_the_backup_root_signs_too(self):
        got, _d, _s = self.issue("backup")
        self.assertEqual(got.signer, "backup_root")

    def test_the_delegated_signing_key_cannot_issue(self):
        with self.assertRaises(LibsyncError) as c:
            self.issue("signing")
        self.assertIn("trusted root keys", str(c.exception))

    def test_a_rogue_key_cannot_issue(self):
        with self.assertRaises(LibsyncError):
            self.issue("rogue_root")

    def test_nothing_is_written_when_the_key_is_refused(self):
        out = self.env.uniq("out")
        os.makedirs(out)
        with self.assertRaises(LibsyncError):
            LR.issue_release(self.env.key["signing"], folder(self.env), "5.0", 3, LATER, out, self.env.anchors)
        self.assertEqual(os.listdir(out), [])

    def test_the_leak_scan_refuses_a_publisher_name_in_a_path(self):
        d = folder(self.env, {"Launcher.exe": b"x", "_internal/jsmith-notes.bin": b"y"})
        out = self.env.uniq("out")
        os.makedirs(out)
        with self.assertRaises(LibsyncError) as c:
            LR.issue_release(self.env.key["root"], d, "5.0", 3, LATER, out, self.env.anchors, identifiers=["jsmith"],
                             scan=lambda data, ids: any(i.encode() in data for i in ids))
        self.assertIn("identifies the publisher", str(c.exception))
        self.assertEqual(os.listdir(out), [])

    def test_a_folder_with_the_drives_own_files_is_refused(self):
        for bad in ("trust.json", "online.json", "ClientAuth/x.auth_private", "Library/a.txt", "Launcher.update.json",
                    "_internal/secret.key", "Launcher.staged/a", "Restore-Launcher-4.bat"):
            d = folder(self.env, {"Launcher.exe": b"x", bad: b"y"})
            with self.assertRaises(LauncherReleaseRefused, msg=bad):
                LR.scan_folder(d)

    def test_a_link_in_the_folder_is_refused(self):
        d = folder(self.env)
        try:
            os.symlink(os.path.join(d, "Launcher.exe"), os.path.join(d, "link.exe"))
        except (OSError, NotImplementedError):
            self.skipTest("no symlinks here")
        with self.assertRaises(LauncherReleaseRefused):
            LR.scan_folder(d)

    def test_no_key_appears_in_the_output_files(self):
        _g, data, sig = self.issue()
        priv = read(self.env.key["root"])
        self.assertNotIn(priv, data + sig)


class Verify(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.data = release_doc([entry()])

    def check(self, who="root", data=None, **kw):
        data = self.data if data is None else data
        kw.setdefault("now", NOW)
        return LR.verify_release(self.env.anchors, data, sign(self.env, who, data), **kw)

    def refused(self, fn, *words):
        with self.assertRaises(LauncherReleaseRefused) as c:
            fn()
        msg = str(c.exception)
        self.assertIn("Nothing was changed", msg)
        for w in words:
            self.assertIn(w, msg)
        return msg

    def test_root_and_backup_root_pass(self):
        self.assertEqual(self.check("root").signer, "root")
        self.assertEqual(self.check("backup").signer, "backup_root")

    def test_a_signing_key_only_signature_is_refused(self):
        self.refused(lambda: self.check("signing"), "main key")

    def test_a_rogue_root_is_refused(self):
        self.refused(lambda: self.check("rogue_root"), "main key")

    def test_a_signature_made_for_other_bytes_is_refused(self):
        sig = sign(self.env, "root", release_doc([entry()], version="9.9"))
        self.refused(lambda: LR.verify_release(self.env.anchors, self.data, sig, now=NOW), "main key")

    def test_no_signature_is_refused(self):
        self.refused(lambda: LR.verify_release(self.env.anchors, self.data, None, now=NOW), "main key")

    def test_expired_names_the_clock(self):
        self.refused(lambda: self.check(now=LATER), "expired", "date on this computer")

    def test_a_lower_serial_than_one_accepted_is_refused(self):
        self.refused(lambda: self.check(min_serial=4), "older than")
        self.assertEqual(self.check(min_serial=3).serial, 3)

    def test_unknown_format_and_extra_keys(self):
        other = canonical({"format": 2, "version": "1", "serial": 1, "expires": LATER, "files": [entry()]})
        for d in (other, release_doc([entry()], extra=1), b"[]", b"not json", b"\xff\xfe"):
            self.refused(lambda d=d: self.check(data=d))

    def test_bad_values(self):
        for kw in ({"version": ""}, {"version": "../x"}, {"version": "a b"}, {"serial": 0}, {"serial": True},
                   {"serial": "3"}, {"expires": "soon"}):
            d = {"format": 1, "version": "5.0", "serial": 3, "expires": LATER, "files": [entry()]}
            d.update(kw)
            self.refused(lambda d=d: self.check(data=canonical(d)))

    def test_bad_entries(self):
        good = entry()
        for e in ({"path": "a", "sha256": "xyz", "size": 1}, {"path": "a", "sha256": sha(b"a"), "size": -1},
                  {"path": "a", "sha256": sha(b"a"), "size": True}, {"path": "a", "sha256": sha(b"a")},
                  dict(good, extra=1), {"path": "a", "sha256": sha(b"a").upper(), "size": 1},
                  {"path": "a", "sha256": sha(b"a"), "size": LR.MAX_FILE + 1}, "text"):
            self.refused(lambda e=e: self.check(data=release_doc([e])))

    def test_unsafe_paths_are_refused(self):
        for p in ("../evil.dll", "a/../../evil", "/abs", "C:/x", "a\\b", "a//b", "", ".", "x/.", "CON", "dir/nul.txt",
                  "trail.", "sp ace /x", "tab\tname", "trust.json", "TRUST.JSON", "online.json", "ClientAuth/k",
                  "library/x", "Launcher.update.json", "Launcher.release.json", "Launcher.previous/x", "k.auth_private",
                  "a.KEY", "x" * 201):
            self.refused(lambda p=p: self.check(data=release_doc([entry(p)])))

    def test_duplicates_in_any_case_and_file_folder_clashes(self):
        self.refused(lambda: self.check(data=release_doc([entry("a.dll"), entry("A.DLL")])), "twice")
        self.refused(lambda: self.check(data=release_doc([entry("a"), entry("a/b")])), "file and a folder")

    def test_size_caps(self):
        self.refused(lambda: self.check(data=release_doc([])), "no files")
        many = [entry("f%d" % i, b"%d" % i) for i in range(LR.MAX_FILES + 1)]
        self.refused(lambda: self.check(data=release_doc(many)), "too many")
        self.refused(lambda: LR.verify_release(self.env.anchors, b"x" * (LR.MAX_BYTES + 1), b"", now=NOW), "larger")
        big = [dict(entry("f%d" % i, b"%d" % i), size=LR.MAX_FILE) for i in range(5)]
        self.refused(lambda: self.check(data=release_doc(big)), "far larger")

    def test_the_messages_never_hold_a_key(self):
        msg = self.refused(lambda: self.check("signing"))
        for pub in self.env.pub.values():
            self.assertNotIn(pub, msg)


class Cli(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.trust = self.env.path("trust.json")
        self.env.anchors.save(self.trust)

    def run_cli(self, *args):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def test_issue_then_verify_round_trip_and_folder_comparison(self):
        d = folder(self.env)
        out = self.env.path("rel")
        rc, so, se = self.run_cli("launcher-release", "issue", "--trust", self.trust, "--root-key", self.env.key["root"],
                                  "--folder", d, "--version", "5.1", "--serial", "2", "--out", out, "--days", "30")
        self.assertEqual(rc, 0, se)
        self.assertIn("serial 2", so)
        self.assertNotIn(self.env.pub["root"], so + se)
        rel, sig = os.path.join(out, "launcher-release.json"), os.path.join(out, "launcher-release.json.sig")
        rc, so, se = self.run_cli("launcher-release", "verify", "--trust", self.trust, "--release", rel, "--sig", sig,
                                  "--folder", d)
        self.assertEqual(rc, 0, se)
        self.assertIn("matches", so)
        write(os.path.join(d, "Launcher.exe"), b"changed")
        rc, so, se = self.run_cli("launcher-release", "verify", "--trust", self.trust, "--release", rel, "--sig", sig,
                                  "--folder", d)
        self.assertEqual(rc, 1)
        self.assertIn("differs: Launcher.exe", so)

    def test_issue_with_the_signing_key_is_a_plain_error_and_writes_nothing(self):
        out = self.env.path("rel")
        rc, so, se = self.run_cli("launcher-release", "issue", "--trust", self.trust, "--root-key",
                                  self.env.key["signing"], "--folder", folder(self.env), "--version", "5.1",
                                  "--serial", "2", "--out", out)
        self.assertEqual(rc, 1)
        self.assertIn("trusted root keys", se)
        self.assertFalse(os.path.exists(out))

    def test_verify_with_an_old_serial_fails_plainly(self):
        data = release_doc([entry()], serial=2)
        write(self.env.path("r.json"), data)
        write(self.env.path("r.sig"), sign(self.env, "root", data))
        rc, so, se = self.run_cli("launcher-release", "verify", "--trust", self.trust, "--release",
                                  self.env.path("r.json"), "--sig", self.env.path("r.sig"), "--now", str(NOW),
                                  "--min-serial", "5")
        self.assertEqual(rc, 1)
        self.assertIn("older than", se)


if __name__ == "__main__":
    unittest.main()
