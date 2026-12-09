"""Staging: one os.sync() instead of a fsync per file, hash-while-copy, the early size-only space check, and the
crash points around the journal (a crash gives the old or the fully new library, never a truncated file)."""
import hashlib
import os
import unittest
from unittest import mock

from tests.helpers import Env, HIST, ALL_PATHS, sha, read, write, snapshot, content_files, tamper
from libsync import commit, faults, importer, state, util
from libsync.errors import InsufficientSpace, InvalidPack


class Boom(Exception):
    pass


def live(snap):
    return {k: v for k, v in snap.items() if not k.startswith(".library")}


def p(lib, rel):
    return os.path.join(lib, *rel.split("/"))


class Fixture(unittest.TestCase):
    def setUp(self):
        self.addCleanup(faults.set_hook, None)
        self.env = Env(self)
        self.src = self.env.source()
        self.pack = self.env.build(source=self.src)

    def crash_at(self, label, fn, nth=0):
        seen = [0]

        def hook(lab):
            if lab == label:
                if seen[0] == nth:
                    seen[0] += 1
                    raise Boom(lab)
                seen[0] += 1
        faults.set_hook(hook)
        try:
            with self.assertRaises(Boom):
                fn()
        finally:
            faults.set_hook(None)


@unittest.skipUnless(hasattr(os, "sync"), "POSIX only")
class OneSyncForTheBatch(Fixture):
    def test_staged_files_are_not_fsynced_individually_and_sync_comes_before_the_journal(self):
        lib = self.env.lib()
        events = []
        real_sync, real_fsync = os.sync, os.fsync
        staged_sync = []

        def fake_sync():
            events.append(("sync", os.path.exists(os.path.join(lib, ".library", "journal.json"))))
            real_sync()
        orig_copy = util.copy_file

        def spy_copy(src, dst, atomic=False, sync=True, **kw):
            staged_sync.append(sync)
            return orig_copy(src, dst, atomic=atomic, sync=sync, **kw)
        with mock.patch.object(os, "sync", fake_sync), mock.patch.object(commit, "copy_file", spy_copy):
            self.env.do_import(lib, self.pack)
        self.assertEqual(events, [("sync", False)])                 # once, and the journal did not exist yet
        self.assertEqual(len(staged_sync), len(ALL_PATHS))
        self.assertFalse(any(staged_sync))                          # no per-file fsync for staged files
        self.assertEqual(sorted(state.load_state(lib)["have"]), sorted(ALL_PATHS))

    def test_label_order_is_stage_then_synced_then_journal(self):
        labels = []
        faults.set_hook(labels.append)
        self.env.do_import(self.env.lib(), self.pack)
        faults.set_hook(None)
        last_stage = max(i for i, l in enumerate(labels) if l == "stage")
        self.assertLess(last_stage, labels.index("synced"))
        self.assertLess(labels.index("synced"), labels.index("journal-tmp"))
        self.assertLess(labels.index("journal-tmp"), labels.index("journal-written"))
        self.assertLess(labels.index("journal-written"), labels.index("op"))


class NoOsSyncFallback(Fixture):
    def test_without_os_sync_every_staged_file_is_fsynced_as_before(self):
        lib = self.env.lib()
        flags = []
        orig_copy = util.copy_file

        def spy_copy(src, dst, atomic=False, sync=True, **kw):
            flags.append(sync)
            return orig_copy(src, dst, atomic=atomic, sync=sync, **kw)
        with mock.patch.object(commit, "_BATCH_SYNC", False), mock.patch.object(commit, "copy_file", spy_copy):
            self.env.do_import(lib, self.pack)
        self.assertTrue(flags and all(flags))
        self.assertEqual(sorted(state.load_state(lib)["have"]), sorted(ALL_PATHS))


