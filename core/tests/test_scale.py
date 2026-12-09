"""Scalability changes on the publisher side: every optimised function is compared with the old implementation, kept
here as the oracle, on randomised input (results must be identical, not merely close)."""
import difflib
import hashlib
import os
import random
import unittest
from unittest import mock

from tests.helpers import Env, NOW, sha, read, write, snapshot
from libsync import blocks, build, fill, manifest, pairs, request, selection
from libsync.selection import Selection

# ---------------------------------------------------------------- oracles (the code as it was before)


def old_best_name_match(old, candidates, prev, nxt, stems, used, *_a, **_kw):
    best = None
    for new in candidates:
        if new in used or not pairs._size_ok(pairs._size(prev[old]), pairs._size(nxt[new])):
            continue
        ratio = difflib.SequenceMatcher(None, stems[old], stems[new]).ratio()
        if ratio >= pairs.MIN_SIMILARITY and (best is None or ratio > best[0]):
            best = (ratio, new)
    return best


def old_link_sidecars(entries, exts, rules):
    by_dir, sidecars = {}, []
    for e in entries:
        d, stem, ext = build._split_name(e["path"])
        if ext in exts:
            sidecars.append((e, d, stem))
        else:
            by_dir.setdefault(d, []).append((e["path"], stem))
    for lst in by_dir.values():
        lst.sort()
    has_opf = set(d for e, d, _stem in sidecars if e["path"].rpartition("/")[2].lower() == "metadata.opf")
    linked = 0
    for e, d, stem in sidecars:
        target = None
        for rule in rules:
            mains = by_dir.get(d, [])
            if rule == "calibre-folder" and d in has_opf and mains:
                target = mains[0][0]
            elif rule == "same-stem":
                same = [p for p, s in mains if s == stem]
                target = same[0] if same else None
            if target:
                break
        if target:
            e["with"] = target
            linked += 1
    return linked, len(sidecars) - linked


def old_wanted_files(man, sel):
    files = man["files"]
    if sel is None:
        return set(e["path"] for e in files)
    ids, folders, exact = selection._matcher(sel)
    out = set(e["path"] for e in files if selection._direct(sel, e, ids, folders, exact))
    for side, main in manifest.valid_links(files).items():
        if main in out:
            out.add(side)
    for cid, c in man["collections"].items():
        if c["atomic"]:
            mine = [e["path"] for e in files if e["col"] == cid]
            if any(p in out for p in mine):
                out.update(mine)
    return out


# ---------------------------------------------------------------- pairs


WORDS = ["history", "rome", "atlas", "garden", "river", "stone", "night", "ancient", "modern", "guide", "volume",
         "letters", "poems", "science", "ocean", "winter", "bridge", "orchard", "empire", "notes"]


def _title(rng):
    return " ".join(rng.choice(WORDS) for _ in range(rng.randint(1, 4)))


def _mutate(rng, s):
    s = list(s)
    for _ in range(rng.choice([0, 0, 1, 1, 2, 4])):
        op = rng.choice("sid")
        i = rng.randrange(len(s) + 1)
        if op == "s" and s:
            s[min(i, len(s) - 1)] = rng.choice("abcdefghij ")
        elif op == "i":
            s.insert(i, rng.choice("abcdefghij"))
        elif s:
            del s[min(i, len(s) - 1)]
    return "".join(s)


def _manifests(rng, n, long_names=False):
    prev, nxt = [], []
    for i in range(n):
        base = _title(rng)
        if long_names:
            base = " ".join(_title(rng) for _ in range(12))
        size = rng.choice([0, 100, 150, 1000, 1900, 5000])
        h = "%064x" % rng.getrandbits(256)
        prev.append({"path": "Old/%s %d.txt" % (base, rng.randint(0, 3)), "h": h, "size": size})
        if rng.random() < 0.8:
            nh = h if rng.random() < 0.1 else "%064x" % rng.getrandbits(256)
            nsize = size if rng.random() < 0.7 else rng.choice([0, 100, 400, 3000])
            nxt.append({"path": "New/%s.txt" % _mutate(rng, base.replace(" ", rng.choice([" ", " ", "-"]))),
                        "h": nh, "size": nsize})
        if rng.random() < 0.2:                         # same bytes under another name
            prev.append({"path": "Old/%s dup.txt" % base, "h": h, "size": size})
    return {"files": prev}, {"files": nxt}


