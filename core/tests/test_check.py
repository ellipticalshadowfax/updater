"""'Check my drive': verify and repair."""
import os
import unittest

from tests.helpers import (Env, ROME, GREECE, ATLAS, ATLAS1, ATLAS2, LESSON, INTRO, ALL_PATHS, read, write,
                           snapshot, content_files, tamper, sha, BRIDGES_SIZE)
from libsync import check, faults, importer, library, request, state
from libsync.errors import BadSignature, LibsyncError


def p(lib, rel):
    return os.path.join(lib, *rel.split("/"))


class Stop(Exception):
    pass


class Verify(unittest.TestCase):
    def setUp(self):
        self.addCleanup(faults.set_hook, None)
        self.env = Env(self)
        self.lib, self.pack = self.env.installed()

    def check(self, **kw):
        return check.verify_library(self.lib, self.env.anchors, **kw)

    def test_clean_library(self):
        r = self.check()
        self.assertTrue(r.clean)
        self.assertEqual((r.ok, r.checked_files, r.damaged, r.missing, r.extra), (len(ALL_PATHS), len(ALL_PATHS), [], [], []))
        self.assertEqual(r.checked_bytes, 120 + 300 + 150 + 140 + 800 + 800 + 1500 + 2000 + 5000 + BRIDGES_SIZE)

    def test_verify_changes_nothing(self):
        tamper(p(self.lib, ROME))
        before = snapshot(self.lib)
        self.check()
        self.assertEqual(snapshot(self.lib), before)

    def test_flipped_byte(self):
        tamper(p(self.lib, ROME))
        r = self.check()
        self.assertFalse(r.clean)
        self.assertEqual([(d["path"], d["reason"]) for d in r.damaged], [(ROME, "changed")])
        self.assertEqual(r.ok, len(ALL_PATHS) - 1)

    def test_truncated_file(self):
        with open(p(self.lib, LESSON), "r+b") as f:
            f.truncate(100)
        r = self.check()
        self.assertEqual([(d["path"], d["reason"], d["found"], d["size"]) for d in r.damaged],
                         [(LESSON, "wrong_size", 100, 5000)])

    def test_missing_file(self):
        os.remove(p(self.lib, GREECE))
        r = self.check()
        self.assertEqual([m["path"] for m in r.missing], [GREECE])
        self.assertEqual(r.damaged, [])
        self.assertFalse(r.clean)

    def test_user_edited_file(self):
        write(p(self.lib, ROME), "x" * 120)             # same size, different content
        r = self.check()
        self.assertEqual([d["path"] for d in r.damaged], [ROME])

    def test_folder_or_link_where_a_file_belongs_is_damaged(self):
        os.remove(p(self.lib, ROME))
        os.makedirs(p(self.lib, ROME))
        self.assertEqual([d["reason"] for d in self.check().damaged], ["not_a_file"])

    def test_tombstoned_file_is_not_an_error(self):
        library.remove_files(self.lib, [LESSON])
        library.remove_collection(self.lib, ATLAS)
        r = self.check()
        self.assertTrue(r.clean)
        self.assertEqual(r.checked_files, len(ALL_PATHS) - 3)

    def test_unmanaged_files_are_reported_as_extra_and_yours_separately(self):
        write(p(self.lib, "Books/History/metadata.db"), "calibre")
        write(p(self.lib, "Notes.txt"), "mine")
        write(p(self.lib, ROME + ".yours"), "old edit")
        r = self.check()
        self.assertTrue(r.clean)
        self.assertEqual(r.extra, ["Books/History/metadata.db", "Notes.txt"])
        self.assertEqual(r.yours, [ROME + ".yours"])

    def test_progress_is_monotonic_and_ends_at_total(self):
        ev = []
        self.check(progress=lambda ph, d, t: ev.append((ph, d, t)))
        self.assertEqual(set(e[0] for e in ev), {"check"})
        self.assertEqual([e[1] for e in ev], sorted(e[1] for e in ev))
        self.assertEqual((ev[0][1], ev[-1][1], ev[-1][2]), (0, 10810 + BRIDGES_SIZE, 10810 + BRIDGES_SIZE))

    def test_cancel_leaves_everything_untouched(self):
        tamper(p(self.lib, ROME))
        before = snapshot(self.lib)

        def cb(ph, d, t):
            if d > 0:
                raise Stop()
        with self.assertRaises(Stop):
            self.check(progress=cb)
        self.assertEqual(snapshot(self.lib), before)

    def test_tampered_local_manifest_is_refused(self):
        tamper(p(self.lib, ".library/manifest.json"))
        with self.assertRaises(BadSignature):
            self.check()

    def test_empty_library(self):
        r = check.verify_library(self.env.lib(), self.env.anchors)
        self.assertEqual((r.clean, r.checked_files), (True, 0))

    def test_unfinished_import_is_finished_first(self):
        lib = self.env.clone(self.lib)
        write(p(lib, "x.txt"), "x")
        r = check.verify_library(lib, self.env.anchors)
        self.assertTrue(r.clean)


