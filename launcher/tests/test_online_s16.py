"""Download scalability in the launcher adapter: files that could not be fetched, the double-space note, the
retry budget for Tor. Against the fetch_tests fakes; no real Tor."""
import os
import unittest

from launcher import online, strings
from launcher.tests.support import H
from launcher.tests.test_online import TOTAL, Base
from fetch.downloader import FilesFailed
from fetch.errors import NetworkError
from fetch_tests.servers import FakeSocks
from fetch_tests.test_scale_s16 import Rearm

BIG = "Video/480p/big.mp4"
ROOM = (16 << 20) + TOTAL * 3 // 2           # the 16 MiB reserve and one and a half downloads: one copy fits, two do not


class Failed(Base):
    def setUp(self):
        self.build()
        src = self.env.source()
        H.write(os.path.join(src, "placeholder-video-480p", "big.mp4"), bytes(bytearray(i & 255 for i in range(200000))))
        self.build(source=src)
        self.onion = Rearm(self, self.pack)                          # drops a file for good when told to
        self.socks = FakeSocks(self, self.onion.port)
        self.h = self.env.entry(self.pack, BIG)["h"]

    def test_one_file_that_cannot_be_fetched_is_reported_and_the_rest_is_installed(self):
        L = self.launcher()
        self.fetcher.fetcher_kwargs = {"retries": 0}
        self.onion.always_cut["/store/" + self.h] = 0
        r = L.online_apply(L.online_preview().value)
        self.assertTrue(r.ok, r.error and r.error.detail)
        self.assertTrue(r.value.partial)                             # salvaged: what arrived is installed
        self.assertEqual(self.fetcher.failed, [self.h[:8]])
        self.assertTrue(os.path.isfile(os.path.join(L.config.library, *H.ROME.split("/"))))
        self.assertFalse(os.path.exists(os.path.join(L.config.library, *BIG.split("/"))))
        self.onion.always_cut.clear()                                # next run: only that file
        self.onion.requests[:] = []
        done = L.online_apply(L.online_preview().value)
        self.assertTrue(done.ok, done.error and done.error.detail)
        self.assertEqual(self.fetcher.failed, [])
        self.assertEqual(self.store_requests(), ["/store/" + self.h])

    def test_fetch_files_raises_files_failed_which_is_a_network_error(self):
        L = self.launcher()
        self.fetcher.fetcher_kwargs = {"retries": 0}
        self.onion.always_cut["/store/" + self.h] = 0
        pack = self.fetcher.fetch_manifest(os.path.join(L.config.library, "x"))
        with self.assertRaises(FilesFailed) as cm:
            self.fetcher.fetch_files(pack, None)
        self.assertIsInstance(cm.exception, NetworkError)
        self.assertEqual(cm.exception.failed, [self.h[:8]])

    def test_the_texts_exist_in_both_languages(self):
        for table in (strings.EN, strings.ES):
            self.assertIn("{n}", table["online.files_failed"])


class Space(Base):
    def setUp(self):
        self.build()

    def test_a_drive_that_can_link_has_no_note(self):
        L = self.launcher()
        L.online_preview()
        self.assertFalse(self.fetcher.copy_on_import)
        self.assertIsNone(self.fetcher.space_note(10 ** 6))
        self.assertEqual(self.fetcher.extra_copy_bytes(10 ** 6), 0)

    def test_a_drive_that_cannot_link_says_the_download_space_is_needed_twice(self):
        L = self.launcher()
        L.online_preview()
        self.fetcher.fetcher._link = False                           # as the probe finds on exFAT/FAT32
        self.assertTrue(self.fetcher.copy_on_import)
        note = self.fetcher.space_note(123456)
        self.assertEqual((note["code"], note["extra_bytes"]), ("copy_on_import", 123456))
        self.assertIn("twice", note["text"])

    def test_without_a_session_there_is_nothing_to_say(self):
        L = self.launcher()
        self.assertFalse(self.fetcher.copy_on_import)
        self.assertIsNone(self.fetcher.space_note(5))

    def test_the_same_room_is_enough_when_the_drive_can_link(self):
        L = self.launcher(free=ROOM)
        done = L.online_apply(L.online_preview().value)
        self.assertTrue(done.ok, done.error and done.error.detail)

    def test_the_apply_space_check_counts_the_copy(self):
        L = self.launcher(free=ROOM)                          # room for the download, not for the copy too
        r = L.online_preview()
        self.fetcher.fetcher._link = False
        r2 = L.online_apply(r.value)
        self.assertEqual(r2.error.key, "space")
        self.assertEqual(self.store_requests(), [])


class Retries(Base):
    def setUp(self):
        self.build()

    def test_tor_gets_the_longer_retry_budget_unless_told_otherwise(self):
        L = self.launcher()
        L.online_preview()
        self.assertEqual(self.fetcher.fetcher.retries, online.TOR_RETRIES)
        L = self.launcher()
        self.fetcher.fetcher_kwargs = {"retries": 1}
        L.online_preview()
        self.assertEqual(self.fetcher.fetcher.retries, 1)


if __name__ == "__main__":
    unittest.main()
