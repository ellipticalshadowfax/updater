"""Launcher self-update on the drive: ask first, stage, swap by renames, roll back. No network, throwaway keys,
a scratch folder standing in for the drive. A "kill" is a BaseException raised from the faults hook at one named step,
the way the commit tests simulate a power cut; the next call of start_step is "the next start"."""
import hashlib
import os
import re
import shutil
import unittest

from .support import H            # first: it makes `import libsync` work from a checkout
from libsync import faults
from libsync import launcher_release as LR
from fetch import launcher_update as LU
from launcher import selfupdate as SU

NOW = H.NOW
LATER = NOW + 86400

OLD = {"Launcher.exe": b"exe-1", "_internal/python.dll": b"py" * 400, "_internal/launcher_selfupdate.pyc": b"su-1",
       "_internal/code.pyc": b"code-1", "Tor/tor.exe": b"tor" * 3000}
NEW = dict(OLD, **{"Launcher.exe": b"exe-2", "_internal/launcher_selfupdate.pyc": b"su-2",
                   "_internal/code.pyc": b"code-2", "_internal/added.pyc": b"added"})
DRIVE = {"trust.json": b"{}", "online.json": b"{\"onion\": \"x\"}", "Library/book.txt": b"my book",
         "ClientAuth/k.auth_private": b"secret-line"}


class Kill(BaseException):
    """A power cut: not an Exception, so no `except Exception` in the code under test may swallow it."""


def sha(b):
    return hashlib.sha256(b).hexdigest()


def put(root, files):
    for rel, data in files.items():
        p = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)


def tree(root, skip=()):
    out = {}
    for dp, _d, fns in os.walk(root):
        for fn in fns:
            rel = os.path.relpath(os.path.join(dp, fn), root).replace(os.sep, "/")
            if rel.split("/")[0] in skip or rel.startswith("Restore-Launcher-"):
                continue
            with open(os.path.join(dp, fn), "rb") as f:
                out[rel] = f.read()
    return out


WORK = (SU.JOURNAL, SU.STAGED, SU.PREVIOUS)


class FakeFetcher(object):
    """Stands in for core fetch.Fetcher (download_one / store / _total); fetch_tests cover the real one."""

    def __init__(self, blobs, store, fail_at=None):
        self.blobs, self.store, self.fail_at, self.calls, self._total = blobs, store, fail_at, [], 0

    def download_one(self, h, size):
        if self.fail_at is not None and len(self.calls) >= self.fail_at:
            raise OSError("pulled stick")
        self.calls.append(h)
        os.makedirs(self.store, exist_ok=True)
        with open(os.path.join(self.store, h), "wb") as f:
            f.write(self.blobs[h])