class PairsEquivalence(unittest.TestCase):
    def check(self, prev, nxt, moves=None):
        with mock.patch.object(pairs, "_best_name_match", old_best_name_match):
            want = pairs.suggest(prev, nxt, moves)
        got = pairs.suggest(prev, nxt, moves)
        self.assertEqual(got, want)
        return got

    def test_random_manifests_give_identical_rows_and_order(self):
        rows = 0
        for seed in range(25):
            rng = random.Random(seed)
            prev, nxt = _manifests(rng, rng.randint(5, 60))
            rows += len(self.check(prev, nxt)[0])
        self.assertGreater(rows, 100)                 # the data really produces pairs

    def test_long_names_over_the_autojunk_limit(self):
        for seed in range(3):
            rng = random.Random(100 + seed)
            prev, nxt = _manifests(rng, 12, long_names=True)
            self.check(prev, nxt)

    def test_moves_file_rows_win_and_still_equal(self):
        rng = random.Random(7)
        prev, nxt = _manifests(rng, 30)
        gone = sorted(e["path"] for e in prev["files"])
        fresh = sorted(e["path"] for e in nxt["files"])
        self.check(prev, nxt, [(gone[0], fresh[0]), (gone[1], fresh[1])])

    def test_ties_keep_the_first_candidate(self):
        prev = {"files": [{"path": "a/Rome.txt", "h": "1" * 64, "size": 10}]}
        nxt = {"files": [{"path": "b/rome.txt", "h": "2" * 64, "size": 10},
                         {"path": "c/ROME.txt", "h": "3" * 64, "size": 10}]}
        rows = self.check(prev, nxt)[0]
        self.assertEqual(rows[0]["new"], "b/rome.txt")

    def test_empty_stems_and_empty_sides(self):
        prev = {"files": [{"path": "a/---.txt", "h": "1" * 64, "size": 10}, {"path": "a/x.txt", "h": "5" * 64}]}
        nxt = {"files": [{"path": "b/___.txt", "h": "2" * 64, "size": 10}]}
        self.check(prev, nxt)
        self.check({"files": []}, nxt)
        self.check(prev, {"files": []})

    def test_800_by_800_is_fast(self):
        import time
        rng = random.Random(1)
        prev = {"files": [{"path": "Old/%s %d.txt" % (_title(rng), i), "h": "%064x" % rng.getrandbits(256), "size": 100}
                          for i in range(800)]}
        nxt = {"files": [{"path": "New/%s %d.txt" % (_title(rng), i), "h": "%064x" % rng.getrandbits(256), "size": 100}
                         for i in range(800)]}
        t = time.time()
        pairs.suggest(prev, nxt)
        self.assertLess(time.time() - t, 5.0)


# ---------------------------------------------------------------- sidecars


class SidecarEquivalence(unittest.TestCase):
    def test_random_folders_link_identically(self):
        rng = random.Random(3)
        exts = frozenset([".jpg", ".opf", ".xmp"])
        for rules in (["calibre-folder", "same-stem"], ["same-stem"], ["calibre-folder"]):
            for _round in range(20):
                entries = []
                for _ in range(rng.randint(0, 50)):
                    d = rng.choice(["", "A", "A/B", "C"])
                    stem = rng.choice(["x", "y", "z", "x.y", "metadata", "cover"])
                    ext = rng.choice([".pdf", ".epub", ".jpg", ".opf", ".xmp", ""])
                    p = (d + "/" if d else "") + stem + ext
                    entries.append({"path": p})
                entries = [e for i, e in enumerate(entries) if e["path"] not in [x["path"] for x in entries[:i]]]
                rng.shuffle(entries)
                a = [dict(e) for e in entries]
                b = [dict(e) for e in entries]
                self.assertEqual(build.link_sidecars(a, exts, rules), old_link_sidecars(b, exts, rules))
                self.assertEqual(a, b)

    def test_ten_thousand_pairs_in_one_folder_is_fast(self):
        import time
        entries = [{"path": "Dir/b%05d.pdf" % i} for i in range(10000)]
        entries += [{"path": "Dir/b%05d.jpg" % i} for i in range(10000)]
        t = time.time()
        self.assertEqual(build.link_sidecars(entries, frozenset([".jpg"]), ["same-stem"]), (10000, 0))
        self.assertLess(time.time() - t, 1.0)
        self.assertEqual(entries[-1]["with"], "Dir/b09999.pdf")


# ---------------------------------------------------------------- selection