class Modes(unittest.TestCase):
    """quick (names and sizes), sample, full, resume."""

    def setUp(self):
        self.addCleanup(faults.set_hook, None)
        self.env = Env(self)
        self.lib, self.pack = self.env.installed()

    def check(self, **kw):
        return check.verify_library(self.lib, self.env.anchors, **kw)

    def reads(self, **kw):
        """Run a check and return the paths opened for reading by it."""
        import builtins
        opened = []
        real = builtins.open

        def spy(file, mode="r", *a, **k):
            if isinstance(file, str) and file.startswith(self.lib) and "w" not in mode and "a" not in mode \
                    and "/.library/" not in file.replace(os.sep, "/"):
                opened.append(file)
            return real(file, mode, *a, **k)
        builtins.open = spy
        try:
            r = self.check(**kw)
        finally:
            builtins.open = real
        return r, opened

    def test_default_is_full_and_reports_it(self):
        r = self.check()
        self.assertEqual((r.mode, r.hashed_files, r.skipped_verified), ("full", len(ALL_PATHS), 0))
        self.assertTrue(r.proven)

    def test_unknown_mode_refused(self):
        with self.assertRaises(LibsyncError):
            self.check(mode="fast")

    def test_quick_finds_missing_and_truncated_without_reading_content(self):
        os.remove(p(self.lib, GREECE))
        with open(p(self.lib, LESSON), "r+b") as f:
            f.truncate(100)
        r, opened = self.reads(mode="quick")
        self.assertEqual(opened, [])
        self.assertEqual([m["path"] for m in r.missing], [GREECE])
        self.assertEqual([(d["path"], d["reason"]) for d in r.damaged], [(LESSON, "wrong_size")])
        self.assertEqual((r.mode, r.hashed_files, r.hashed_bytes), ("quick", 0, 0))
        self.assertFalse(r.proven)

    def test_quick_does_not_see_a_flipped_byte(self):
        tamper(p(self.lib, ROME))
        r = self.check(mode="quick")
        self.assertTrue(r.clean)
        self.assertEqual(r.ok, len(ALL_PATHS))

    def test_quick_progress_ends_at_total(self):
        ev = []
        self.check(mode="quick", progress=lambda ph, d, t: ev.append((d, t)))
        self.assertEqual((ev[0][0], ev[-1][0], ev[-1][1]), (0, len(ALL_PATHS), len(ALL_PATHS)))

    def test_sample_hashes_only_the_chosen_files(self):
        import random
        r, opened = self.reads(mode="sample", sample=0.3, rng=random.Random(7))
        n = len(ALL_PATHS)
        self.assertEqual(len(r.hashed), int(-(-n * 3 // 10)))
        self.assertEqual(sorted(os.path.relpath(o, self.lib).replace(os.sep, "/") for o in opened), sorted(r.hashed))
        self.assertEqual((r.hashed_files, r.mode), (len(r.hashed), "sample"))
        self.assertFalse(r.proven)

    def test_sample_finds_flip_in_chosen_file_and_honestly_misses_one_outside(self):
        import random
        probe = self.check(mode="sample", sample=0.3, rng=random.Random(7))
        inside, outside = probe.hashed[0], [x for x in ALL_PATHS if x not in probe.hashed][0]
        tamper(p(self.lib, inside))
        tamper(p(self.lib, outside))
        r = self.check(mode="sample", sample=0.3, rng=random.Random(7))
        self.assertEqual([d["path"] for d in r.damaged], [inside])

    def test_sample_picks_at_least_one_file(self):
        r = self.check(mode="sample", sample=0.0001)
        self.assertEqual(r.hashed_files, 1)

    def test_sample_share_out_of_range(self):
        with self.assertRaises(LibsyncError):
            self.check(mode="sample", sample=2)

    def test_full_is_unchanged_and_writes_no_record(self):
        tamper(p(self.lib, ROME))
        before = snapshot(self.lib)
        r = self.check(mode="full")
        self.assertEqual([d["path"] for d in r.damaged], [ROME])
        self.assertEqual(snapshot(self.lib), before)

    def record(self):
        return check._load_record(self.lib)

    def test_resume_records_then_skips_verified_files(self):
        r1 = self.check(resume=True)
        self.assertEqual((r1.hashed_files, r1.skipped_verified), (len(ALL_PATHS), 0))
        self.assertEqual(sorted(self.record()), sorted(ALL_PATHS))
        r2, opened = self.reads(resume=True)
        self.assertEqual((r2.hashed_files, r2.skipped_verified, r2.ok, opened), (0, len(ALL_PATHS), len(ALL_PATHS), []))
        self.assertTrue(r2.clean)

    def test_resume_rechecks_a_file_whose_mtime_changed(self):
        self.check(resume=True)
        f = p(self.lib, ROME)
        s = os.stat(f)
        os.utime(f, ns=(s.st_atime_ns, s.st_mtime_ns + 5000000000))
        r = self.check(resume=True)
        self.assertEqual((r.hashed, r.skipped_verified), ([ROME], len(ALL_PATHS) - 1))

    def test_resume_never_trusts_a_changed_file(self):
        self.check(resume=True)
        f = p(self.lib, ROME)
        s = os.stat(f)
        tamper(f)
        os.utime(f, ns=(s.st_atime_ns, s.st_mtime_ns + 1))
        r = self.check(resume=True)
        self.assertEqual([d["path"] for d in r.damaged], [ROME])
        self.assertNotIn(ROME, self.record())
        self.assertEqual(len(self.record()), len(ALL_PATHS) - 1)

    def test_resume_drops_record_of_a_missing_file(self):
        self.check(resume=True)
        os.remove(p(self.lib, GREECE))
        r = self.check(resume=True)
        self.assertEqual([m["path"] for m in r.missing], [GREECE])
        self.assertNotIn(GREECE, self.record())

    def test_resume_ignores_a_record_for_other_expected_hash(self):
        self.check(resume=True)
        rec = self.record()
        rec[ROME][2] = "0" * 64
        check._save_record(self.lib, rec)
        r = self.check(resume=True)
        self.assertEqual(r.hashed, [ROME])

    def test_corrupt_record_is_ignored(self):
        write(os.path.join(self.lib, ".library", "check-state.json"), "{not json")
        r = self.check(resume=True)
        self.assertEqual((r.hashed_files, r.skipped_verified), (len(ALL_PATHS), 0))
        self.assertEqual(len(self.record()), len(ALL_PATHS))

    def test_cancelled_run_keeps_what_was_verified(self):
        seen = []

        def cb(ph, d, t):
            seen.append(d)
            if len(seen) > 4:
                raise Stop()
        with self.assertRaises(Stop):
            self.check(resume=True, progress=cb)
        kept = self.record()
        self.assertTrue(0 < len(kept) < len(ALL_PATHS))
        r = self.check(resume=True)
        self.assertEqual((r.skipped_verified, r.hashed_files), (len(kept), len(ALL_PATHS) - len(kept)))

    def power_cut_after(self, hashed, **patches):
        """Run a resumable full check that 'loses power' once `hashed` files were read: every record save after the
        last checkpoint is dropped (the finally block never ran), then the check is interrupted."""
        from unittest import mock
        real, saves, dead, reads = check._save_record, [], [False], [0]

        def save(lib, files):
            if not dead[0]:
                saves.append(len(files))
                real(lib, files)
        real_hash = check._hash_file

        def hashing(*a, **k):
            if reads[0] >= hashed:
                dead[0] = True
                raise Stop()
            reads[0] += 1
            return real_hash(*a, **k)
        with mock.patch.object(check, "_save_record", save), mock.patch.object(check, "_hash_file", hashing):
            with mock.patch.multiple(check, CHECKPOINT_FILES=patches.get("CHECKPOINT_FILES", check.CHECKPOINT_FILES)):
                with self.assertRaises(Stop):
                    self.check(resume=True)
        return saves

    def test_checkpoint_every_n_files_survives_a_power_cut(self):
        saves = self.power_cut_after(5, CHECKPOINT_FILES=2)
        self.assertEqual(saves, [2, 4])                         # two checkpoints, then the cut: the rest was lost
        self.assertEqual(len(self.record()), 4)
        r = self.check(resume=True)
        self.assertEqual((r.skipped_verified, r.hashed_files), (4, len(ALL_PATHS) - 4))
        self.assertTrue(r.clean)

    def test_checkpoint_by_time_with_a_fake_clock(self):
        from unittest import mock
        now = [1000.0]

        def clock():
            now[0] += 30.0                                      # 30 s pass at every look: a save every second file
            return now[0]
        with mock.patch.object(check, "_clock", clock):
            saves = self.power_cut_after(6)
        self.assertTrue(saves and saves[0] <= 3)
        self.assertEqual(len(self.record()), saves[-1])
        r = self.check(resume=True)
        self.assertEqual(r.skipped_verified, saves[-1])
        self.assertTrue(r.clean)

    def test_checkpoint_write_is_atomic_and_final_save_still_happens(self):
        from unittest import mock
        with mock.patch.object(check, "CHECKPOINT_FILES", 1):
            self.check(resume=True)
        self.assertEqual(len(self.record()), len(ALL_PATHS))
        self.assertFalse(os.path.exists(os.path.join(self.lib, ".library", "check-state.json.tmp")))

    def test_no_checkpoint_before_the_interval(self):
        saves = self.power_cut_after(5)                         # defaults: 60 s / 2000 files, a fast run
        self.assertEqual(saves, [])
        self.assertEqual(self.record(), {})

    def test_resume_without_progress_writes_nothing_else(self):
        before = snapshot(self.lib)
        self.check(resume=True)
        after = snapshot(self.lib)
        self.assertEqual([k for k in after if k not in before], [".library/check-state.json"])

    def test_quick_and_sample_never_write_a_record(self):
        self.check(mode="quick", resume=True)
        self.check(mode="sample", resume=True)
        self.assertFalse(os.path.exists(os.path.join(self.lib, ".library", "check-state.json")))


class Cli(unittest.TestCase):
    def test_flags_map_to_modes_and_help_states_the_limit(self):
        from libsync import cli
        ap = cli.build_parser()
        base = ["check", "--lib", "L", "--trust", "T"]
        for extra, want in (([], dict(mode="quick")), (["--quick"], dict(mode="quick")),
                            (["--sample"], dict(mode="sample", sample=0.05)),
                            (["--sample", "10"], dict(mode="sample", sample=0.1)),
                            (["--full"], dict(mode="full", resume=False)),
                            (["--resume"], dict(mode="full", resume=True))):
            self.assertEqual(cli._check_args(ap.parse_args(base + extra)), want)
        for cmd in ("check", "repair"):
            self.assertTrue(ap.parse_args([cmd, "--lib", "L", "--trust", "T", "--resume"]).resume)
        self.assertIn("do not prove the bytes", cli.CHECK_HELP)
        with self.assertRaises(LibsyncError):
            cli._check_args(ap.parse_args(base + ["--sample", "0"]))

    def test_print_check_states_mode_and_limit(self):
        import io
        import contextlib
        from libsync import cli
        env = Env(self)
        lib, _ = env.installed()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli._print_check(check.verify_library(lib, env.anchors, mode="quick"))
        self.assertIn("Check mode: quick.", buf.getvalue())
        self.assertIn("not proven", buf.getvalue())
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli._print_check(check.verify_library(lib, env.anchors, mode="full"))
        self.assertNotIn("not proven", buf.getvalue())


class Repair(unittest.TestCase):
    def setUp(self):
        self.addCleanup(faults.set_hook, None)
        self.env = Env(self)
        self.lib, self.pack = self.env.installed()
        self.note = os.path.join(self.lib, "Notes.txt")
        write(self.note, "mine")
        write(p(self.lib, "Books/History/metadata.db"), "calibre")
        tamper(p(self.lib, ROME))
        os.remove(p(self.lib, GREECE))
        with open(p(self.lib, LESSON), "r+b") as f:
            f.truncate(10)
        self.report = check.verify_library(self.lib, self.env.anchors)

    def test_repair_sets_damaged_aside_drops_records_and_keeps_user_content(self):
        bad = read(p(self.lib, ROME))
        res = check.repair_library(self.lib, self.report)
        self.assertEqual((res.set_aside, res.dropped, res.skipped), (2, 3, []))
        self.assertFalse(os.path.exists(p(self.lib, ROME)))
        self.assertEqual(read(p(self.lib, ROME + ".yours")), bad)           # kept, not deleted
        self.assertEqual(len(read(p(self.lib, LESSON + ".yours"))), 10)
        self.assertEqual(read(self.note), b"mine")
        self.assertEqual(read(p(self.lib, "Books/History/metadata.db")), b"calibre")
        have = state.load_state(self.lib)["have"]
        for rel in (ROME, GREECE, LESSON):
            self.assertNotIn(rel, have)
        self.assertEqual(len(have), len(ALL_PATHS) - 3)
        r = check.verify_library(self.lib, self.env.anchors)
        self.assertTrue(r.clean)
        self.assertEqual(sorted(r.yours), sorted([LESSON + ".yours", ROME + ".yours"]))

    def test_repaired_files_are_resupplied_by_the_next_import(self):
        check.repair_library(self.lib, self.report)
        res = self.env.do_import(self.lib, self.pack)
        self.assertEqual(res.added, 3)
        self.assertTrue(check.verify_library(self.lib, self.env.anchors).clean)
        self.assertEqual(sorted(state.load_state(self.lib)["have"]), sorted(ALL_PATHS))
        self.assertTrue(os.path.exists(p(self.lib, ROME + ".yours")))        # still the user's to delete

    def test_repaired_files_are_no_longer_offered_or_claimed(self):
        check.repair_library(self.lib, self.report)
        req = request.make_request(self.lib, max_bytes=1)
        self.assertEqual(len(req["have"]), len(ALL_PATHS) - 3)

    def test_repair_never_touches_tombstones(self):
        lib, _ = self.env.installed()
        library.remove_files(lib, [INTRO])
        tamper(p(lib, ROME))
        rep = check.verify_library(lib, self.env.anchors)
        check.repair_library(lib, rep)
        self.assertEqual(len(state.load_state(lib)["removed"]), 1)

    def test_clean_report_changes_nothing(self):
        lib, _ = self.env.installed()
        rep = check.verify_library(lib, self.env.anchors)
        before = snapshot(lib)
        res = check.repair_library(lib, rep)
        self.assertEqual((res.set_aside, res.dropped), (0, 0))
        self.assertEqual(snapshot(lib), before)

    def test_file_changed_again_since_the_check_is_skipped(self):
        write(p(self.lib, ROME), "edited again after the check, longer")
        res = check.repair_library(self.lib, self.report)
        self.assertEqual(res.skipped, [ROME])
        self.assertEqual(read(p(self.lib, ROME)), b"edited again after the check, longer")
        self.assertIn(ROME, state.load_state(self.lib)["have"])

    def test_second_yours_gets_a_new_name(self):
        write(p(self.lib, ROME + ".yours"), "older")
        check.repair_library(self.lib, self.report)
        self.assertEqual(read(p(self.lib, ROME + ".yours")), b"older")
        self.assertTrue(os.path.exists(p(self.lib, ROME + ".yours2")))

    def test_atomic_collection_damage_is_repaired_too_and_comes_back_whole(self):
        lib, pack = self.env.installed()
        tamper(p(lib, ATLAS1))
        rep = check.verify_library(lib, self.env.anchors)
        check.repair_library(lib, rep)
        self.env.do_import(lib, pack)
        self.assertTrue(check.verify_library(lib, self.env.anchors).clean)

    def test_interruption_at_every_step(self):
        labels = []
        ref = self.env.clone(self.lib)
        faults.set_hook(lambda label: labels.append(label))
        check.repair_library(ref, self.report)
        faults.set_hook(None)
        after = snapshot(ref)
        before = snapshot(self.lib)
        jw = labels.index("journal-written")
        self.assertGreater(len(labels), 5)
        for k in range(len(labels)):
            with self.subTest(step=k, label=labels[k]):
                lib = self.env.clone(self.lib)
                n = [0]

                def hook(label):
                    if n[0] == k:
                        n[0] += 1
                        raise Stop(label)
                    n[0] += 1
                faults.set_hook(hook)
                try:
                    with self.assertRaises(Stop):
                        check.repair_library(lib, self.report)
                finally:
                    faults.set_hook(None)
                importer.recover(lib)
                self.assertEqual(snapshot(lib), before if k < jw else after)
                if k < jw:                       # not yet committed: simply run it again
                    check.repair_library(lib, self.report)
                    self.assertEqual(snapshot(lib), after)

    def test_never_deletes_anything(self):
        before = content_files(self.lib)
        check.repair_library(self.lib, self.report)
        after = content_files(self.lib)
        gone = [k for k in before if k not in after and before[k] is not None]
        self.assertEqual(sorted(gone), sorted([ROME, LESSON]))
        for k in gone:                                      # each reappears under .yours with the same bytes
            self.assertEqual(after[k + ".yours"], before[k])


if __name__ == "__main__":
    unittest.main()