class World(unittest.TestCase):
    """A drive (OLD program + DRIVE files), a signed release of NEW, and helpers."""

    def setUp(self):
        self.env = H.Env(self)
        self.app = self.env.path("drive")
        self.lib = self.env.lib()
        put(self.app, OLD)
        put(self.app, DRIVE)
        self.old_tree = tree(self.app)
        self.hook_labels = None
        self.addCleanup(faults.set_hook, None)
        self.addCleanup(setattr, SU, "_rename", os.rename)

    # -- the release --
    def release(self, files=NEW, serial=3, version="5.0", who="root", expires=LATER):
        src = self.env.uniq("rel-src")
        put(src, files)
        out = self.env.uniq("rel-out")
        os.makedirs(out)
        if who == "root":
            LR.issue_release(self.env.key["root"], src, version, serial, expires, out, self.env.anchors)
        else:                                               # a signature the clients must refuse
            data = LR.build_release(LR.scan_folder(src), version, serial, expires)
            from nacl.signing import SigningKey
            sig = SigningKey(H.read(self.env.key[who])).sign(data).signature
            H.write(os.path.join(out, "launcher-release.json"), data)
            H.write(os.path.join(out, "launcher-release.json.sig"), sig)
        data = H.read(os.path.join(out, "launcher-release.json"))
        sig = H.read(os.path.join(out, "launcher-release.json.sig"))
        self.blobs = dict((sha(b), b) for b in files.values())
        return data, sig

    def offer(self, files=NEW, **kw):
        data, sig = self.release(files, **kw)
        got = LU.find_offer(self.lib, self.env.anchors, self.app, now=NOW,
                            fetched={LR.RELEASE_PATH: data, LR.SIG_PATH: sig})
        self.assertIsNotNone(got)
        return got

    def fetcher(self, **kw):
        return FakeFetcher(self.blobs, self.env.path("fetch-store"), **kw)

    def stage(self, **kw):
        offer = self.offer(**kw)
        SU.stage_update(self.app, offer, self.fetcher(), True, free_bytes=10 ** 9)
        return offer

    def start(self, now=NOW):
        return SU.start_step(self.app, self.env.anchors, now=now)

    def drive_tree(self):
        return tree(self.app, skip=WORK)

    # -- the fault hook --
    def kill_at(self, label=None, nth=None):
        """Install a hook that raises Kill at the nth tick (counting all ticks), or record labels when nth is None."""
        seen = []
        self.hook_labels = seen

        def hook(lab):
            seen.append(lab)
            if nth is not None and len(seen) == nth + 1:
                raise Kill(lab)
        faults.set_hook(hook)
        return seen

    def no_hook(self):
        faults.set_hook(None)

    def assert_old(self, msg=None):
        self.assertEqual(self.drive_tree(), self.old_tree, msg)

    def assert_startable(self, msg=None):
        """Every listed file of exactly one version is in place (all old, or all new), the drive's own files intact,
        and no half-written file lingers."""
        t = self.drive_tree()
        for rel in DRIVE:
            self.assertEqual(t.get(rel), DRIVE[rel], "%s: drive file %s" % (msg, rel))
        prog = dict((k, v) for k, v in t.items() if k not in DRIVE)
        old = dict((k, v) for k, v in self.old_tree.items() if k not in DRIVE)
        new = dict(old)
        new.update(NEW)
        new.pop(LU.INSTALLED, None)
        rec = dict((k, v) for k, v in prog.items() if k in (LU.INSTALLED, LU.INSTALLED_SIG))
        body = dict((k, v) for k, v in prog.items() if k not in rec)
        self.assertIn(body, (old, new), "%s: the program files are a mix of versions" % msg)
        self.assertEqual(bool(rec), body == new, "%s: the release record goes with the new files only" % msg)
        self.assertFalse([k for k in t if k.endswith(".tmp")], msg)


class Asking(World):
    def test_staging_without_the_users_yes_is_refused_and_touches_nothing(self):
        offer = self.offer()
        for yes in (False, None, 1, "yes"):
            with self.assertRaises(SU.NotAsked):
                SU.stage_update(self.app, offer, self.fetcher(), yes)
        self.assertEqual(sorted(os.listdir(self.app)), sorted(set(p.split("/")[0] for p in self.old_tree)))

    def test_run_update_asks_first_and_a_no_changes_nothing(self):
        data, sig = self.release()
        asked = []
        got = SU.run_update(self.app, self.lib, self.env.anchors, None, lambda t, b: asked.append((t, b)) or False,
                            now=NOW, fetched={LR.RELEASE_PATH: data, LR.SIG_PATH: sig})
        self.assertIsNone(got)
        self.assertEqual(len(asked), 1)
        title, body = asked[0]
        self.assertIn("5.0", body)
        self.assertIn("Your files are not touched", body)
        self.assertEqual(self.drive_tree(), self.old_tree)
        self.assertFalse(os.path.exists(os.path.join(self.app, SU.STAGED)))
        self.assertFalse(SU.pending(self.app))

    def test_run_update_with_a_yes_stages_and_swaps_nothing_yet(self):
        data, sig = self.release()
        fetcher = self.fetcher()
        got = SU.run_update(self.app, self.lib, self.env.anchors, fetcher, lambda t, b: True, now=NOW,
                            fetched={LR.RELEASE_PATH: data, LR.SIG_PATH: sig}, free_bytes=10 ** 9)
        self.assertEqual(got.serial, 3)
        self.assertEqual(sorted(sha(NEW[p]) for p in ("Launcher.exe", "_internal/code.pyc", "_internal/launcher_selfupdate.pyc",
                                                      "_internal/added.pyc")), sorted(fetcher.calls))
        self.assertEqual(self.drive_tree(), self.old_tree)
        self.assertEqual(SU.read_journal(self.app)["phase"], "staged")

    def test_the_question_is_plain_in_both_languages_and_has_no_key(self):
        offer = self.offer()
        for lang in ("en", "es"):
            title, body = SU.offer_text(offer, lang)
            self.assertTrue(title and body)
            self.assertIn("5.0", body)
        for pub in self.env.pub.values():
            self.assertNotIn(pub, body)

    def test_a_second_update_is_refused_while_one_is_pending(self):
        self.stage()
        offer = self.offer(files=dict(NEW, **{"_internal/code.pyc": b"code-3"}), serial=4)
        with self.assertRaises(SU.UpdateBusy):
            SU.stage_update(self.app, offer, self.fetcher(), True)

    def test_a_failed_download_leaves_no_staging_and_no_journal(self):
        offer = self.offer()
        with self.assertRaises(OSError):
            SU.stage_update(self.app, offer, self.fetcher(fail_at=2), True, free_bytes=10 ** 9)
        self.assertFalse(os.path.exists(os.path.join(self.app, SU.STAGED)))
        self.assertFalse(SU.pending(self.app))
        self.assertEqual(self.drive_tree(), self.old_tree)

    def test_a_kill_after_the_files_arrive_but_before_the_journal_changes_nothing_live(self):
        offer = self.offer()
        self.kill_at(nth=0)
        with self.assertRaises(Kill):
            SU.stage_update(self.app, offer, self.fetcher(), True, free_bytes=10 ** 9)
        self.no_hook()
        self.assertEqual(self.start().kind, None)                # no journal: a normal start
        self.assertEqual(self.drive_tree(), self.old_tree)
        SU.stage_update(self.app, offer, self.fetcher(), True, free_bytes=10 ** 9)      # and a re-stage works
        self.assertEqual(SU.read_journal(self.app)["phase"], "staged")


