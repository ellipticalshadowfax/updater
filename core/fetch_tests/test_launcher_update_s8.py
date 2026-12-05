"""Client side: finding a launcher release, the changed set, the ask-first rule and the download of only
the changed files through the existing Fetcher. Fake onion and fake SOCKS only; nothing contacts a real host."""
import hashlib
import os
import unittest

from nacl.signing import SigningKey

from libsync import launcher_release as LR
from libsync.errors import InsufficientSpace
from libsync.launcher_release import LauncherReleaseRefused
from libsync.util import canonical
from fetch import launcher_update as LU
from fetch.errors import HashMismatch
from tests.helpers import NOW, SYSTEM, read, write
from .base import Base

LATER = NOW + 86400
OLD = {"Launcher.exe": b"exe-1", "_internal/base.bin": b"base" * 1000, "_internal/code.pyc": b"code-1",
       "Tor/tor.exe": b"tor" * 5000}
NEW = dict(OLD, **{"Launcher.exe": b"exe-2", "_internal/code.pyc": b"code-2", "_internal/added.pyc": b"added"})


def sha(b):
    return hashlib.sha256(b).hexdigest()


def doc(files, serial=3, version="5.0", expires=LATER):
    return canonical({"format": 1, "version": version, "serial": serial, "expires": expires,
                      "files": [{"path": p, "sha256": sha(d), "size": len(d)} for p, d in sorted(files.items())]})


class World(Base, unittest.TestCase):
    def setUp(self):
        self.setup_world()
        self.app = self.env.path("drive")
        for rel, data in OLD.items():
            write(os.path.join(self.app, *rel.split("/")), data)

    def sign(self, who, data):
        return SigningKey(read(self.env.key[who])).sign(data).signature

    def publish(self, files=NEW, serial=3, who="root", data=None, expires=LATER, version="5.0"):
        """A server whose System collection carries the release, and whose store holds the launcher files."""
        data = doc(files, serial, version, expires) if data is None else data
        sig = self.sign(who, data)
        src = self.env.source()
        write(os.path.join(src, SYSTEM, "launcher-release.json"), data)
        write(os.path.join(src, SYSTEM, "launcher-release.json.sig"), sig)
        pack = self.env.build(source=src, version=2)
        for blob in files.values():
            write(os.path.join(pack, "store", sha(blob)), blob)
        self.serve(pack)
        self.pack_dir = pack
        return data, sig

    def preview(self):
        f = self.fetcher()
        f.fetch_metadata()
        return f, f.fetch_small_files(LU.wanted())

    def offer(self, fetched, **kw):
        kw.setdefault("now", NOW)
        return LU.find_offer(self.lib, self.env.anchors, self.app, fetched=fetched, **kw)


class Find(World):
    def test_only_the_changed_and_new_files_are_in_the_offer(self):
        self.publish()
        _f, got = self.preview()
        offer = self.offer(got)
        self.assertEqual(sorted(f.path for f in offer.changed), ["Launcher.exe", "_internal/added.pyc", "_internal/code.pyc"])
        self.assertEqual(offer.download_bytes, len(b"exe-2") + len(b"added") + len(b"code-2"))
        self.assertEqual((offer.version, offer.serial), ("5.0", 3))

    def test_the_preview_fetches_only_the_release_files(self):
        self.publish()
        self.preview()
        self.assertEqual(len(self.store_requests()), 2)

    def test_a_folder_that_already_matches_has_no_offer(self):
        self.publish(files=OLD)
        _f, got = self.preview()
        self.assertIsNone(self.offer(got))

    def test_same_size_different_content_counts_as_changed(self):
        files = dict(OLD, **{"_internal/code.pyc": b"code-9"})
        self.publish(files=files)
        _f, got = self.preview()
        self.assertEqual([f.path for f in self.offer(got).changed], ["_internal/code.pyc"])

    def test_no_release_file_means_no_offer_and_no_error(self):
        self.assertIsNone(self.offer({}))

    def test_an_installed_record_at_the_same_or_higher_serial_means_no_offer(self):
        data, sig = self.publish(serial=3)
        write(os.path.join(self.app, LU.INSTALLED), data)
        write(os.path.join(self.app, LU.INSTALLED_SIG), sig)
        _f, got = self.preview()
        self.assertIsNone(self.offer(got))

    def test_a_release_that_was_rolled_back_is_not_offered_again(self):
        self.publish(serial=3)
        _f, got = self.preview()
        self.assertIsNone(self.offer(got, skip_serial=3))
        self.assertIsNotNone(self.offer(got, skip_serial=2))

    def test_the_library_copy_is_used_when_nothing_was_fetched(self):
        self.publish()
        self.env.do_import(self.lib, self.pack_dir)
        offer = self.offer({})
        self.assertEqual(offer.serial, 3)


