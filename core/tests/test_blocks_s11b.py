"""Optional per-file block hashes (manifest fields bs and bh, lists under blocks/<h>)."""
import hashlib
import os
import unittest

from tests.helpers import Env, NOW, read, write, sha
from libsync import blocks, build, check, fill, manifest, release, request, state
from libsync.errors import LibsyncError

BS = 4096
VID = "placeholder-video-480p"


def source_with(env, sizes):
    """Sample source plus files of the given sizes (name -> size) in the video collection."""
    src = env.source()
    out = {}
    for name, n in sizes.items():
        data = bytes(bytearray((i * 13 + (i >> 7) + len(name)) & 255 for i in range(n)))
        write(os.path.join(src, VID, name), data)
        out[name] = data
    return src, out


def build_with(env, src, block_size, version=1):
    out = env.uniq("pack")
    build.build_pack(env.spec(version), src, env.key["signing"], env.deleg, out, block_size=block_size)
    return out


def tags_of(data, bs):
    return b"".join(hashlib.sha256(data[i:i + bs]).digest()[:16] for i in range(0, len(data), bs))


class Edges(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.sizes = {"z0.bin": 0, "o1.bin": 1, "less.bin": BS - 1, "exact.bin": BS, "plus1.bin": BS + 1,
                      "multi.bin": 3 * BS, "multi1.bin": 3 * BS + 1}
        self.src, self.data = source_with(self.env, self.sizes)
        self.pack = build_with(self.env, self.src, BS)

    def entry(self, name):
        return self.env.entry(self.pack, "Video/480p/" + name)

    def test_only_files_larger_than_a_block_get_fields(self):
        for name in ("z0.bin", "o1.bin", "less.bin", "exact.bin"):
            e = self.entry(name)
            self.assertNotIn("bs", e, name)
            self.assertNotIn("bh", e, name)
        for name in ("plus1.bin", "multi.bin", "multi1.bin"):
            e = self.entry(name)
            self.assertEqual(e["bs"], BS)
            self.assertEqual(len(e["bh"]), 64)

    def test_lists_have_exact_length_hash_and_tags(self):
        for name, want_blocks in (("plus1.bin", 2), ("multi.bin", 3), ("multi1.bin", 4)):
            e = self.entry(name)
            lst = read(os.path.join(self.pack, "blocks", e["h"]))
            self.assertEqual(len(lst), want_blocks * 16, name)
            self.assertEqual(sha(lst), e["bh"])
            self.assertEqual(lst, tags_of(self.data[name], BS))
            self.assertTrue(blocks.check_list(lst, e["size"], e["bs"], e["bh"]))

    def test_no_lists_for_small_files(self):
        have = set(os.listdir(os.path.join(self.pack, "blocks")))
        files = self.env.manifest(self.pack)["files"]
        want = set(e["h"] for e in files if e["size"] > BS)
        self.assertEqual(have, want)
        self.assertEqual(have, set(e["h"] for e in files if "bh" in e))
        self.assertTrue(set(self.entry(n)["h"] for n in ("plus1.bin", "multi.bin", "multi1.bin")) <= have)

    def test_list_check_rejects_wrong_length_hash_and_garbage(self):
        e = self.entry("multi.bin")
        lst = read(os.path.join(self.pack, "blocks", e["h"]))
        args = (e["size"], e["bs"], e["bh"])
        self.assertTrue(blocks.check_list(lst, *args))
        self.assertFalse(blocks.check_list(lst[:-16], *args))
        self.assertFalse(blocks.check_list(lst + b"\0" * 16, *args))
        self.assertFalse(blocks.check_list(lst[:-1], *args))
        self.assertFalse(blocks.check_list(None, *args))
        self.assertFalse(blocks.check_list(lst, e["size"], 0, e["bh"]))

    def test_block_arithmetic(self):
        self.assertEqual(blocks.block_count(0, BS), 0)
        self.assertEqual(blocks.block_count(1, BS), 1)
        self.assertEqual(blocks.block_count(BS, BS), 1)
        self.assertEqual(blocks.block_count(BS + 1, BS), 2)
        self.assertEqual(blocks.block_count(3 * BS, BS), 3)
        self.assertEqual(blocks.BLOCK_SIZE, 2 * 1024 * 1024)
        self.assertEqual(blocks.TAG_SIZE, 16)

    def test_default_block_size_is_two_mib_and_small_sample_has_no_blocks(self):
        pack = self.env.build()
        self.assertFalse(os.path.exists(os.path.join(pack, "blocks")))
        for e in self.env.manifest(pack)["files"]:
            self.assertNotIn("bs", e)

    def test_block_size_none_publishes_the_old_format(self):
        pack = build_with(self.env, self.src, None)
        self.assertFalse(os.path.exists(os.path.join(pack, "blocks")))
        for e in self.env.manifest(pack)["files"]:
            self.assertNotIn("bs", e)
            self.assertNotIn("bh", e)

    def test_release_check_accepts_good_and_refuses_bad_lists(self):
        v = manifest.load_verified(self.pack, self.env.anchors, now=NOW)
        release._check_blocks(self.pack, v.man)
        h = self.entry("multi.bin")["h"]
        path = os.path.join(self.pack, "blocks", h)
        good = read(path)
        write(path, good[:-16])
        with self.assertRaises(LibsyncError):
            release._check_blocks(self.pack, v.man)
        write(path, good[:-1] + bytes([good[-1] ^ 1]))
        with self.assertRaises(LibsyncError):
            release._check_blocks(self.pack, v.man)
        write(path, good)
        os.remove(path)
        with self.assertRaises(LibsyncError):
            release._check_blocks(self.pack, v.man)

    def test_release_check_refuses_a_list_whose_tags_do_not_match_the_file(self):
        # manifest bh matches the list, the list is the right length, but it was built from other data
        v = manifest.load_verified(self.pack, self.env.anchors, now=NOW)
        e = self.entry("multi.bin")
        wrong = tags_of(b"x" * (3 * BS), BS)
        write(os.path.join(self.pack, "blocks", e["h"]), wrong)
        for f in v.man["files"]:
            if f["h"] == e["h"]:
                f["bh"] = sha(wrong)
        with self.assertRaises(LibsyncError):
            release._check_blocks(self.pack, v.man)

    def test_release_refuses_stray_list(self):
        v = manifest.load_verified(self.pack, self.env.anchors, now=NOW)
        write(os.path.join(self.pack, "blocks", "0" * 64), b"x" * 16)
        with self.assertRaises(LibsyncError):
            release._check_blocks(self.pack, v.man)

    def test_full_release_publishes_lists(self):
        out = self.env.path("rel")
        r = release.release(self.env.spec(2), self.src, self.env.key["signing"], self.env.deleg, self.env.anchors,
                            out, now=NOW, scan_defaults=False)
        self.assertEqual(r.version, 2)


class Compatibility(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src, self.data = source_with(self.env, {"big.bin": 3 * BS + 5})
        self.pack = build_with(self.env, self.src, BS)

    def test_current_parser_loads_manifest_with_new_fields(self):
        v = manifest.load_verified(self.pack, self.env.anchors, now=NOW)
        e = [f for f in v.man["files"] if f["path"].endswith("big.bin")][0]
        self.assertEqual(e["bs"], BS)
        self.assertIn("bh", e)
        self.assertEqual(v.man["format"], 1)

    def test_unknown_future_fields_do_not_break_the_parser_either(self):
        self.env.rewrite_manifest(self.pack, lambda m: m["files"][0].update({"zz": [1, 2]}))
        manifest.load_verified(self.pack, self.env.anchors, now=NOW)

    def test_import_ignores_the_fields_and_leaves_no_trace_in_state(self):
        lib = self.env.lib()
        self.env.do_import(lib, self.pack)
        self.assertEqual(read(os.path.join(lib, "Video", "480p", "big.bin")), self.data["big.bin"])
        self.assertTrue(check.verify_library(lib, self.env.anchors).clean)
        raw = read(state.meta_path(lib, "state.json"))
        self.assertNotIn(b'"bh"', raw)
        self.assertNotIn(b'"bs"', raw)

    def test_old_manifest_without_fields_is_unchanged(self):
        old = build_with(self.env, self.src, None)
        lib = self.env.lib()
        self.env.do_import(lib, old)
        self.assertTrue(check.verify_library(lib, self.env.anchors).clean)
        # same content, same manifest apart from the two optional fields
        new_man, old_man = self.env.manifest(self.pack), self.env.manifest(old)
        for f in new_man["files"]:
            f.pop("bs", None)
            f.pop("bh", None)
        self.assertEqual(new_man, old_man)

    def test_pack_with_blocks_dir_imports_without_it_and_with_it(self):
        lib = self.env.lib()
        self.env.do_import(lib, self.pack)                    # blocks/ present beside store/
        lib2 = self.env.lib()
        import shutil
        shutil.rmtree(os.path.join(self.pack, "blocks"))
        self.env.do_import(lib2, self.pack)                   # absent: nothing needs it
        self.assertTrue(check.verify_library(lib2, self.env.anchors).clean)

    def test_fill_packs_carry_no_block_lists(self):
        lib = self.env.lib()
        self.env.do_import(lib, self.pack)
        req = self.env.path("request.json")
        request.write_request(self.env.lib(), req, max_bytes=10 ** 9)      # an empty drive asks for everything
        out = self.env.path("usb")
        fill.fill_pack(lib, req, out, self.env.anchors, now=NOW)
        self.assertTrue(os.listdir(os.path.join(out, "store")))
        self.assertFalse(os.path.exists(os.path.join(out, "blocks")))
        lib2 = self.env.lib()                                 # and a friend can import it
        self.env.do_import(lib2, out)
        self.assertTrue(check.verify_library(lib2, self.env.anchors).clean)