class Swap(World):
    def test_the_swap_replaces_only_the_changed_files_and_keeps_the_old_ones(self):
        self.stage()
        out = self.start()
        self.assertEqual((out.kind, out.restart, out.version), ("applied", True, "5.0"))
        t = self.drive_tree()
        for p, data in NEW.items():
            self.assertEqual(t[p], data)
        for rel, data in DRIVE.items():
            self.assertEqual(t[rel], data)
        prev = tree(os.path.join(self.app, SU.PREVIOUS))
        self.assertEqual(prev, {"Launcher.exe": b"exe-1", "_internal/launcher_selfupdate.pyc": b"su-1",
                                "_internal/code.pyc": b"code-1"})
        self.assertEqual(SU.read_journal(self.app)["phase"], "trial")
        self.assertFalse(os.path.exists(os.path.join(self.app, SU.STAGED, "Launcher.exe")))

    def test_the_release_record_is_installed_and_names_the_new_version(self):
        self.stage()
        self.start()
        got = LU.installed_release(self.app, self.env.anchors)
        self.assertEqual((got.version, got.serial), ("5.0", 3))

    def test_a_restore_batch_file_named_for_the_old_version_is_written_before_the_swap(self):
        self.release()
        offer = self.offer()
        self.stage()
        self.start()
        bats = [n for n in os.listdir(self.app) if n.endswith(".bat")]
        self.assertEqual(bats, ["Restore-Launcher-previous.bat"])
        text = H.read(os.path.join(self.app, bats[0])).decode("utf-8")
        self.assertIn("\r\n", text)
        for p in ("Launcher.exe", "_internal\\code.pyc"):
            self.assertIn('"Launcher.previous\\%s"' % p, text)
        self.assertIn("added.pyc", text)
        self.assertNotIn("Library\\", text)

    def test_the_batch_file_carries_the_installed_version_after_a_second_update(self):
        self.stage()
        self.start()
        SU.confirm_start(self.app)                              # no booting flag yet: no-op
        self.start()
        SU.confirm_start(self.app)
        self.start()
        SU.confirm_start(self.app)
        self.assertFalse(SU.pending(self.app))
        self.release_files2 = dict(NEW, **{"_internal/code.pyc": b"code-3"})
        offer = self.offer(files=self.release_files2, serial=4, version="5.1")
        SU.stage_update(self.app, offer, self.fetcher(), True, free_bytes=10 ** 9)
        self.assertEqual(offer.current_version, "5.0")
        self.start()
        self.assertTrue(os.path.exists(os.path.join(self.app, "Restore-Launcher-5.0.bat")))

    def test_the_old_version_is_kept_until_two_clean_starts_have_confirmed(self):
        self.stage()
        self.start()                                            # swap; the new program starts: this is boot 1
        self.assertEqual(self.start().kind, None)               # boot 1 proper
        self.assertTrue(SU.confirm_start(self.app))             # first clean start: still on trial
        self.assertTrue(os.path.isdir(os.path.join(self.app, SU.PREVIOUS)))
        self.assertEqual(self.start().kind, None)               # boot 2
        self.assertFalse(SU.confirm_start(self.app))            # second clean start: the trial ends
        self.assertFalse(os.path.exists(os.path.join(self.app, SU.PREVIOUS)))
        self.assertFalse(os.path.exists(os.path.join(self.app, SU.JOURNAL)))
        self.assertEqual([n for n in os.listdir(self.app) if n.endswith(".bat")], [])
        self.assertEqual(self.drive_tree()["Launcher.exe"], b"exe-2")

    def test_a_release_that_crashes_on_start_is_rolled_back_automatically(self):
        self.stage()
        self.start()                                            # swapped
        self.assertEqual(self.start().kind, None)               # boot 1 begins ... and crashes: no confirm_start
        out = self.start()                                      # the next start finds the unconfirmed boot
        self.assertEqual((out.kind, out.restart), ("rolled_back", True))
        self.assert_old()
        self.assertEqual(SU.rolled_back_serial(self.app), 3)
        self.assertFalse(os.path.exists(os.path.join(self.app, SU.PREVIOUS)))
        self.assertEqual(self.start().kind, None)               # and the old program just starts

    def test_a_crash_on_the_second_start_rolls_back_too(self):
        self.stage()
        self.start()
        self.start()
        SU.confirm_start(self.app)
        self.start()                                            # boot 2 crashes before confirming
        out = self.start()
        self.assertEqual(out.kind, "rolled_back")
        self.assert_old()

    def test_a_rolled_back_release_is_not_offered_again_but_a_newer_one_is(self):
        self.stage()
        self.start()
        self.start()
        self.start()
        data, sig = self.release()
        fetched = {LR.RELEASE_PATH: data, LR.SIG_PATH: sig}
        self.assertIsNone(LU.find_offer(self.lib, self.env.anchors, self.app, now=NOW, fetched=fetched,
                                        skip_serial=SU.rolled_back_serial(self.app)))
        data4, sig4 = self.release(files=dict(NEW, **{"_internal/code.pyc": b"code-4"}), serial=4)
        self.assertIsNotNone(LU.find_offer(self.lib, self.env.anchors, self.app, now=NOW,
                                           fetched={LR.RELEASE_PATH: data4, LR.SIG_PATH: sig4},
                                           skip_serial=SU.rolled_back_serial(self.app)))

    def test_a_new_update_can_be_staged_after_a_rollback(self):
        self.stage()
        for _ in range(3):
            self.start()
        offer = self.offer(files=dict(NEW, **{"_internal/code.pyc": b"code-4"}), serial=4)
        SU.stage_update(self.app, offer, self.fetcher(), True, free_bytes=10 ** 9)
        self.assertEqual(SU.read_journal(self.app)["phase"], "staged")

    def test_the_program_files_come_last_so_no_double_click_finds_nothing(self):
        self.stage()
        ops = SU.read_journal(self.app)["ops"]
        self.assertEqual(ops[-3], "Launcher.exe")
        self.assertEqual(ops[-2:], [SU.RECORD, SU.RECORD_SIG])

    def test_the_exe_is_missing_at_exactly_one_step(self):
        self.stage()
        exe = os.path.join(self.app, "Launcher.exe")
        missing = []

        def hook(label):
            if not os.path.exists(exe):
                missing.append(label)
        faults.set_hook(hook)
        self.start()
        self.assertEqual(len(missing), 1, missing)
        self.assertTrue(missing[0].startswith("in-"))