class CrashPoints(Fixture):
    def setUp(self):
        Fixture.setUp(self)
        self.old_lib = self.env.lib()
        self.ref = self.env.lib()
        self.env.do_import(self.ref, self.pack)
        self.new = live(snapshot(self.ref))
        self.old = live(snapshot(self.old_lib))
        self.allowed = set(os.listdir(os.path.join(self.pack, "store"))) | {sha(b"")}

    def check_no_truncated(self, lib):
        for rel, hh in content_files(lib).items():
            if hh is not None and not rel.startswith(".library"):
                self.assertIn(hh, self.allowed, "truncated or foreign content at " + rel)

    def crash_and_recover(self, label, nth=0):
        lib = self.env.clone(self.old_lib)
        self.crash_at(label, lambda: self.env.do_import(lib, self.pack), nth)
        self.check_no_truncated(lib)
        importer.recover(lib)
        self.check_no_truncated(lib)
        return live(snapshot(lib))

    def test_mid_copy_recovers_to_the_old_library(self):
        for nth in (0, 3, len(ALL_PATHS) - 1):
            with self.subTest(nth=nth):
                self.assertEqual(self.crash_and_recover("stage", nth), self.old)

    def test_after_sync_before_journal_recovers_to_the_old_library(self):
        self.assertEqual(self.crash_and_recover("synced"), self.old)

    def test_journal_tmp_recovers_to_the_old_library(self):
        self.assertEqual(self.crash_and_recover("journal-tmp"), self.old)

    def test_journal_written_rolls_forward_to_the_new_library(self):
        self.assertEqual(self.crash_and_recover("journal-written"), self.new)

    def test_mid_replay_rolls_forward_to_the_new_library(self):
        for nth in (1, 5, len(ALL_PATHS)):
            with self.subTest(nth=nth):
                self.assertEqual(self.crash_and_recover("op", nth), self.new)

    def test_a_crash_before_the_journal_leaves_no_partial_live_file(self):
        lib = self.env.clone(self.old_lib)
        self.crash_at("synced", lambda: self.env.do_import(lib, self.pack))
        live = {k: v for k, v in content_files(lib).items() if not k.startswith(".library")}
        self.assertEqual(live, {k: v for k, v in content_files(self.old_lib).items() if not k.startswith(".library")})