class SelectionEquivalence(unittest.TestCase):
    def test_random_manifests_and_selections(self):
        rng = random.Random(5)
        for _round in range(60):
            cols = dict(("c%d" % i, {"atomic": rng.random() < 0.5}) for i in range(rng.randint(1, 5)))
            files = []
            for i in range(rng.randint(0, 40)):
                cid = rng.choice(sorted(cols))
                e = {"path": "%s/f%d.txt" % (rng.choice(["P", "Q"]), i), "col": cid}
                if rng.random() < 0.2 and files:
                    e["with"] = rng.choice(files)["path"]
                files.append(e)
            man = {"collections": cols, "files": files}
            wanted = [rng.choice(sorted(cols)) + rng.choice(["", ""]) for _ in range(rng.randint(0, 2))]
            wanted += [rng.choice(["P/", "Q/"])] * rng.randint(0, 1)
            wanted += [rng.choice(files)["path"]] * rng.randint(0, 2) if files else []
            for sel in (None, Selection(wanted, sorted(cols))):
                self.assertEqual(selection.wanted_files(man, sel), old_wanted_files(man, sel))


# ---------------------------------------------------------------- build: one read, same bytes


SPEC = {"version": 1, "collections": {"books": {"title": {"en": "Books"}, "type": "books", "lang": "en",
                                                "dest": "Books"}}}


def make_tree(root, n_small=40, big=True):
    rng = random.Random(11)
    for i in range(n_small):
        write(os.path.join(root, "books", "d%d" % (i % 5), "f%d.txt" % i), bytes(rng.getrandbits(8) for _ in range(rng.randint(0, 300))))
    write(os.path.join(root, "books", "same-a.bin"), b"dup")
    write(os.path.join(root, "books", "same-b.bin"), b"dup")
    if big:
        write(os.path.join(root, "books", "big.bin"), bytes(rng.getrandbits(8) for _ in range(5000)) * 7)
        write(os.path.join(root, "books", "big2.bin"), b"\0" * 7000)


def old_build_store(spec, src, out):
    """The old second pass: every source file read again and copied by hash."""
    from libsync.util import copy_file, sha256_file
    for dp, _dns, fns in os.walk(src):
        for fn in fns:
            full = os.path.join(dp, fn)
            if fn == "_priority.json":
                continue
            h = sha256_file(full)
            dst = os.path.join(out, "store", h)
            if not os.path.exists(dst):
                copy_file(full, dst, atomic=True)


class BuildEquivalence(unittest.TestCase):
    def build(self, env, src, out, **kw):
        return build.build_pack(SPEC, src, env.key["signing"], env.deleg, out, **kw)

    def test_store_manifest_and_blocks_match_the_old_two_pass_build(self):
        for kw in ({}, {"workers": 3}, {"block_size": 1000}, {"block_size": None}):
            env = Env(self)
            src = env.uniq("tree")
            make_tree(src)
            new = env.uniq("new")
            self.build(env, src, new, **kw)
            old = env.uniq("old")
            self.build(env, src, old, store=False, **kw)             # manifest, signature, block lists
            old_build_store(SPEC, src, old)                          # store the old way
            self.assertEqual(snapshot(new), snapshot(old))
            self.assertEqual(read(os.path.join(new, "manifest.json")), read(os.path.join(old, "manifest.json")))
            self.assertEqual(sorted(os.listdir(os.path.join(new, "store"))),
                             sorted(set(e["h"] for e in env.manifest(new)["files"])))
            self.assertFalse([n for n in os.listdir(os.path.join(new, "store")) if n.endswith(".tmp") or "." in n])

    def test_known_hashes_still_store_under_the_given_hash(self):
        env = Env(self)
        src = env.uniq("tree")
        make_tree(src, 3, big=False)
        rel = "Books/same-a.bin"
        out = env.uniq("out")
        self.build(env, src, out, known_hashes={rel: sha(b"dup")})
        self.assertEqual(read(os.path.join(out, "store", sha(b"dup"))), b"dup")

    def test_a_rebuild_into_the_same_folder_is_unchanged(self):
        env = Env(self)
        src = env.uniq("tree")
        make_tree(src)
        out = env.uniq("out")
        self.build(env, src, out)
        first = snapshot(out)
        self.build(env, src, out)
        self.assertEqual(snapshot(out), first)

    def test_a_refused_build_leaves_no_temp_files_in_store(self):
        env = Env(self)
        src = env.uniq("tree")
        make_tree(src, 3, big=False)
        out = env.uniq("out")
        with self.assertRaises(Exception):
            self.build(env, src, out, supersedes=[("a", "b")])      # needs prev_pack
        store = os.path.join(out, "store")
        self.assertEqual([n for n in os.listdir(store) if "." in n] if os.path.isdir(store) else [], [])

    def test_small_files_are_not_fsynced_one_by_one_when_os_sync_exists(self):
        if not hasattr(os, "sync"):
            self.skipTest("no os.sync")
        env = Env(self)
        src = env.uniq("tree")
        make_tree(src, 60, big=False)
        out = env.uniq("out")
        with mock.patch("os.fsync", wraps=os.fsync) as fs, mock.patch("os.sync", wraps=os.sync) as sy:
            self.build(env, src, out)
        self.assertGreaterEqual(sy.call_count, 1)
        self.assertLess(fs.call_count, 30)             # manifest, blocks and the like only, not 60+ stored files

    def test_without_os_sync_every_file_is_fsynced(self):
        env = Env(self)
        src = env.uniq("tree")
        make_tree(src, 20, big=False)
        out = env.uniq("out")
        with mock.patch.object(build, "_HAS_SYNC", False, create=True), \
                mock.patch("os.fsync", wraps=os.fsync) as fs:
            self.build(env, src, out)
        self.assertGreaterEqual(fs.call_count, 20)

    def test_large_files_are_fsynced_individually(self):
        env = Env(self)
        src = env.uniq("tree")
        write(os.path.join(src, "books", "huge.bin"), b"x" * ((1 << 20) + 5))
        out = env.uniq("out")
        with mock.patch("os.fsync", wraps=os.fsync) as fs:
            self.build(env, src, out)
        self.assertGreaterEqual(fs.call_count, 5)      # the big file, delegation x2, manifest x2, plus the lists


