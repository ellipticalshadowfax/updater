"""The System collection: a signed bridges.json that travels in every pack (build, import, fill, fetcher loader)."""
import json
import os
import unittest

from tests.helpers import Env, NOW, SAMPLES, SYSTEM, BRIDGES_FILE, ALL_PATHS, read, write
from libsync import fill, request, state
from fetch import bridges

SYS_COL = "placeholder-system"


def bridge_doc(tag):
    return {"format": 1,
            "snowflake": ["snowflake 192.0.2.%d:80 2B280B23E1107BB62ABFC40DDCC8824814F80A72" % tag],
            "obfs4": ["obfs4 192.0.2.%d:443 0123456789ABCDEF0123456789ABCDEF01234567 cert=AAAA iat-mode=0" % tag],
            "webtunnel": []}


class SystemCollection(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)

    def new_source(self, tag):
        src = self.env.source()
        write(os.path.join(src, SYS_COL, "bridges.json"), json.dumps(bridge_doc(tag)))
        return src

    def test_sample_spec_has_a_non_atomic_system_collection(self):
        with open(os.path.join(SAMPLES, "spec.json")) as f:
            col = json.load(f)["collections"][SYS_COL]
        self.assertEqual((col["dest"], col["atomic"]), ("System", False))
        self.assertTrue(os.path.isfile(os.path.join(SAMPLES, "source", SYS_COL, "bridges.json")))

    def test_pack_carries_bridges_json_and_the_sample_file_parses(self):
        pack = self.env.build()
        self.assertEqual(self.env.entry(pack, BRIDGES_FILE)["path"], BRIDGES_FILE)
        self.assertEqual(sorted(p["path"] for p in self.env.manifest(pack)["files"]), sorted(ALL_PATHS))
        got = bridges.parse_bridges(read(os.path.join(SAMPLES, "source", SYS_COL, "bridges.json")))
        self.assertEqual(sorted(got), ["obfs4", "snowflake", "webtunnel"])

    def test_fetcher_loader_finds_it_in_an_imported_library(self):
        lib, _ = self.env.installed()
        self.assertTrue(os.path.isfile(os.path.join(lib, "System", "bridges.json")))
        got = bridges.load_from_library(lib)
        self.assertTrue(got["obfs4"] and got["snowflake"])

    def test_newer_pack_updates_bridges_with_no_network(self):
        lib, _ = self.env.installed(source=self.new_source(1))
        self.assertEqual(bridges.load_from_library(lib)["obfs4"], bridge_doc(1)["obfs4"])
        newer = self.env.build(source=self.new_source(9), version=2)     # e.g. a USB pack
        self.env.do_import(lib, newer)
        self.assertEqual(bridges.load_from_library(lib), {k: v for k, v in bridge_doc(9).items() if k != "format"})

    def test_friend_fill_pack_delivers_new_bridges(self):
        donor, _ = self.env.installed(source=self.new_source(1))
        self.env.do_import(donor, self.env.build(source=self.new_source(9), version=2))
        mine, _ = self.env.installed(source=self.new_source(1))          # a drive stuck on the old list
        req = self.env.path("req.json")
        request.write_request(mine, req, max_bytes=10 ** 9, types=["books", "data", "audio", "video"])
        out = self.env.uniq("fillpack")
        fill.fill_pack(donor, req, out, self.env.anchors, now=NOW)
        self.env.do_import(mine, out)
        self.assertEqual(bridges.load_from_library(mine)["obfs4"], bridge_doc(9)["obfs4"])

    def test_hand_edited_list_is_ignored_until_replaced(self):
        lib, _ = self.env.installed()
        write(os.path.join(lib, "System", "bridges.json"), json.dumps(bridge_doc(5)))
        self.assertEqual(bridges.load_from_library(lib), {})
        self.assertIn(BRIDGES_FILE, state.load_state(lib)["have"])


if __name__ == "__main__":
    unittest.main()
