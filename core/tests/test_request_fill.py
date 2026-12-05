import json
import os
import unittest

from tests.helpers import (Env, NOW, HIST, HIST_ES, ATLAS, AUDIO, VIDEO, ROME, GREECE, WW2, ROMA, ATLAS1,
                           ATLAS2, TALK, INTRO, LESSON, ALL_PATHS, SYSTEM, BRIDGES_FILE, BRIDGES_SIZE, sha, read, write, snapshot, YEAR)
from libsync import fill, library, request, state
from libsync.errors import ExpiredKey, InvalidRequest

ALL_TYPES = ["books", "data", "audio", "video"]


class Fixture(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src = self.env.source()
        self.donor, self.pack = self.env.installed(source=self.src)
        self.man = self.env.manifest(self.pack)
        self.size = {e["path"]: e["size"] for e in self.man["files"]}
        self.books = self.size[ROME] + self.size[GREECE] + self.size[WW2] + self.size[ROMA]
        self.atlas = self.size[ATLAS1] + self.size[ATLAS2]

    def req(self, lib=None, max_bytes=10 ** 9, **kw):
        lib = lib or self.env.lib()
        kw.setdefault("types", ALL_TYPES)
        out = self.env.path("req-%d.json" % self.env.n)
        self.env.n += 1
        request.write_request(lib, out, max_bytes=max_bytes, **kw)
        return out

    def fill(self, req, donor=None, **kw):
        out = self.env.uniq("fillpack")
        kw.setdefault("now", NOW)
        report = fill.fill_pack(donor or self.donor, req, out, self.env.anchors, **kw)
        return out, report

    def sent(self, out):
        return sorted(os.listdir(os.path.join(out, "store"))) if os.path.isdir(os.path.join(out, "store")) else []

    def hashes(self, *paths):
        return sorted(self.env.entry(self.pack, x)["h"] for x in paths)


class Request(Fixture):
    def test_shape_and_no_identifiers(self):
        lib = self.donor
        r = request.make_request(lib, types=["books"], max_bytes=5)
        self.assertEqual(sorted(r), ["format", "have", "manifest_version", "max_bytes", "want"])
        self.assertEqual(sorted(r["want"]), ["collections", "langs", "types"])
        self.assertEqual(r["have"], sorted(r["have"]))
        self.assertEqual(len(r["have"]), len(ALL_PATHS))
        self.assertTrue(all(len(h) == 16 and h == h.lower() for h in r["have"]))
        text = json.dumps(r)
        for needle in (os.path.basename(lib), "Books", "txt", "time", "id"):
            self.assertNotIn(needle, text.replace("have", "").replace("max_bytes", "").replace("manifest_version", ""))

    def test_request_is_deterministic(self):
        a = request.make_request(self.donor, types=["books"], max_bytes=5)
        b = request.make_request(self.donor, types=["books"], max_bytes=5)
        self.assertEqual(a, b)

    def test_empty_library_requests_everything_missing(self):
        r = request.make_request(self.env.lib(), max_bytes=1)
        self.assertEqual((r["have"], r["manifest_version"]), ([], 0))

    def test_files_missing_on_disk_are_not_listed_as_had(self):
        os.remove(os.path.join(self.donor, *ROME.split("/")))
        r = request.make_request(self.donor, max_bytes=1)
        self.assertNotIn(self.env.entry(self.pack, ROME)["h"][:16], r["have"])


class Fill(Fixture):
    def test_everything_when_budget_allows(self):
        out, rep = self.fill(self.req())
        self.assertEqual({c: r["status"] for c, r in rep.items()},
                         {HIST: "complete", HIST_ES: "complete", ATLAS: "complete", AUDIO: "complete", VIDEO: "complete",
                          SYSTEM: "complete"})
        self.assertEqual(self.sent(out), self.hashes(*ALL_PATHS))
        for n in ("manifest.json", "manifest.json.sig", "delegation.json", "delegation.json.sig", "fill_report.json"):
            self.assertTrue(os.path.isfile(os.path.join(out, n)), n)
        self.assertEqual(json.loads(read(os.path.join(out, "fill_report.json")).decode()), rep)

    def test_priority_order_books_data_audio_video(self):
        budget = self.books + self.atlas + self.size[TALK] + self.size[INTRO] + BRIDGES_SIZE + 10   # System is a books-type collection
        out, rep = self.fill(self.req(max_bytes=budget))
        self.assertEqual(rep[HIST]["status"], "complete")
        self.assertEqual(rep[ATLAS]["status"], "complete")
        self.assertEqual(rep[AUDIO]["status"], "complete")
        self.assertEqual(rep[VIDEO], {"status": "partial", "sent": 1, "needed": 2, "reasons": ["no_space"]})
        self.assertEqual(self.sent(out), self.hashes(ROME, GREECE, WW2, ROMA, ATLAS1, ATLAS2, TALK, INTRO, BRIDGES_FILE))

    def test_lower_priority_never_starves_higher(self):
        out, rep = self.fill(self.req(max_bytes=self.books + BRIDGES_SIZE))
        self.assertEqual(rep[HIST]["status"], "complete")
        for c in (ATLAS, AUDIO, VIDEO):
            self.assertEqual(rep[c]["status"], "unfilled")
            self.assertEqual(rep[c]["sent"], 0)
            self.assertEqual(rep[c]["reasons"], ["no_space"])

    def test_atomic_collection_is_all_or_nothing(self):
        books_only = self.books + BRIDGES_SIZE      # books-type System collection comes first
        out, rep = self.fill(self.req(max_bytes=books_only + self.atlas - 1, types=["books", "data"]))
        self.assertEqual(rep[ATLAS], {"status": "unfilled", "sent": 0, "needed": 2, "reasons": ["no_space"]})
        self.assertEqual(self.sent(out), self.hashes(ROME, GREECE, WW2, ROMA, BRIDGES_FILE))
        out, rep = self.fill(self.req(max_bytes=books_only + self.atlas, types=["books", "data"]))
        self.assertEqual(rep[ATLAS]["status"], "complete")

    def test_non_atomic_collection_continues_past_a_file_that_does_not_fit(self):
        # order is rome(10), greece(20), ww2(100); greece is bigger than what is left after rome
        budget = self.size[ROME] + self.size[WW2]
        self.assertGreater(self.size[GREECE], self.size[WW2])
        out, rep = self.fill(self.req(max_bytes=budget, types=["books"], langs=["en"]))
        self.assertEqual(rep[HIST], {"status": "partial", "sent": 2, "needed": 3, "reasons": ["no_space"]})
        self.assertEqual(self.sent(out), self.hashes(ROME, WW2))

    def test_files_the_recipient_has_are_not_sent(self):
        recip = self.env.lib()
        # recipient already holds the books via an earlier fill
        out, _ = self.fill(self.req(max_bytes=10 ** 9, types=["books"]))
        self.env.do_import(recip, out)
        out2, rep = self.fill(self.req(lib=recip))
        self.assertEqual(rep[HIST], {"status": "complete", "sent": 0, "needed": 0, "reasons": []})
        self.assertEqual(self.sent(out2), self.hashes(ATLAS1, ATLAS2, TALK, INTRO, LESSON))

    def test_budget_counts_shared_content_once(self):
        src = self.env.source()
        write(os.path.join(src, "placeholder-video-480p", "intro-copy.mp4"),
              read(os.path.join(src, "placeholder-video-480p", "intro.mp4")))
        donor, pack = self.env.installed(source=src)
        req = self.env.path("r.json")
        request.write_request(self.env.lib(), req, types=["video"], max_bytes=self.size[INTRO] + self.size[LESSON])
        out = self.env.uniq("fp")
        rep = fill.fill_pack(donor, req, out, self.env.anchors, now=NOW)
        self.assertEqual(rep[VIDEO]["status"], "complete")
        self.assertEqual(rep[VIDEO]["needed"], 3)
        self.assertEqual(len(os.listdir(os.path.join(out, "store"))), 2)

    def test_donor_lacking_a_file(self):
        os.remove(os.path.join(self.donor, *GREECE.split("/")))
        out, rep = self.fill(self.req(types=["books"]))
        self.assertEqual(rep[HIST]["status"], "partial")
        self.assertEqual(rep[HIST]["reasons"], ["donor_lacks"])
        self.assertNotIn(self.env.entry(self.pack, GREECE)["h"], self.sent(out))

    def test_donor_lacking_part_of_atomic_collection_sends_none_of_it(self):
        os.remove(os.path.join(self.donor, *ATLAS2.split("/")))
        out, rep = self.fill(self.req(types=["data"]))
        self.assertEqual(rep[ATLAS], {"status": "unfilled", "sent": 0, "needed": 2, "reasons": ["donor_lacks"]})
        self.assertEqual(self.sent(out), [])

    def test_donor_with_wrong_size_file_does_not_send_it(self):
        write(os.path.join(self.donor, *ROME.split("/")), "edited by the donor")
        out, rep = self.fill(self.req(types=["books"]))
        self.assertNotIn(self.env.entry(self.pack, ROME)["h"], self.sent(out))

    def test_filters(self):
        _, rep = self.fill(self.req(types=["books"], langs=["es"]))
        self.assertEqual(sorted(rep), [HIST_ES])
        _, rep = self.fill(self.req(types=[], collections=[VIDEO]))
        self.assertEqual(sorted(rep), [VIDEO])
        _, rep = self.fill(self.req(types=["audio"], collections=[VIDEO]))
        self.assertEqual(sorted(rep), [AUDIO, VIDEO])
        _, rep = self.fill(self.req(types=[], langs=["es"]))
        self.assertEqual(sorted(rep), [HIST_ES])
        _, rep = self.fill(self.req(types=[]))
        self.assertEqual(len(rep), 6)

    def test_donor_library_is_not_modified(self):
        before = snapshot(self.donor)
        self.fill(self.req())
        self.assertEqual(snapshot(self.donor), before)

    def test_fill_output_imports_cleanly_and_second_fill_completes(self):
        recip = self.env.lib()
        out1, rep1 = self.fill(self.req(lib=recip, max_bytes=self.books + 50))
        self.env.do_import(recip, out1)
        self.assertTrue(os.path.isfile(os.path.join(recip, *ROME.split("/"))))
        self.assertFalse(os.path.exists(os.path.join(recip, "Data")))        # atlas deferred, not half sent
        out2, rep2 = self.fill(self.req(lib=recip))
        self.env.do_import(recip, out2)
        self.assertEqual(sorted(state.load_state(recip)["have"]), sorted(ALL_PATHS))
        for e in self.man["files"]:
            self.assertEqual(sha(read(os.path.join(recip, *e["path"].split("/")))), e["h"])

    def test_older_donor_pack_does_not_downgrade_newer_recipient(self):
        newer, _ = self.env.installed(source=self.src, version=1)       # donor at v1
        write(os.path.join(self.src, HIST, "modern", "coldwar.txt"), "cold war")
        recip = self.env.lib()
        self.env.do_import(recip, self.env.build(source=self.src, version=2))
        os.remove(os.path.join(recip, *ROME.split("/")))
        out, _ = self.fill(self.req(lib=recip), donor=newer)
        self.env.do_import(recip, out)
        self.assertEqual(state.load_state(recip)["version"], 2)
        self.assertTrue(os.path.isfile(os.path.join(recip, *ROME.split("/"))))

    def test_donor_with_expired_delegation_refuses(self):
        with self.assertRaises(ExpiredKey):
            self.fill(self.req(), now=NOW + 2 * YEAR)

    def test_donor_without_manifest_refuses(self):
        with self.assertRaises(Exception):
            self.fill(self.req(), donor=self.env.lib())


class HostileRequests(Fixture):
    def raw(self, obj, data=None):
        p = self.env.uniq("hostile") + ".json"
        write(p, data if data is not None else json.dumps(obj))
        return p

    def good(self, **over):
        r = {"format": 1, "manifest_version": 1, "want": {"types": ALL_TYPES, "langs": [], "collections": []},
             "max_bytes": 10 ** 9, "have": []}
        r.update(over)
        return r

    def test_not_json_or_not_object(self):
        for data in ("", "not json", "[]", "5", "null", "\xff\xfe"):
            with self.subTest(data=data):
                with self.assertRaises(InvalidRequest):
                    self.fill(self.raw(None, data))

    def test_wrong_format(self):
        for fmt in (2, "1", None, 0):
            with self.subTest(fmt=fmt):
                with self.assertRaises(InvalidRequest):
                    self.fill(self.raw(self.good(format=fmt)))

    def test_oversized_request(self):
        with self.assertRaises(InvalidRequest):
            self.fill(self.raw(None, " " * (6 << 20)))

    def test_junk_fields_are_ignored_not_trusted(self):
        r = self.good(have=["zz", 5, None, "A" * 16, "0" * 15, "0" * 17, ["x"], {"a": 1}],
                      want={"types": ["books", 5, None, "nonsense"], "langs": [3], "collections": ["../x", 4]},
                      extra={"anything": 1}, max_bytes=10 ** 9)
        out, rep = self.fill(self.raw(r))
        self.assertEqual(sorted(rep), [HIST, HIST_ES, SYSTEM])        # only valid "books"
        self.assertEqual(rep[HIST]["status"], "complete")

    def test_bad_budgets_mean_nothing_is_sent(self):
        for mb in (-5, "100", None, 1.5, True, [1], {}, float("inf")):
            with self.subTest(mb=mb):
                out, rep = self.fill(self.raw(self.good(max_bytes=mb)))
                self.assertEqual(self.sent(out), [])

    def test_want_shapes(self):
        for want in (None, 5, [], "books", {"types": "books"}):
            with self.subTest(want=want):
                out, rep = self.fill(self.raw(self.good(want=want)))      # tolerated; nothing crashes
                self.assertIsInstance(rep, dict)

    def test_have_as_non_list(self):
        out, rep = self.fill(self.raw(self.good(have="deadbeef")))
        self.assertEqual(rep[HIST]["status"], "complete")


if __name__ == "__main__":
    unittest.main()