class HashWhileCopy(Fixture):
    def test_a_mismatch_deletes_the_staged_copy_and_raises_before_any_journal(self):
        lib = self.env.lib()
        _st, _v, _a, plan, store = importer._prepare(lib, self.pack, self.env.anchors, 1700000000, verify=False)
        victim = plan.stage[2]
        tamper(victim[1])                                            # same size, different bytes
        with self.assertRaises(commit.BadStagedFile) as cm:
            commit.execute(lib, plan, [("state.json", b"{}")])
        self.assertIsInstance(cm.exception, InvalidPack)
        self.assertEqual((cm.exception.rel, cm.exception.from_pack), (victim[0], True))
        self.assertFalse(os.path.exists(os.path.join(lib, ".library", "staging", "2")))
        self.assertFalse(os.path.exists(os.path.join(lib, ".library", "journal.json")))
        self.assertEqual([k for k in snapshot(lib) if not k.startswith(".library")], [])
        importer.recover(lib)
        self.assertEqual(live(snapshot(lib)), {})

    def test_a_linked_file_is_verified_too(self):
        lib = self.env.lib()
        _st, _v, _a, plan, _store = importer._prepare(lib, self.pack, self.env.anchors, 1700000000, verify=False)
        tamper(plan.stage[0][1])
        with self.assertRaises(commit.BadStagedFile):
            commit.execute(lib, plan, [("state.json", b"{}")], link=True)
        self.assertEqual([k for k in snapshot(lib) if not k.startswith(".library")], [])

    def test_import_still_skips_a_damaged_pack_file_and_installs_the_rest(self):
        lib = self.env.lib()
        e = self.env.entry(self.pack, ALL_PATHS[1])
        tamper(os.path.join(self.pack, "store", e["h"]))
        res = self.env.do_import(lib, self.pack)
        self.assertEqual((res.damaged, res.missing), ([e["h"][:8]], [e["path"]]))
        self.assertEqual(sorted(state.load_state(lib)["have"]), sorted(set(ALL_PATHS) - {e["path"]}))

    def test_import_with_consume_skips_a_damaged_pack_file_too(self):
        lib = self.env.lib()
        e = self.env.entry(self.pack, ALL_PATHS[1])
        tamper(os.path.join(self.pack, "store", e["h"]))
        res = self.env.do_import(lib, self.pack, consume=True)
        self.assertEqual(res.missing, [e["path"]])
        self.assertNotIn(e["path"], state.load_state(lib)["have"])

    def test_each_pack_file_is_read_once_when_copied(self):
        lib = self.env.lib()
        calls = []
        real = hashlib.sha256

        def spy(*a, **k):
            calls.append(1)
            return real(*a, **k)
        with mock.patch.object(util.hashlib, "sha256", spy), mock.patch.object(commit.hashlib, "sha256", spy):
            self.env.do_import(lib, self.pack)
        self.assertEqual(len(calls), len(ALL_PATHS))                # one digest per file, no separate verify pass

    def test_progress_is_throttled_but_first_and_last_calls_arrive(self):
        lib = self.env.lib()
        ev = []
        clock = [0.0]
        with mock.patch.object(commit, "_clock", lambda: clock[0]):
            self.env.do_import(lib, self.pack, progress=lambda *a: ev.append(a))
        stage = [e for e in ev if e[0] == "stage"]
        self.assertEqual(stage[-1][1], stage[-1][2])
        self.assertLessEqual(len(stage), 2)                          # a frozen clock: only the first and the last

    def test_per_chunk_progress_inside_a_big_file(self):
        big = os.path.join(self.src, HIST, "big.bin")
        with open(big, "wb") as f:
            f.write(os.urandom(3 << 20))
        pack = self.env.build(source=self.src)
        ev, t = [], [0.0]

        def clk():
            t[0] += 1.0                                              # every look at the clock is a second later
            return t[0]
        with mock.patch.object(commit, "_clock", clk):
            self.env.do_import(self.env.lib(), pack, progress=lambda *a: ev.append(a))
        dones = [e[1] for e in ev if e[0] == "stage"]
        self.assertEqual(dones, sorted(dones))
        self.assertGreaterEqual(len([d for d in dones if 0 < d]), 4)  # chunk reports, not just one per file


class EarlySpaceCheck(Fixture):
    def test_a_pack_that_cannot_fit_fails_before_any_file_is_read(self):
        lib = self.env.lib()
        calls = []
        real = hashlib.sha256

        def spy(*a, **k):
            calls.append(1)
            return real(*a, **k)
        with mock.patch.object(util.hashlib, "sha256", spy), mock.patch.object(commit.hashlib, "sha256", spy):
            with self.assertRaises(InsufficientSpace):
                self.env.do_import(lib, self.pack, free_bytes=10, reserve=0)
        self.assertEqual(calls, [])
        self.assertEqual([k for k in snapshot(lib) if not k.startswith(".library")], [])

    def test_the_estimate_counts_sizes_only_so_a_damaged_file_still_counts(self):
        lib = self.env.lib()
        e = self.env.entry(self.pack, ALL_PATHS[1])
        tamper(os.path.join(self.pack, "store", e["h"]))
        total = sum(x["size"] for x in self.env.manifest(self.pack)["files"])
        with self.assertRaises(InsufficientSpace):                   # conservative: the damaged file is not known yet
            self.env.do_import(lib, self.pack, free_bytes=total - 1, reserve=0)
        res = self.env.do_import(lib, self.pack, free_bytes=total, reserve=0)
        self.assertEqual(res.missing, [e["path"]])


if __name__ == "__main__":
    unittest.main()
