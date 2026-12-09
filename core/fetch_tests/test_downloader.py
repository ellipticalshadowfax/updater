import os
import shutil
import unittest

from tests.helpers import (ALL_PATHS, ATLAS, ATLAS1, ATLAS2, LESSON, ROME, NOW, content_files, read, sha, snapshot, tamper,
                           write)
from libsync import library, state
from libsync.errors import BadSignature, InsufficientSpace
from fetch.errors import Cancelled, HashMismatch, NetworkError, ServerError
from .base import BIG, BIG_COL, ONION, Base, big_source
from tests.helpers import Env, BRIDGES_SIZE

TOTAL = 120 + 300 + 150 + 140 + 800 + 800 + 1500 + 2000 + 5000 + BRIDGES_SIZE


def lib_state_bytes(lib):
    p = os.path.join(lib, ".library", "state.json")
    return read(p) if os.path.exists(p) else None


class Staged(Base, unittest.TestCase):
    """The public stages that Fetcher.run is made of (used by the launcher adapter, which previews between them)."""

    def setUp(self):
        self.setup_world()

    def test_stage_metadata_makes_a_metadata_only_pack(self):
        f = self.fetcher()
        f.fetch_metadata()
        pack = f.stage_metadata()
        self.assertEqual(pack, f.pack)
        self.assertEqual(sorted(os.listdir(pack)),
                         ["delegation.json", "delegation.json.sig", "manifest.json", "manifest.json.sig"])
        self.assertEqual(self.store_requests(), [])

    def test_download_needed_then_import_by_the_caller(self):
        from libsync import importer
        f = self.fetcher()
        f.fetch_metadata()
        pack = f.stage_metadata()
        pv = importer.preview_pack(self.lib, pack, self.env.anchors, now=NOW, free_bytes=10 ** 9, reserve=0, consume=True)
        pp = importer.plan_pack(self.lib, pack, self.env.anchors, now=NOW)
        self.assertEqual(sum(s for _, s in pp.missing), TOTAL)
        self.assertEqual(f.download_needed(pp.missing, pv), [])
        self.assertEqual(f.transferred, TOTAL)
        res = importer.import_pack(self.lib, pack, self.env.anchors, now=NOW, free_bytes=10 ** 9, reserve=0, consume=True)
        self.assertEqual(res.added, len(ALL_PATHS))

    def test_download_needed_checks_space_before_the_first_byte(self):
        from libsync import importer
        f = self.fetcher(free_bytes=TOTAL // 2)
        f.fetch_metadata()
        pack = f.stage_metadata()
        pv = importer.preview_pack(self.lib, pack, self.env.anchors, now=NOW, free_bytes=TOTAL // 2, reserve=0, consume=True)
        pp = importer.plan_pack(self.lib, pack, self.env.anchors, now=NOW)
        with self.assertRaises(InsufficientSpace):
            f.download_needed(pp.missing, pv)
        self.assertEqual(self.store_requests(), [])

    def test_unavailable_files_are_reported_not_fatal(self):
        from libsync import importer
        h = self.env.entry(self.pack, LESSON)["h"]
        self.onion.missing.add("/store/" + h)
        f = self.fetcher()
        f.fetch_metadata()
        pack = f.stage_metadata()
        pv = importer.preview_pack(self.lib, pack, self.env.anchors, now=NOW, free_bytes=10 ** 9, reserve=0, consume=True)
        pp = importer.plan_pack(self.lib, pack, self.env.anchors, now=NOW)
        self.assertEqual(f.download_needed(pp.missing, pv), [h[:8]])


class Fresh(Base, unittest.TestCase):
    def setUp(self):
        self.setup_world()

    def test_fresh_fetch_imports_everything(self):
        res = self.fetcher().run()
        self.assertEqual(res.status, "imported")
        self.assertEqual(res.import_result.added, len(ALL_PATHS))
        self.assertEqual(res.downloaded_bytes, TOTAL)
        want = dict((k, v) for k, v in content_files(self.pack).items() if k.startswith("store/") is False)
        self.assertEqual(read(os.path.join(self.lib, *ROME.split("/"))), read(os.path.join(self.src, "placeholder-history-en", "ancient", "rome.txt")))
        self.assertEqual(sorted(state.load_state(self.lib)["have"]), sorted(self.env.manifest(self.pack)["files"][i]["path"] for i in range(len(ALL_PATHS))))

    def test_work_folder_removed_after_success(self):
        self.fetcher().run()
        self.assertFalse(os.path.exists(os.path.join(self.lib, ".library", "fetch")))

    def test_requests_carry_no_identifiers(self):
        self.fetcher().run()
        self.assertTrue(self.onion.requests)
        for _path, hdr in self.onion.requests:
            self.assertEqual(sorted(hdr), ["accept-encoding", "host"])      # keep-alive: no Connection header
        self.assertEqual(set(h for h, _ in self.socks.connects), {ONION})

    def test_metadata_is_fetched_before_content_and_in_priority_order(self):
        self.fetcher().run()
        p = self.onion.paths()
        self.assertEqual(p[:4], ["/manifest.json", "/manifest.json.sig", "/delegation.json", "/delegation.json.sig"])
        man = self.env.manifest(self.pack)
        h = dict((e["path"], e["h"]) for e in man["files"])
        order = [x[len("/store/"):] for x in p[4:]]
        self.assertLess(order.index(h[ROME]), order.index(h[ATLAS1]))
        self.assertLess(order.index(h[ATLAS1]), order.index(h[LESSON]))

    def test_nothing_new_downloads_nothing(self):
        self.fetcher().run()
        self.onion.requests[:] = []
        res = self.fetcher().run()
        self.assertEqual(res.status, "imported")
        self.assertEqual(self.store_requests(), [])

    def test_older_server_never_rolls_back(self):
        lib, _ = self.env.installed(version=2)
        before = snapshot(lib)
        res = self.fetcher(lib).run()
        self.assertEqual(res.status, "newer_local")
        self.assertEqual(self.store_requests(), [])
        self.assertEqual(content_files(lib), dict((k, v) for k, v in before.items() if not k.startswith(".library")))

    def test_progress_and_cancel(self):
        events = []
        self.fetcher(progress=lambda *a: events.append(a)).run()
        self.assertEqual(events[-1], ("import", 1, 1))
        self.assertIn(("download", TOTAL, TOTAL), events)
        lib2 = self.env.lib()
        with self.assertRaises(Cancelled):
            self.fetcher(lib2, cancel=lambda: True).run()
        self.assertEqual(content_files(lib2), {})


class Resume(Base, unittest.TestCase):
    def setUp(self):
        self.env0 = None
        env = Env(self)
        src, self.data = big_source(env)
        self.setup_world(source=src)
        self.big = sha(self.data)
        self.path = "/store/" + self.big

    def test_resume_after_interruption_in_a_later_run(self):
        self.onion.cut[self.path] = 100000
        self.assertEqual(self.fetcher(retries=0).run().status, "partial")
        self.assertFalse(os.path.exists(os.path.join(self.lib, *BIG.split("/"))))   # never a half file
        part = os.path.join(self.lib, ".library", "fetch", "partial", self.big + ".part")
        self.assertEqual(os.path.getsize(part), 100000)
        self.onion.requests[:] = []
        res = self.fetcher().run()
        big_reqs = [h for p, h in self.onion.requests if p == self.path]
        self.assertEqual([h.get("range") for h in big_reqs], ["bytes=100000-"])
        self.assertEqual(read(os.path.join(self.lib, *BIG.split("/"))), self.data)
        self.assertEqual(res.downloaded_bytes, 200000)          # the small files arrived in the first run: only the rest of the big one

    def test_resume_within_one_run(self):
        self.onion.cut[self.path] = 50000
        self.fetcher().run()
        ranges = [h.get("range") for p, h in self.onion.requests if p == self.path]
        self.assertEqual(ranges, [None, "bytes=50000-"])
        self.assertEqual(read(os.path.join(self.lib, *BIG.split("/"))), self.data)

    def test_damaged_partial_is_refetched(self):
        self.onion.cut[self.path] = 100000
        self.assertEqual(self.fetcher(retries=0).run().status, "partial")
        tamper(os.path.join(self.lib, ".library", "fetch", "partial", self.big + ".part"))
        self.onion.requests[:] = []
        self.fetcher().run()
        ranges = [h.get("range") for p, h in self.onion.requests if p == self.path]
        self.assertEqual(ranges, ["bytes=100000-", None])               # resumed, failed the hash, started over
        self.assertEqual(read(os.path.join(self.lib, *BIG.split("/"))), self.data)

    def test_damaged_completed_file_from_earlier_run_is_refetched(self):
        f = self.fetcher()
        f.download_one(self.big, len(self.data))
        final = os.path.join(f.store, self.big)
        tamper(final)
        self.onion.requests[:] = []
        self.fetcher().download_one(self.big, len(self.data))
        self.assertEqual(read(final), self.data)
        self.assertEqual(len(self.store_requests()), 1)

    def test_good_completed_file_is_not_fetched_again(self):
        f = self.fetcher()
        f.download_one(self.big, len(self.data))
        self.onion.requests[:] = []
        self.fetcher().download_one(self.big, len(self.data))
        self.assertEqual(self.onion.requests, [])

    def test_server_that_ignores_range_still_works(self):
        self.onion.cut[self.path] = 70000
        self.assertEqual(self.fetcher(retries=0).run().status, "partial")
        self.onion.no_range = True
        self.fetcher().run()
        self.assertEqual(read(os.path.join(self.lib, *BIG.split("/"))), self.data)

    def test_server_that_keeps_sending_bad_bytes_is_given_up_on(self):
        bad = bytearray(self.data)
        bad[5] ^= 1
        self.onion.overrides[self.path] = bytes(bad)
        res = self.fetcher().run()                                    # the other files still arrive: only this one fails
        self.assertEqual((res.status, res.failed), ("partial", [self.big[:8]]))
        self.assertNotIn(BIG, content_files(self.lib))
        self.assertEqual(self.store_requests().count(self.path), 3)   # 1 try + 2 refetches
        with self.assertRaises(HashMismatch):                         # and when nothing else arrived it is the old error
            f = self.fetcher(self.env.lib())
            f.fetch_metadata()
            f.download_one(self.big, len(self.data))

    def test_wrong_length_from_server_is_rejected(self):
        self.onion.overrides[self.path] = self.data + b"extra"
        res = self.fetcher().run()
        self.assertEqual((res.status, res.failed), ("partial", [self.big[:8]]))
        self.assertNotIn(BIG, content_files(self.lib))
        with self.assertRaises(ServerError):
            f = self.fetcher(self.env.lib())
            f.fetch_metadata()
            f.download_one(self.big, len(self.data))


class Hostile(Base, unittest.TestCase):
    def setUp(self):
        self.setup_world()

    def reject_clean(self, exc):
        with self.assertRaises(exc):
            self.fetcher().run()
        self.assertEqual(self.store_requests(), [])
        self.assertEqual(content_files(self.lib), {})
        self.assertIsNone(lib_state_bytes(self.lib))

    def test_tampered_manifest_is_rejected_before_any_download(self):
        data = bytearray(read(os.path.join(self.pack, "manifest.json")))
        data[len(data) // 2] ^= 1
        self.onion.overrides["/manifest.json"] = bytes(data)
        self.reject_clean(BadSignature)

    def test_tampered_signature_is_rejected(self):
        self.onion.overrides["/manifest.json.sig"] = b"\0" * 64
        self.reject_clean(BadSignature)

    def test_manifest_signed_by_an_untrusted_key_is_rejected(self):
        deleg = self.env.issue(signer="rogue_root", signing="rogue")
        pack = self.env.build(signing="rogue", deleg=deleg)
        self.onion.root = pack
        self.reject_clean(BadSignature)

    def test_oversized_metadata_is_rejected(self):
        self.onion.overrides["/delegation.json.sig"] = b"x" * 5000
        self.reject_clean(ServerError)

    def test_missing_metadata_is_rejected(self):
        self.onion.missing.add("/manifest.json")
        self.reject_clean(ServerError)

    def test_old_manifest_replayed_after_newer_import_is_ignored(self):
        self.fetcher().run()
        v1 = self.env.clone(self.pack)
        src = self.env.source()
        write(os.path.join(src, "placeholder-history-en", "ancient", "rome.txt"), "new rome")
        v2 = self.env.build(source=src, version=2)
        self.onion.root = v2
        self.fetcher().run()
        self.onion.root = v1
        self.assertEqual(self.fetcher().run().status, "newer_local")
        self.assertEqual(read(os.path.join(self.lib, *ROME.split("/"))), b"new rome")


class Space(Base, unittest.TestCase):
    def setUp(self):
        self.setup_world()

    def test_insufficient_space_blocks_before_any_download(self):
        with self.assertRaises(InsufficientSpace) as cm:
            self.fetcher(free_bytes=TOTAL - 1).run()
        self.assertEqual(cm.exception.shortfall, 1)
        self.assertEqual(self.store_requests(), [])
        self.assertEqual(content_files(self.lib), {})

    def test_exact_fit_is_allowed(self):
        self.fetcher(free_bytes=TOTAL).run()

    def test_without_hard_links_a_second_copy_is_budgeted(self):
        with self.assertRaises(InsufficientSpace):
            self.fetcher(free_bytes=2 * TOTAL - 1, stage_copies=1).run()

    def test_reserve_is_enforced(self):
        with self.assertRaises(InsufficientSpace):
            self.fetcher(free_bytes=TOTAL, reserve=1).run()
        self.assertEqual(self.store_requests(), [])

    def test_resumed_bytes_do_not_count_twice(self):
        self.onion.cut["/store/" + self.env.entry(self.pack, LESSON)["h"]] = 3000
        self.assertEqual(self.fetcher(retries=0).run().status, "partial")
        # only the rest of the lesson is left: everything else is installed, 3000 bytes are on disk
        with self.assertRaises(InsufficientSpace):
            self.fetcher(free_bytes=1999).run()
        self.assertEqual(self.fetcher(free_bytes=2000).run().status, "imported")

    def test_space_check_uses_the_real_check_hook(self):
        with self.assertRaises(InsufficientSpace):
            self.fetcher(free_bytes=lambda lib: 10).run()


class Collections(Base, unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src = self.env.source()
        self.lib, _ = self.env.installed(source=self.src)
        self.v1_files = content_files(self.lib)
        self.v1_state = lib_state_bytes(self.lib)
        write(os.path.join(self.src, ATLAS, "atlas-part1.bin"), b"NEW1" * 300)
        write(os.path.join(self.src, ATLAS, "atlas-part2.bin"), b"NEW2" * 300)
        write(os.path.join(self.src, "placeholder-history-en", "ancient", "rome.txt"), "new rome")
        self.pack = self.env.build(source=self.src, version=2)
        self.serve(self.pack)

    def test_interrupted_atomic_collection_stays_whole_at_the_old_version(self):
        self.onion.cut["/store/" + self.env.entry(self.pack, ATLAS2)["h"]] = 100
        old = [read(os.path.join(self.lib, *r.split("/"))) for r in (ATLAS1, ATLAS2)]
        res = self.fetcher(retries=0).run()
        self.assertEqual(res.status, "partial")
        self.assertEqual(res.import_result.deferred, [ATLAS])
        self.assertEqual([read(os.path.join(self.lib, *r.split("/"))) for r in (ATLAS1, ATLAS2)], old)
        self.assertEqual(read(os.path.join(self.lib, *ROME.split("/"))), b"new rome")   # the rest moved on

    def test_atomic_collection_the_server_cannot_complete_stays_at_the_old_version(self):
        self.onion.missing.add("/store/" + self.env.entry(self.pack, ATLAS2)["h"])
        res = self.fetcher().run()
        self.assertEqual(res.import_result.deferred, [ATLAS])
        self.assertEqual(len(res.unavailable), 1)
        ref, _ = self.env.installed()
        self.assertEqual(read(os.path.join(self.lib, *ATLAS1.split("/"))), read(os.path.join(ref, *ATLAS1.split("/"))))
        self.assertEqual(read(os.path.join(self.lib, *ROME.split("/"))), b"new rome")   # other collections move on

    def test_complete_atomic_collection_installs_whole(self):
        res = self.fetcher().run()
        self.assertEqual(res.import_result.deferred, [])
        self.assertEqual(read(os.path.join(self.lib, *ATLAS1.split("/"))), b"NEW1" * 300)
        self.assertEqual(read(os.path.join(self.lib, *ATLAS2.split("/"))), b"NEW2" * 300)

    def test_only_needed_files_are_downloaded(self):
        self.fetcher().run()
        got = set(p[len("/store/"):] for p in self.store_requests())
        want = set(self.env.entry(self.pack, p)["h"] for p in (ATLAS1, ATLAS2, ROME))
        self.assertEqual(got, want)

    def test_user_removed_files_are_not_fetched(self):
        library.remove_files(self.lib, [LESSON])
        write(os.path.join(self.src, "placeholder-video-480p", "other.mp4"), b"other" * 50)
        pack = self.env.build(source=self.src, version=3)
        self.serve(pack)
        self.fetcher().run()
        self.assertIn("/store/" + self.env.entry(pack, "Video/480p/other.mp4")["h"], self.store_requests())
        self.assertNotIn("/store/" + self.env.entry(pack, LESSON)["h"], self.store_requests())

    def test_tombstoned_file_stays_removed(self):
        library.remove_files(self.lib, [LESSON])
        self.fetcher().run()
        self.assertFalse(os.path.exists(os.path.join(self.lib, *LESSON.split("/"))))


if __name__ == "__main__":
    unittest.main()