class Refusals(World):
    """A signature or clock the launcher refuses at swap time: a plain reason and nothing changed."""

    def refused(self, out, *words):
        self.assertEqual((out.kind, out.restart), ("not_applied", False))
        for w in words + ("Nothing was changed",):
            self.assertIn(w, SU.outcome_text(out, "en"))
        self.assert_old()
        self.assertFalse(SU.pending(self.app))
        self.assertFalse(os.path.exists(os.path.join(self.app, SU.STAGED)))
        self.assertEqual([n for n in os.listdir(self.app) if n.endswith(".bat")], [])

    def test_the_wrong_pc_clock_refuses_an_expired_release_and_changes_nothing(self):
        self.stage()
        self.refused(self.start(now=LATER + 5), "expired", "date on this computer")

    def test_a_staged_release_that_is_not_root_signed_is_refused(self):
        self.stage()
        staged_sig = os.path.join(self.app, SU.STAGED, SU.RECORD_SIG)
        from nacl.signing import SigningKey
        H.write(staged_sig, SigningKey(H.read(self.env.key["signing"])).sign(
            H.read(os.path.join(self.app, SU.STAGED, SU.RECORD))).signature)
        self.refused(self.start(), "main key")

    def test_a_serial_not_above_the_installed_one_is_refused(self):
        self.stage()
        newer, newer_sig = self.release(serial=9)
        H.write(os.path.join(self.app, LU.INSTALLED), newer)
        H.write(os.path.join(self.app, LU.INSTALLED_SIG), newer_sig)
        before = self.drive_tree()
        out = self.start()
        self.assertEqual(out.kind, "not_applied")
        self.assertIn("older than", out.reason)
        self.assertEqual(self.drive_tree(), before)

    def test_a_staged_file_with_the_wrong_hash_is_refused(self):
        self.stage()
        H.tamper(os.path.join(self.app, SU.STAGED, "_internal", "code.pyc"))
        self.refused(self.start(), "damaged")

    def test_antivirus_removing_a_staged_file_before_the_swap_aborts_cleanly(self):
        self.stage()
        os.remove(os.path.join(self.app, SU.STAGED, "Launcher.exe"))
        self.refused(self.start(), "antivirus")

    def test_a_staged_file_that_is_not_in_the_signed_list_is_refused(self):
        self.stage()
        j = SU.read_journal(self.app)
        j["ops"] = ["evil.dll"] + j["ops"]
        SU.write_journal(self.app, j)
        H.write(os.path.join(self.app, SU.STAGED, "evil.dll"), b"x")
        self.refused(self.start())