class HashAndTags(unittest.TestCase):
    def test_sink_receives_the_exact_bytes_and_results_are_unchanged(self):
        env = Env(self)
        data = bytes(random.Random(2).getrandbits(8) for _ in range(5000))
        p = env.path("f.bin")
        write(p, data)
        want = (hashlib.sha256(data).hexdigest(), b"".join(blocks.tag(data[i:i + 1000]) for i in range(0, 5000, 1000)))
        got = []

        class Sink(object):
            def write(self, b):
                got.append(bytes(b))
        self.assertEqual(blocks.hash_and_tags(p, 1000), want)
        self.assertEqual(blocks.hash_and_tags(p, 1000, sink=Sink()), want)
        self.assertEqual(b"".join(got), data)


# ---------------------------------------------------------------- fill


class FillScale(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.donor, self.pack = self.env.installed()

    def req(self):
        out = self.env.path("req.json")
        request.write_request(self.env.lib(), out, max_bytes=10 ** 9, types=["books", "data", "audio", "video"])
        return out

    def test_fill_output_is_the_donors_bytes_by_hash(self):
        out = self.env.uniq("fill")
        report = fill.fill_pack(self.donor, self.req(), out, self.env.anchors, now=NOW)
        man = self.env.manifest(self.pack)
        for e in man["files"]:
            self.assertEqual(read(os.path.join(out, "store", e["h"])), read(os.path.join(self.donor, *e["path"].split("/"))))
        self.assertEqual(sorted(os.listdir(os.path.join(out, "store"))), sorted(set(e["h"] for e in man["files"])))
        self.assertEqual(read(os.path.join(out, "manifest.json")), read(os.path.join(self.pack, "manifest.json")))
        self.assertTrue(all(r["status"] == "complete" for r in report.values()))

    def test_each_file_is_stat_ed_once_per_call(self):
        calls = []
        real = os.path.getsize
        with mock.patch("os.path.getsize", side_effect=lambda p: calls.append(p) or real(p)):
            fill.fill_pack(self.donor, self.req(), self.env.uniq("fill"), self.env.anchors, now=NOW)
        lib_calls = [c for c in calls if c.startswith(self.donor)]
        self.assertEqual(len(lib_calls), len(set(lib_calls)))

    def test_small_files_use_one_sync(self):
        if not hasattr(os, "sync"):
            self.skipTest("no os.sync")
        with mock.patch("os.fsync", wraps=os.fsync) as fs, mock.patch("os.sync", wraps=os.sync) as sy:
            fill.fill_pack(self.donor, self.req(), self.env.uniq("fill"), self.env.anchors, now=NOW)
        self.assertEqual(sy.call_count, 1)
        self.assertLessEqual(fs.call_count, 12)        # the five metadata files and their folders, nothing per stored file


if __name__ == "__main__":
    unittest.main()
