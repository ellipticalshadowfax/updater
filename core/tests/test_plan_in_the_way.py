"""plan.make_plan: which unlisted files are 'in the way' of a new file or folder (kept otherwise), and the speed of it."""
import hashlib
import os
import shutil
import tempfile
import time
import unittest

from libsync import plan as planmod


def h(s):
    return hashlib.sha256(s.encode()).hexdigest()


class InTheWay(unittest.TestCase):
    def setUp(self):
        self.lib = tempfile.mkdtemp(prefix="libsync-")
        self.addCleanup(shutil.rmtree, self.lib, True)

    def run_plan(self, live, targets, atomic=False):
        """live: paths on the drive, unlisted by the manifest; targets: new files the pack supplies."""
        have = {}
        for p in live:
            full = os.path.join(self.lib, *p.split("/"))
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as f:
                f.write(b"old")
            have[p] = [h("old " + p), 3, "c"]
        man = {"files": [{"path": t, "h": h(t), "size": 5, "col": "c", "prio": 0} for t in targets],
               "collections": {"c": {"type": "books", "atomic": atomic}}}
        st = {"have": have, "removed": []}
        return planmod.make_plan(self.lib, man, st, lambda hh, size: "/pack/" + hh, set())

    def outcome(self, live, targets, **kw):
        pl = self.run_plan(live, targets, **kw)
        return sorted(r for r, _ in pl.retire), sorted(k for k, _ in pl.kept)

    def test_unrelated_files_are_kept(self):
        self.assertEqual(self.outcome(["Books/other.txt", "Misc/x.txt"], ["Books/new.txt"]),
                         ([], ["Books/other.txt", "Misc/x.txt"]))

    def test_a_file_where_a_folder_must_go_is_retired(self):
        self.assertEqual(self.outcome(["Books/y"], ["Books/y/z.txt"]), (["Books/y"], []))

    def test_a_file_where_a_deep_folder_must_go_is_retired(self):
        self.assertEqual(self.outcome(["Books/y/z"], ["Books/y/z/a/b.txt"]), (["Books/y/z"], []))

    def test_a_file_under_a_new_file_is_retired(self):
        self.assertEqual(self.outcome(["Books/n.txt/inner.txt"], ["Books/n.txt"]), (["Books/n.txt/inner.txt"], []))

    def test_a_deeper_file_under_a_new_file_is_retired(self):
        self.assertEqual(self.outcome(["Books/n.txt/a/b.txt"], ["Books/n.txt"]), (["Books/n.txt/a/b.txt"], []))

    def test_same_path_in_another_case_is_retired(self):
        self.assertEqual(self.outcome(["Books/NEW.TXT"], ["Books/new.txt"]), (["Books/NEW.TXT"], []))

    def test_folder_names_compare_without_case(self):
        self.assertEqual(self.outcome(["BOOKS/Y"], ["books/y/z.txt"]), (["BOOKS/Y"], []))

    def test_a_name_that_merely_starts_the_same_is_kept(self):
        self.assertEqual(self.outcome(["Books/ne", "Books/new.txt2", "Books/y2"], ["Books/new.txt", "Books/y/z.txt"]),
                         ([], ["Books/ne", "Books/new.txt2", "Books/y2"]))

    def test_a_sibling_in_the_same_folder_is_kept(self):
        self.assertEqual(self.outcome(["Books/y/other.txt"], ["Books/y/z.txt"]), ([], ["Books/y/other.txt"]))

    def test_moves_count_as_touched_targets_too(self):
        # the same bytes already on the drive at another path move to the new path; a file in that path's way retires
        have_path = "Old/moved.txt"
        full = os.path.join(self.lib, "Old", "moved.txt")
        os.makedirs(os.path.dirname(full))
        with open(full, "wb") as f:
            f.write(b"12345")
        blocker = os.path.join(self.lib, "Books", "n")
        os.makedirs(os.path.dirname(blocker))
        with open(blocker, "wb") as f:
            f.write(b"old")
        man = {"files": [{"path": "Books/n/moved.txt", "h": h("m"), "size": 5, "col": "c", "prio": 0}],
               "collections": {"c": {"type": "books", "atomic": False}}}
        st = {"have": {have_path: [h("m"), 5, "c"], "Books/n": [h("o"), 3, "c"]}, "removed": []}
        pl = planmod.make_plan(self.lib, man, st, lambda hh, size: None, set())
        self.assertEqual(pl.moves, [(have_path, "Books/n/moved.txt", None)])
        self.assertEqual([r for r, _ in pl.retire], ["Books/n"])

    def test_atomic_collections_defer_whole_when_one_file_is_missing(self):
        man = {"files": [{"path": "A/%d" % i, "h": h(str(i)), "size": 1, "col": "c", "prio": 0} for i in range(3)]
               + [{"path": "B/x", "h": h("bx"), "size": 1, "col": "d", "prio": 0}],
               "collections": {"c": {"type": "data", "atomic": True}, "d": {"type": "books", "atomic": False}}}
        have_hashes = set(h(str(i)) for i in (0, 1)) | {h("bx")}
        pl = planmod.make_plan(self.lib, man, {"have": {}, "removed": []},
                               lambda hh, size: "/p/" + hh if hh in have_hashes else None, set())
        self.assertEqual(pl.deferred, ["c"])
        self.assertEqual([s[0] for s in pl.stage], ["B/x"])
        self.assertEqual([e["path"] for e in pl.fetch], ["A/2"])

    def test_5000_by_5000_is_fast(self):
        live = ["Keep/d%d/f%d.txt" % (i % 50, i) for i in range(5000)]
        targets = ["New/d%d/g%d.txt" % (i % 50, i) for i in range(5000)]
        t = time.time()
        pl = self.run_plan(live, targets)
        self.assertEqual((len(pl.kept), len(pl.retire), len(pl.stage)), (5000, 0, 5000))
        self.assertLess(time.time() - t, 8.0)


if __name__ == "__main__":
    unittest.main()