class Refusals(World):
    def refused(self, fetched, *words, **kw):
        with self.assertRaises(LauncherReleaseRefused) as c:
            self.offer(fetched, **kw)
        for w in ("Nothing was changed",) + words:
            self.assertIn(w, str(c.exception))

    def test_a_signing_key_only_signature_is_refused(self):
        self.publish(who="signing")
        _f, got = self.preview()
        self.refused(got, "main key")

    def test_an_expired_release_is_refused_and_names_the_clock(self):
        self.publish()
        _f, got = self.preview()
        self.refused(got, "expired", "date on this computer", now=LATER + 1)

    def test_a_replay_of_an_older_release_is_refused(self):
        self.publish(serial=5)
        _f, got = self.preview()
        self.assertIsNotNone(self.offer(got))
        self.assertEqual(LU.load_memory(self.lib)[0], 5)
        self.publish(serial=4)
        _f, old = self.preview()
        self.refused(old, "older than")

    def test_a_different_file_under_the_same_serial_is_refused(self):
        self.publish(serial=5)
        _f, got = self.preview()
        self.offer(got)
        self.publish(files=dict(NEW, **{"Launcher.exe": b"exe-evil"}), serial=5)
        _f, other = self.preview()
        self.refused(other, "same number")

    def test_nothing_is_written_to_the_drive_by_a_refusal(self):
        self.publish(who="signing")
        _f, got = self.preview()
        before = sorted(os.listdir(self.app))
        self.refused(got)
        self.assertEqual(sorted(os.listdir(self.app)), before)
        self.assertEqual(LU.load_memory(self.lib), (0, None))


class Download(World):
    def staged(self):
        return self.env.path("staged")

    def test_the_user_must_have_said_yes(self):
        self.publish()
        f, got = self.preview()
        offer = self.offer(got)
        for yes in (False, None, 1, "yes"):
            with self.assertRaises(LU.NotAsked):
                LU.download_changed(f, offer, self.staged(), accepted=yes)
        self.assertEqual(len(self.store_requests()), 2)          # still only the release files
        self.assertFalse(os.path.exists(self.staged()))

    def test_only_the_changed_files_are_requested_and_arrive_whole(self):
        self.publish()
        f, got = self.preview()
        offer = self.offer(got)
        n = LU.download_changed(f, offer, self.staged(), accepted=True)
        self.assertEqual(n, 3)
        want = {"/store/" + sha(NEW[p]) for p in ("Launcher.exe", "_internal/code.pyc", "_internal/added.pyc")}
        self.assertEqual(set(self.store_requests()) - set(self.store_requests()[:2]), want)
        for p in ("Launcher.exe", "_internal/code.pyc", "_internal/added.pyc"):
            self.assertEqual(read(os.path.join(self.staged(), *p.split("/"))), NEW[p])
        self.assertFalse(os.path.exists(os.path.join(self.staged(), "Tor")))

    def test_a_wrong_file_from_the_server_is_refused(self):
        self.publish()
        f, got = self.preview()
        offer = self.offer(got)
        self.onion.overrides["/store/" + sha(b"exe-2")] = b"exe-X"          # same length, wrong bytes
        with self.assertRaises(HashMismatch):
            LU.download_changed(f, offer, self.staged(), accepted=True)
        self.assertFalse(os.path.exists(os.path.join(self.staged(), "Launcher.exe")))

    def test_a_file_the_server_lacks_stops_the_job_plainly(self):
        self.publish()
        f, got = self.preview()
        offer = self.offer(got)
        self.onion.missing.add("/store/" + sha(b"code-2"))
        with self.assertRaises(LauncherReleaseRefused) as c:
            LU.download_changed(f, offer, self.staged(), accepted=True)
        self.assertIn("Nothing was changed", str(c.exception))

    def test_not_enough_room_is_reported_before_the_first_byte(self):
        self.publish()
        f, got = self.preview()
        offer = self.offer(got)
        before = len(self.store_requests())
        with self.assertRaises(InsufficientSpace):
            LU.download_changed(f, offer, self.staged(), accepted=True, free_bytes=10, reserve=0)
        self.assertEqual(len(self.store_requests()), before)

    def test_the_same_content_under_two_names_is_fetched_once(self):
        files = dict(NEW, **{"_internal/copy.pyc": b"code-2"})
        self.publish(files=files)
        f, got = self.preview()
        offer = self.offer(got)
        LU.download_changed(f, offer, self.staged(), accepted=True)
        self.assertEqual(self.store_requests().count("/store/" + sha(b"code-2")), 1)
        self.assertEqual(read(os.path.join(self.staged(), "_internal", "copy.pyc")), b"code-2")


class Installed(World):
    def test_installed_release_reads_the_record_and_ignores_expiry(self):
        data, sig = self.publish()
        write(os.path.join(self.app, LU.INSTALLED), data)
        write(os.path.join(self.app, LU.INSTALLED_SIG), sig)
        got = LU.installed_release(self.app, self.env.anchors)
        self.assertEqual((got.version, got.serial), ("5.0", 3))

    def test_a_record_signed_by_the_wrong_key_or_missing_is_ignored(self):
        self.assertIsNone(LU.installed_release(self.app, self.env.anchors))
        data = doc(NEW)
        write(os.path.join(self.app, LU.INSTALLED), data)
        write(os.path.join(self.app, LU.INSTALLED_SIG), self.sign("signing", data))
        self.assertIsNone(LU.installed_release(self.app, self.env.anchors))


if __name__ == "__main__":
    unittest.main()
