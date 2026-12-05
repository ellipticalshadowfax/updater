"""Mid-import interruption: the library must end up wholly old or wholly new, never in between."""
import os
import shutil
import unittest

from tests.helpers import (Env, HIST, ATLAS, ROME, GREECE, WW2, ATLAS1, sha, read, write, snapshot,
                           content_files)
from libsync import faults, importer, state
from libsync.errors import LibsyncError

DELETE = {GREECE}   # a server-removed file is kept unless the user ticks it for deletion; the scenario ticks it


class Boom(Exception):
    pass


def p(lib, rel):
    return os.path.join(lib, *rel.split("/"))


class Interrupted(unittest.TestCase):
    def setUp(self):
        self.addCleanup(faults.set_hook, None)
        self.env = Env(self)
        self.src = self.env.source()
        self.lib1, v1 = self.env.installed(source=self.src)
        hist = os.path.join(self.src, HIST)
        os.remove(os.path.join(hist, "ancient", "greece.txt"))                       # retire
        write(os.path.join(hist, "modern", "ww2.txt"), "second edition")             # replace
        write(os.path.join(hist, "modern", "coldwar.txt"), "cold war")               # add
        os.makedirs(os.path.join(hist, "rome"))
        os.rename(os.path.join(hist, "ancient", "rome.txt"), os.path.join(hist, "rome", "rome.txt"))  # move
        write(os.path.join(hist, "modern", "ww2-again.txt"), "second edition")       # local duplicate
        write(os.path.join(self.src, ATLAS, "atlas-part1.bin"), "atlas one v2")      # atomic update
        write(os.path.join(self.src, ATLAS, "atlas-part2.bin"), "atlas two v2")
        self.v2 = self.env.build(source=self.src, version=2)
        write(p(self.lib1, "Books/History/modern/coldwar.txt"), "my notes")           # forces a .yours
        self.allowed = set()
        for pack in (v1, self.v2):
            for name in os.listdir(os.path.join(pack, "store")):
                self.allowed.add(name)
        self.allowed.add(sha(b"my notes"))
        self.before = snapshot(self.lib1)
        ref = self.env.clone(self.lib1)
        self.labels = []
        faults.set_hook(lambda label: self.labels.append(label))
        self.env.do_import(ref, self.v2, delete_removed=DELETE)
        faults.set_hook(None)
        self.reference = snapshot(ref)
        self.journal_at = self.labels.index("journal-written")

    def crash_at(self, lib, k, fn):
        n = [0]

        def hook(label):
            if n[0] == k:
                n[0] += 1
                raise Boom(label)
            n[0] += 1
        faults.set_hook(hook)
        try:
            with self.assertRaises(Boom):
                fn()
        finally:
            faults.set_hook(None)

    def assertNoPartialFiles(self, lib):
        for rel, h in content_files(lib).items():
            if h is not None:
                self.assertIn(h, self.allowed | {sha(b"")}, "partial or foreign content at " + rel)

    def test_scenario_exercises_every_operation(self):
        self.assertNotEqual(self.reference, self.before)
        self.assertTrue(any(k.endswith(".yours") for k in self.reference))
        self.assertTrue(any(k.startswith("_Removed/") for k in self.reference))
        self.assertGreater(len(self.labels), 15)

    def test_crash_at_every_step_then_recover(self):
        for k in range(len(self.labels)):
            with self.subTest(step=k, label=self.labels[k]):
                lib = self.env.clone(self.lib1)
                self.crash_at(lib, k, lambda: self.env.do_import(lib, self.v2, delete_removed=DELETE))
                self.assertNoPartialFiles(lib)
                importer.recover(lib)
                expect = self.before if k < self.journal_at else self.reference
                self.assertEqual(snapshot(lib), expect)

    def test_crash_at_every_step_then_simply_import_again(self):
        for k in range(len(self.labels)):
            with self.subTest(step=k, label=self.labels[k]):
                lib = self.env.clone(self.lib1)
                self.crash_at(lib, k, lambda: self.env.do_import(lib, self.v2, delete_removed=DELETE))
                self.env.do_import(lib, self.v2, delete_removed=DELETE)
                self.assertEqual(snapshot(lib), self.reference)

    def test_crash_at_every_step_then_other_operations_recover_first(self):
        from libsync import request
        for k in range(self.journal_at, len(self.labels), 3):
            with self.subTest(step=k):
                lib = self.env.clone(self.lib1)
                self.crash_at(lib, k, lambda: self.env.do_import(lib, self.v2, delete_removed=DELETE))
                r = request.make_request(lib, max_bytes=1)
                self.assertEqual(r["manifest_version"], 2)
                self.assertEqual(snapshot(lib), self.reference)

    def test_crash_during_recovery_is_recoverable_too(self):
        lib0 = self.env.clone(self.lib1)
        self.crash_at(lib0, self.journal_at, lambda: self.env.do_import(lib0, self.v2, delete_removed=DELETE))
        counted = []
        scratch = self.env.clone(lib0)
        faults.set_hook(lambda label: counted.append(label))
        importer.recover(scratch)
        faults.set_hook(None)
        self.assertGreater(len(counted), 5)
        for j in range(len(counted)):
            with self.subTest(recovery_step=j):
                lib = self.env.clone(lib0)
                self.crash_at(lib, j, lambda: importer.recover(lib))
                self.assertNoPartialFiles(lib)
                importer.recover(lib)
                self.assertEqual(snapshot(lib), self.reference)

    def test_no_partial_state_visible_before_the_journal_exists(self):
        for k in range(self.journal_at):
            with self.subTest(step=k):
                lib = self.env.clone(self.lib1)
                self.crash_at(lib, k, lambda: self.env.do_import(lib, self.v2, delete_removed=DELETE))
                self.assertEqual({a: b for a, b in content_files(lib).items() if not a.startswith(".library")},
                                 {a: b for a, b in content_files(self.lib1).items() if not a.startswith(".library")})
                self.assertEqual(state.load_state(lib)["version"], 1)

    def test_stale_staging_leftovers_are_ignored_and_cleaned(self):
        lib = self.env.clone(self.lib1)
        write(os.path.join(lib, ".library", "staging", "0"), "stale junk from an old attempt")
        write(os.path.join(lib, ".library", "journal.json.tmp"), "{half written")
        self.env.do_import(lib, self.v2, delete_removed=DELETE)
        self.assertEqual(snapshot(lib), self.reference)

    def test_corrupt_journal_is_reported_not_ignored(self):
        lib = self.env.clone(self.lib1)
        write(os.path.join(lib, ".library", "journal.json"), "{not json")
        with self.assertRaises(LibsyncError):
            self.env.do_import(lib, self.v2, delete_removed=DELETE)
        self.assertEqual(read(os.path.join(lib, ".library", "journal.json")), b"{not json")

    def test_recover_on_a_clean_library_is_a_no_op(self):
        before = snapshot(self.lib1)
        self.assertFalse(importer.recover(self.lib1))
        self.assertEqual(snapshot(self.lib1), before)

    def test_fresh_install_interrupted_everywhere(self):
        pack = self.env.build()
        ref = self.env.lib()
        labels = []
        faults.set_hook(lambda label: labels.append(label))
        self.env.do_import(ref, pack)
        faults.set_hook(None)
        want = snapshot(ref)
        j = labels.index("journal-written")
        for k in range(len(labels)):
            with self.subTest(step=k):
                lib = self.env.lib()
                self.crash_at(lib, k, lambda: self.env.do_import(lib, pack))
                importer.recover(lib)
                if k < j:
                    self.assertEqual([x for x in snapshot(lib) if not x.startswith(".library")], [])
                    self.assertFalse(os.path.exists(os.path.join(lib, ".library", "state.json")))
                else:
                    self.assertEqual(snapshot(lib), want)


if __name__ == "__main__":
    unittest.main()
