"""Progress callbacks for import and fill, and the fill size preview."""
import os
import unittest

from tests.helpers import Env, NOW, ROME, ALL_PATHS, BRIDGES_SIZE, snapshot, write
from tests.test_request_fill import Fixture
from libsync import faults, fill, importer, state
from libsync.errors import InsufficientSpace

TOTAL = 120 + 300 + 150 + 140 + 800 + 800 + 1500 + 2000 + 5000 + BRIDGES_SIZE
KW = dict(now=NOW, reserve=0)


class Stop(Exception):
    pass


class ImportProgress(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.pack = self.env.build()
        self.events = []

    def cb(self, phase, done, total):
        self.events.append((phase, done, total))

    def test_phases_and_monotonic_bytes(self):
        lib = self.env.lib()
        importer.import_pack(lib, self.pack, self.env.anchors, progress=self.cb, **KW)
        phases = [e[0] for e in self.events]
        # a copied pack is read once: it is verified while it is staged, so there is no separate "verify" phase
        self.assertEqual(sorted(set(phases), key=phases.index), ["stage", "apply"])
        ev = [e for e in self.events if e[0] == "stage"]
        self.assertEqual([e[1] for e in ev], sorted(e[1] for e in ev))
        self.assertEqual((ev[-1][1], ev[-1][2]), (TOTAL, TOTAL))
        ap = [e for e in self.events if e[0] == "apply"]
        self.assertEqual(ap[-1][1], ap[-1][2])

    def test_consume_still_reports_staging(self):
        importer.import_pack(self.env.lib(), self.pack, self.env.anchors, progress=self.cb, consume=True, **KW)
        self.assertEqual([e for e in self.events if e[0] == "stage"][-1][1:], (TOTAL, TOTAL))

    def test_consume_reports_verify_for_the_linked_files(self):
        importer.import_pack(self.env.lib(), self.pack, self.env.anchors, progress=self.cb, consume=True, **KW)
        phases = [e[0] for e in self.events]
        self.assertEqual(sorted(set(phases), key=phases.index), ["verify", "stage", "apply"])
        self.assertEqual([e for e in self.events if e[0] == "verify"][-1][1:], (TOTAL, TOTAL))

    def test_nothing_to_do_reports_nothing_alarming(self):
        lib, pack = self.env.installed()
        importer.import_pack(lib, pack, self.env.anchors, progress=self.cb, **KW)
        self.assertTrue(all(e[1] <= (e[2] or e[1]) for e in self.events))

    def test_cancelling_while_staging_leaves_the_library_untouched(self):
        lib = self.env.lib()

        def cb(phase, done, total):
            if phase == "stage" and done > 0:
                raise Stop()
        with self.assertRaises(Stop):
            importer.import_pack(lib, self.pack, self.env.anchors, progress=cb, **KW)
        importer.recover(lib)
        self.assertEqual([x for x in snapshot(lib) if not x.startswith(".library")], [])
        importer.import_pack(lib, self.pack, self.env.anchors, **KW)
        self.assertEqual(sorted(state.load_state(lib)["have"]), sorted(ALL_PATHS))

    def test_cancelling_while_applying_is_finished_by_recover(self):
        lib = self.env.lib()
        ref = self.env.lib()
        importer.import_pack(ref, self.pack, self.env.anchors, **KW)

        def cb(phase, done, total):
            if phase == "apply" and done >= 2:
                raise Stop()
        with self.assertRaises(Stop):
            importer.import_pack(lib, self.pack, self.env.anchors, progress=cb, **KW)
        importer.recover(lib)
        self.assertEqual(snapshot(lib), snapshot(ref))

    def test_preview_does_not_call_back(self):
        importer.preview_pack(self.env.lib(), self.pack, self.env.anchors, free_bytes=10 ** 9, **KW)
        self.assertEqual(self.events, [])


class FillPreviewAndProgress(Fixture):
    def test_preview_matches_what_fill_writes(self):
        req = self.req(max_bytes=self.books + 10)
        pv = fill.preview_fill(self.donor, req, self.env.anchors, now=NOW, free_bytes=10 ** 9, reserve=0)
        out, report = self.fill(req)
        written = sum(os.path.getsize(os.path.join(out, "store", n)) for n in self.sent(out))
        self.assertEqual(pv.send_bytes, written)
        self.assertEqual(pv.files, len(self.sent(out)))
        self.assertEqual(pv.report, report)
        self.assertTrue(pv.fits)

    def test_preview_writes_nothing_and_leaves_donor_alone(self):
        before = snapshot(self.donor)
        fill.preview_fill(self.donor, self.req(), self.env.anchors, now=NOW, free_bytes=10 ** 9)
        self.assertEqual(snapshot(self.donor), before)

    def test_not_enough_room_for_the_pack_is_reported(self):
        req = self.req()
        pv = fill.preview_fill(self.donor, req, self.env.anchors, now=NOW, free_bytes=TOTAL - 1, reserve=0)
        self.assertFalse(pv.fits)
        self.assertEqual(pv.shortfall, 1)

    def test_fill_refuses_before_writing_when_the_destination_is_too_small(self):
        out = self.env.uniq("fillpack")
        with self.assertRaises(InsufficientSpace) as cm:
            fill.fill_pack(self.donor, self.req(), out, self.env.anchors, now=NOW, free_bytes=TOTAL - 1, reserve=0)
        self.assertEqual(cm.exception.shortfall, 1)
        self.assertFalse(os.path.exists(out))

    def test_exact_fit_is_allowed(self):
        out = self.env.uniq("fillpack")
        fill.fill_pack(self.donor, self.req(), out, self.env.anchors, now=NOW, free_bytes=TOTAL, reserve=0)
        self.assertEqual(len(self.sent(out)), len(ALL_PATHS))

    def test_fill_progress_counts_bytes(self):
        events = []
        out = self.env.uniq("fillpack")
        fill.fill_pack(self.donor, self.req(), out, self.env.anchors, now=NOW,
                       progress=lambda p, d, t: events.append((p, d, t)))
        self.assertEqual({e[0] for e in events}, {"copy"})
        self.assertEqual([e[1] for e in events], sorted(e[1] for e in events))
        self.assertEqual(events[-1][1:], (TOTAL, TOTAL))

    def test_cancelling_a_fill_leaves_no_half_files(self):
        out = self.env.uniq("fillpack")

        def cb(p, d, t):
            if d > 0:
                raise Stop()
        with self.assertRaises(Stop):
            fill.fill_pack(self.donor, self.req(), out, self.env.anchors, now=NOW, progress=cb)
        self.assertFalse(any(n.endswith(".tmp") for n in os.listdir(os.path.join(out, "store"))))
        self.assertFalse(os.path.exists(os.path.join(out, "manifest.json")))   # an incomplete pack has no manifest


if __name__ == "__main__":
    unittest.main()