class MidSwap(World):
    """Antivirus or a lock in the middle of the renames; every case ends on the old, complete version."""

    def test_antivirus_removing_a_staged_file_mid_swap_aborts_and_rolls_back(self):
        self.stage()
        real = os.rename
        calls = []

        def av_rename(src, dst):
            calls.append(src)
            if src.endswith(os.path.join(SU.STAGED, "_internal", "code.pyc")):
                os.remove(src)                                   # quarantined the instant before the move
            return real(src, dst)
        SU._rename = av_rename
        out = self.start()
        SU._rename = real
        self.assertEqual((out.kind, out.restart), ("not_applied", False))
        self.assertIn("could not be replaced", out.reason)
        self.assert_old()
        self.assertEqual(SU.read_journal(self.app)["phase"], "failed")
        self.assertFalse(os.path.exists(os.path.join(self.app, SU.PREVIOUS)))

    def test_a_locked_file_mid_swap_aborts_and_rolls_back(self):
        self.stage()
        real = os.rename

        def locked(src, dst):
            if src.endswith("python.dll") or src.endswith("launcher_selfupdate.pyc"):
                raise PermissionError("in use")
            return real(src, dst)
        SU._rename = locked
        out = self.start()
        SU._rename = real
        self.assertEqual(out.kind, "not_applied")
        self.assert_old()

    def test_a_rollback_that_fails_keeps_the_old_files_and_the_journal(self):
        self.stage()
        real = os.rename
        state = {"n": 0}

        def flaky(src, dst):
            state["n"] += 1
            if state["n"] == 4:                                   # one of the swap renames fails ...
                raise OSError("stick glitch")
            if state["n"] in (5, 6):                              # ... and so do the first renames of the undo
                raise OSError("stick glitch")
            return real(src, dst)
        SU._rename = flaky
        out = self.start()
        SU._rename = real
        self.assertEqual(out.kind, "not_applied")
        self.assertEqual(SU.read_journal(self.app)["phase"], "swapping")        # nothing was given up
        self.assertTrue(os.path.isdir(os.path.join(self.app, SU.PREVIOUS)))
        self.start()                                             # the next start finishes the undo (and retries once)
        self.assert_startable()


class Kills(World):
    """A kill injected at every step. After each, the next start must leave one complete version in place."""

    def settle(self, label):
        """Run starts until quiet, as the user would: each start that lands on a new program confirms twice."""
        for _ in range(8):
            out = self.start()
            if out.restart:
                continue
            if SU.read_journal(self.app) is not None and SU.read_journal(self.app)["phase"] == "trial":
                SU.confirm_start(self.app)
            else:
                break
        self.assert_startable(label)
        j = SU.read_journal(self.app)
        return j

    def labels_of_a_clean_run(self, prepare):
        prepare()
        seen = self.kill_at()
        self.start()
        self.no_hook()
        return list(seen)

    def fresh(self):
        World.setUp(self)

    def test_a_kill_at_every_step_of_the_swap_leaves_a_startable_folder(self):
        self.stage()
        labels = self.labels_of_a_clean_run(lambda: None)
        self.assertGreaterEqual(len(labels), 2 * len(SU.read_journal(self.app)["ops"]) + 3)
        self.assertIn("journal-swapping", labels)
        self.assertIn("journal-trial", labels)
        for n in range(len(labels)):
            with self.subTest(step=n, label=labels[n]):
                shutil.rmtree(self.app)
                shutil.rmtree(self.env.path("fetch-store"), ignore_errors=True)
                put(self.app, OLD)
                put(self.app, DRIVE)
                self.stage()
                self.kill_at(nth=n)
                try:
                    self.start()
                    self.fail("no kill at step %d" % n)
                except Kill:
                    pass
                self.no_hook()
                self.assertTrue(os.path.exists(os.path.join(self.app, "Launcher.exe")) or labels[n].startswith("in-"),
                                "the program is missing after a kill at %s" % labels[n])
                self.settle(labels[n])

    def test_a_kill_during_the_recovery_of_a_kill_leaves_a_startable_folder(self):
        self.stage()
        labels = self.labels_of_a_clean_run(lambda: None)
        mid = [i for i, lab in enumerate(labels) if lab.startswith("in-")][1]     # cut in the middle of the swap
        for m in range(0, 14):
            with self.subTest(second_kill=m):
                shutil.rmtree(self.app)
                shutil.rmtree(self.env.path("fetch-store"), ignore_errors=True)
                put(self.app, OLD)
                put(self.app, DRIVE)
                self.stage()
                self.kill_at(nth=mid)
                with self.assertRaises(Kill):
                    self.start()
                seen = self.kill_at(nth=m)                         # the next start is cut short as well
                try:
                    self.start()
                except Kill:
                    pass
                self.no_hook()
                self.settle("second kill at %d (%s)" % (m, seen[-1] if seen else None))

    def test_a_kill_at_every_step_of_a_rollback_after_a_bad_release_leaves_a_startable_folder(self):
        self.stage()
        self.start()
        self.start()                                              # trial, booting: the next start rolls back
        snap = self.env.clone(self.app)
        seen = self.kill_at()
        self.start()
        self.no_hook()
        labels = list(seen)
        self.assertTrue([lab for lab in labels if lab.startswith("rb-")])
        for n in range(len(labels)):
            with self.subTest(step=n, label=labels[n]):
                shutil.rmtree(self.app)
                shutil.copytree(snap, self.app)
                self.kill_at(nth=n)
                with self.assertRaises(Kill):
                    self.start()
                self.no_hook()
                self.settle(labels[n])
                self.assertEqual(self.drive_tree()["Launcher.exe"], b"exe-1")     # always back on the old version

    def test_a_kill_while_the_trial_ends_leaves_a_startable_folder_and_finishes_cleaning_up(self):
        self.stage()
        self.start()
        self.start()
        SU.confirm_start(self.app)
        self.start()
        self.kill_at(nth=0)
        with self.assertRaises(Kill):
            SU.confirm_start(self.app)
        self.no_hook()
        self.start()                                              # phase "done": clean up
        self.assertFalse(os.path.exists(os.path.join(self.app, SU.PREVIOUS)))
        self.assertFalse(SU.pending(self.app))
        self.assertEqual(self.drive_tree()["Launcher.exe"], b"exe-2")
        self.assert_startable()

    def test_a_combination_release_that_changes_the_updaters_own_files_survives_every_kill(self):
        """NEW replaces Launcher.exe and launcher_selfupdate.pyc (the updater itself) at once; covered by the sweep
        above, and here the swap, a bad start and the rollback are run through with the updater's own files new."""
        self.stage()
        self.start()
        t = self.drive_tree()
        self.assertEqual((t["Launcher.exe"], t["_internal/launcher_selfupdate.pyc"]), (b"exe-2", b"su-2"))
        self.start()
        self.assertEqual(self.start().kind, "rolled_back")
        t = self.drive_tree()
        self.assertEqual((t["Launcher.exe"], t["_internal/launcher_selfupdate.pyc"]), (b"exe-1", b"su-1"))
        self.assert_old()


class RestoreBatch(World):
    """The hand-run batch file, interpreted line by line (this machine cannot run cmd.exe)."""

    def run_bat(self):
        name = [n for n in os.listdir(self.app) if n.endswith(".bat")][0]
        text = H.read(os.path.join(self.app, name)).decode("utf-8")
        for line in text.split("\r\n"):
            m = re.match(r'if exist "([^"]+)" move /Y "([^"]+)" "([^"]+)" >nul$', line)
            if m:
                src = os.path.join(self.app, *m.group(1).split("\\"))
                dst = os.path.join(self.app, *m.group(3).split("\\"))
                self.assertEqual(m.group(1), m.group(2))
                if os.path.exists(src):
                    os.replace(src, dst)
                continue
            m = re.match(r'if exist "([^"]+)" del /F /Q "([^"]+)"$', line)
            if m:
                p = os.path.join(self.app, *m.group(1).split("\\"))
                if os.path.exists(p):
                    os.remove(p)
                continue
            m = re.match(r'del /F /Q "([^"]+)" >nul 2>nul$', line)
            if m:
                p = os.path.join(self.app, *m.group(1).split("\\"))
                if os.path.exists(p):
                    os.remove(p)

    def test_the_batch_file_restores_the_old_version_from_a_finished_swap(self):
        self.stage()
        self.start()
        self.run_bat()
        self.assert_old()

    def test_the_batch_file_restores_the_old_version_from_every_cut(self):
        self.stage()
        labels = []
        faults.set_hook(labels.append)
        self.start()
        faults.set_hook(None)
        for n in range(len(labels)):
            with self.subTest(step=n, label=labels[n]):
                shutil.rmtree(self.app)
                shutil.rmtree(self.env.path("fetch-store"), ignore_errors=True)
                put(self.app, OLD)
                put(self.app, DRIVE)
                self.stage()
                self.kill_at(nth=n)
                with self.assertRaises(Kill):
                    self.start()
                self.no_hook()
                if [x for x in os.listdir(self.app) if x.endswith(".bat")]:
                    self.run_bat()
                    self.assert_old(labels[n])

    def test_a_percent_sign_in_a_name_is_doubled(self):
        self.assertIn('"a%%b"', SU.restore_bat_text(["a%b"]))


class Misc(World):
    def test_outcome_text_is_plain_english_and_spanish_for_each_kind(self):
        for kind in ("applied", "rolled_back", "not_applied"):
            for lang in ("en", "es"):
                text = SU.outcome_text(SU.Outcome(kind, False, "5.0", "Because."), lang)
                self.assertTrue(text and "%(" not in text, (kind, lang))
        self.assertIsNone(SU.outcome_text(SU.Outcome(), "en"))
        self.assertIsNone(SU.outcome_text(None, "en"))

    def test_no_journal_means_a_normal_start_that_reads_nothing_else(self):
        self.assertEqual(self.start().kind, None)
        self.assertEqual(self.drive_tree(), self.old_tree)

    def test_a_damaged_journal_is_treated_as_nothing_pending(self):
        H.write(os.path.join(self.app, SU.JOURNAL), b"{not json")
        self.assertEqual(self.start().kind, None)
        self.assertFalse(SU.pending(self.app))

    def test_main_start_hook_never_stops_the_program_from_starting(self):
        from launcher import __main__ as M
        from launcher.config import Config
        cfg = Config(app_dir=self.app)
        self.assertEqual(M.self_update_start(cfg).kind, None)                    # nothing pending
        self.stage()
        os.remove(os.path.join(self.app, "trust.json"))                          # pending, but no trust file
        self.assertEqual(M.self_update_start(cfg).kind, None)
        self.assertEqual(self.drive_tree().get("Launcher.exe"), b"exe-1")

    def test_main_start_hook_applies_a_staged_update_and_asks_for_a_restart(self):
        from launcher import __main__ as M
        from launcher.config import Config
        self.stage(expires=4102444800)                           # year 2100: start_step reads the real clock here
        self.env.anchors.save(os.path.join(self.app, "trust.json"))
        self.old_tree["trust.json"] = H.read(os.path.join(self.app, "trust.json"))
        out = M.self_update_start(Config(app_dir=self.app))
        self.assertEqual((out.kind, out.restart), ("applied", True))


if __name__ == "__main__":
    unittest.main()
