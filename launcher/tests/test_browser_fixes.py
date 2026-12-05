"""System hidden from user lists, files kept by a partial update visible and freeable,
RemovePlan.bytes from library.estimate_freed."""
import json
import os
import shutil
import unittest

from launcher import tree as treemod
from launcher.model import Launcher
from launcher.strings import Translator
from launcher.tests.support import H, make_launcher
from libsync import fill, importer, library, request, state
from fetch import bridges

SYS_COL = "placeholder-system"
DROPPED = H.WW2                    # Books/History/modern/ww2.txt: in v1, gone from v2
NEWFILE = "Audio/Talks/new.mp3"    # only in v2, and its bytes never arrive


def top(roots, cid):
    return [r for r in roots if r.collection == cid]


class SystemHidden(unittest.TestCase):
    def setUp(self):
        self.env, self.L = make_launcher(self)
        self.pack = self.env.build()
        self.assertTrue(self.L.run_import(self.pack).ok)

    def test_the_sample_system_collection_is_a_books_collection_with_dest_system(self):
        man = self.env.manifest(self.pack)
        self.assertEqual(man["collections"][SYS_COL]["type"], "books")
        self.assertEqual(man["collections"][SYS_COL]["dest"], "System")
        self.assertIn(SYS_COL, library.library_status(self.L.config.library))   # core still reports it

    def test_browse_does_not_list_it(self):
        roots = self.L.browse().value
        self.assertEqual(top(roots, SYS_COL), [])
        self.assertEqual(len(roots), 5)
        self.assertNotIn("System/bridges.json", [f.path for r in roots for f in r.files()])

    def test_free_up_does_not_offer_it_even_when_it_is_the_only_thing_left(self):
        ids = [i.collection for i in self.L.free_up_suggestions().value]
        self.assertNotIn(SYS_COL, ids)
        self.assertEqual(len(ids), 5)
        for cid in ids:                                    # empty everything else
            self.assertTrue(self.L.apply_remove(_col_plan(cid)).ok)
        self.assertEqual(self.L.free_up_suggestions().value, [])
        self.assertTrue(os.path.isfile(os.path.join(self.L.config.library, "System", "bridges.json")))

    def test_a_system_type_collection_with_a_translated_title_is_hidden_by_dest_not_by_title(self):
        def drop_title(man):
            man["collections"][SYS_COL]["title"] = {"en": "Anything", "es": "Algo"}
        self.env.rewrite_manifest(self.pack, drop_title)
        self.assertTrue(self.L.run_import(self.pack).ok)
        self.assertEqual(top(self.L.browse().value, SYS_COL), [])

    def test_request_builder_never_names_it_but_a_fill_pack_still_carries_it(self):
        donor_env = self.env
        donor = self.L.config.library
        # explicit picks: the request must still let System flow, and must not list the user's pick of it
        cols = ["placeholder-audio", SYS_COL]
        out = self.env.path("req.json")
        self.assertTrue(self.L.make_request(out, max_gb=1, collections=cols).ok)
        want = json.loads(H.read(out).decode("utf-8"))["want"]["collections"]
        self.assertEqual(sorted(want), sorted(cols))       # System rides along even though the user cannot see it
        out2 = self.env.path("req2.json")
        self.assertTrue(self.L.make_request(out2, max_gb=1, collections=["placeholder-audio"]).ok)
        self.assertEqual(sorted(json.loads(H.read(out2).decode("utf-8"))["want"]["collections"]),
                         sorted(["placeholder-audio", SYS_COL]))
        # a friend whose list is stale asks only for audio: the pack from this drive still carries new bridges
        newer = self.env.build(source=_bridge_source(self.env, 9), version=2)
        self.assertTrue(self.L.run_import(newer).ok)
        fenv, F = make_launcher(self, env=self.env, lib=self.env.path("friend"))
        self.assertTrue(F.run_import(self.env.build(source=_bridge_source(self.env, 1), version=1)).ok)
        self.assertTrue(F.make_request(self.env.path("freq.json"), max_gb=1, collections=["placeholder-audio"]).ok)
        packdir = self.env.uniq("fill")
        report = fill.fill_pack(donor, self.env.path("freq.json"), packdir, self.env.anchors, now=H.NOW)
        self.assertEqual(report[SYS_COL]["status"], "complete")
        self.assertGreater(report[SYS_COL]["sent"], 0)
        self.assertTrue(F.run_import(packdir).ok)
        self.assertEqual(bridges.load_from_library(F.config.library)["obfs4"], _bridge_doc(9)["obfs4"])
        self.assertEqual(top(F.browse().value, SYS_COL), [])

    def test_hidden_does_not_stop_import_check_repair_and_the_bridge_loader(self):
        lib = self.L.config.library
        self.assertTrue(bridges.load_from_library(lib)["obfs4"])
        os.remove(os.path.join(lib, "System", "bridges.json"))        # damage it: Check my drive must see it
        view = self.L.check_drive().value
        self.assertFalse(view.report.clean)
        self.assertEqual([m["path"] for m in view.report.missing], ["System/bridges.json"])
        self.assertTrue(self.L.repair_drive(view).ok)
        self.assertTrue(self.L.run_import(self.pack).ok)               # import still restores it
        self.assertTrue(os.path.isfile(os.path.join(lib, "System", "bridges.json")))
        self.assertTrue(bridges.load_from_library(lib)["obfs4"])
        self.assertTrue(self.L.check_drive().value.report.clean)


def _bridge_doc(tag):
    return {"format": 1,
            "snowflake": ["snowflake 192.0.2.%d:80 2B280B23E1107BB62ABFC40DDCC8824814F80A72" % tag],
            "obfs4": ["obfs4 192.0.2.%d:443 0123456789ABCDEF0123456789ABCDEF01234567 cert=AAAA iat-mode=0" % tag],
            "webtunnel": []}


def _bridge_source(env, tag):
    src = env.source()
    H.write(os.path.join(src, SYS_COL, "bridges.json"), json.dumps(_bridge_doc(tag)))
    return src


def _col_plan(cid):
    p = treemod.RemovePlan()
    p.collections = [cid]
    return p


class KeptByPartialUpdate(unittest.TestCase):
    """A partial update (keep_old=True) leaves a file the new manifest dropped on the drive and in
    state['have'], but not in the manifest, so library_status() does not list it."""

    def setUp(self):
        self.env, self.L = make_launcher(self)
        self.lib = self.L.config.library
        self.assertTrue(self.L.run_import(self.env.build()).ok)
        src = self.env.source()
        os.remove(os.path.join(src, "placeholder-history-en", "modern", "ww2.txt"))
        H.write(os.path.join(src, "placeholder-audio", "new.mp3"), b"n" * 777)
        self.pack2 = self.env.build(source=src, version=2)
        os.remove(os.path.join(self.pack2, "store", self.env.entry(self.pack2, NEWFILE)["h"]))
        self.res = importer.import_pack(self.lib, self.pack2, self.env.anchors, now=H.NOW, keep_old=True,
                                        free_bytes=10 ** 9)

    def size(self):
        return os.path.getsize(os.path.join(self.lib, *DROPPED.split("/")))

    # -- investigation: what is true today (core, unchanged by this session) -------------------------
    def test_investigation_the_dropped_file_is_kept_on_disk_and_in_state_but_not_in_library_status(self):
        self.assertEqual(self.res.missing, [NEWFILE])
        self.assertTrue(os.path.isfile(os.path.join(self.lib, *DROPPED.split("/"))))
        self.assertIn(DROPPED, state.load_state(self.lib)["have"])
        listed = [f["path"] for c in library.library_status(self.lib).values() for f in c["files"]]
        self.assertNotIn(DROPPED, listed)
        self.assertNotIn(DROPPED, [e["path"] for e in self.env.manifest(self.pack2)["files"]])

    # -- intended behaviour ----------------------------------------------------------------------------
    def kept_root(self):
        roots = self.L.browse().value
        kept = [r for r in roots if r.collection == treemod.KEPT_ID]
        self.assertEqual(len(kept), 1)
        return kept[0]

    def test_browser_lists_it_as_kept_with_its_real_size(self):
        k = self.kept_root()
        self.assertEqual([f.path for f in k.files()], [DROPPED])
        self.assertEqual(k.files()[0].status, treemod.KEPT)
        self.assertEqual(k.size, self.size())
        self.assertEqual(self.L.status_label(treemod.KEPT), "Kept")

    def test_status_note_is_in_both_languages_and_not_a_raw_key(self):
        en, es = Translator("en"), Translator("es")
        for t in (en, es):
            for key in ("lib.status.kept", "lib.type.kept", "lib.kept.title", "lib.kept.note"):
                self.assertNotEqual(t(key), key)
        self.assertNotEqual(en("lib.status.kept"), es("lib.status.kept"))
        L = Launcher(self.L.config, lang="es", free_bytes=10 ** 9, now=H.NOW)
        self.assertEqual(L.status_label(treemod.KEPT), es("lib.status.kept"))
        self.assertEqual(top(L.browse().value, treemod.KEPT_ID)[0].label, es("lib.kept.title"))

    def test_free_up_offers_it_first_and_removing_frees_the_file(self):
        before = self.size()
        items = self.L.free_up_suggestions().value
        self.assertEqual(items[0].collection, treemod.KEPT_ID)
        self.assertEqual(items[0].bytes, self.size())
        self.assertEqual(items[0].files, [DROPPED])
        self.assertEqual(self.L.confirm_free_up_text(items[:1])[1].count(self.L.t.size(self.size())), 1)
        freed = self.L.apply_free_up(items[:1])
        self.assertTrue(freed.ok, freed.error)
        self.assertEqual(freed.value, before)
        self.assertFalse(os.path.exists(os.path.join(self.lib, *DROPPED.split("/"))))
        self.assertNotIn(DROPPED, state.load_state(self.lib)["have"])
        self.assertEqual([r for r in self.L.browse().value if r.collection == treemod.KEPT_ID], [])

    def test_removing_it_in_the_browser_uses_estimate_freed(self):
        k = self.kept_root()
        plan = self.L.plan_remove([k.files()[0]])
        self.assertEqual(plan.files, [DROPPED])
        self.assertEqual(plan.bytes, library.estimate_freed(self.lib, [DROPPED]))
        self.assertEqual(plan.bytes, self.size())
        self.assertTrue(self.L.apply_remove(plan).ok)

    def test_it_stays_kept_once_the_update_completes_until_the_user_frees_it(self):
        """A file the publisher dropped is KEPT by default (it used to be retired automatically at the end of an update), so it stays in the Kept list and on the drive;
        only the user's own choice (the Removed list, or Free up space) takes it away."""
        full = self.env.build(source=_src_with(self.env), version=2)      # the missing bytes are in this one
        self.assertTrue(self.L.run_import(full).ok)
        self.assertEqual([f.path for f in self.kept_root().files()], [DROPPED])
        self.assertTrue(os.path.isfile(os.path.join(self.lib, *DROPPED.split("/"))))
        items = self.L.free_up_suggestions().value                         # and the user can still free it
        self.assertEqual(items[0].collection, treemod.KEPT_ID)
        self.assertTrue(self.L.apply_free_up(items[:1]).ok)
        self.assertEqual([r for r in self.L.browse().value if r.collection == treemod.KEPT_ID], [])
        self.assertFalse(os.path.exists(os.path.join(self.lib, *DROPPED.split("/"))))


def _src_with(env):
    src = env.source()
    os.remove(os.path.join(src, "placeholder-history-en", "modern", "ww2.txt"))
    H.write(os.path.join(src, "placeholder-audio", "new.mp3"), b"n" * 777)
    return src


class PlanBytes(unittest.TestCase):
    def setUp(self):
        self.env, self.L = make_launcher(self)
        self.lib = self.L.config.library
        pack = self.env.build()
        self.assertTrue(self.L.run_import(pack).ok)

    def duplicate(self):
        """Two paths with the same contents: removing one really frees both (library.estimate_freed)."""
        src = self.env.source()
        shutil.copy(os.path.join(src, "placeholder-history-en", "ancient", "rome.txt"),
                    os.path.join(src, "placeholder-history-en", "ancient", "rome-copy.txt"))
        pack = self.env.build(source=src, version=2)
        self.assertTrue(self.L.run_import(pack).ok)

    def test_per_file_plan_counts_the_other_copies(self):
        self.duplicate()
        node = [n for r in self.L.browse().value for n in r.files() if n.path == H.ROME][0]
        naive = treemod.plan_remove([node])
        plan = self.L.plan_remove([node])
        self.assertEqual(naive.bytes, node.size)                    # the old per-path number
        self.assertEqual(plan.bytes, library.estimate_freed(self.lib, plan.files, plan.collections))
        self.assertEqual(plan.bytes, 2 * node.size)
        self.assertEqual(plan.files, naive.files)
        title, body = self.L.confirm_remove_text(plan)
        self.assertIn(self.L.t.size(2 * node.size), body)

    def test_collection_plan_uses_it_too(self):
        node = [r for r in self.L.browse().value if r.collection == "placeholder-audio"][0]
        plan = self.L.plan_remove([node])
        self.assertEqual(plan.collections, ["placeholder-audio"])
        self.assertEqual(plan.bytes, library.estimate_freed(self.lib, [], ["placeholder-audio"]))
        self.assertEqual(self.L.apply_remove(plan).value, plan.bytes)    # the promise equals what happened

    def test_a_plan_that_cannot_proceed_keeps_its_block_and_zero_bytes(self):
        node = [r for r in self.L.browse().value if r.collection == "placeholder-atlas"][0]
        part = node.files()[0]
        plan = self.L.plan_remove([part])
        self.assertEqual(plan.blocked, "lib.atomic_note")
        self.assertEqual(plan.bytes, 0)
        self.assertTrue(plan.empty)

    def test_restore_plan_bytes_are_unchanged(self):
        node = [r for r in self.L.browse().value if r.collection == "placeholder-audio"][0]
        self.assertTrue(self.L.apply_remove(self.L.plan_remove([node])).ok)
        node = [r for r in self.L.browse().value if r.collection == "placeholder-audio"][0]
        plan = self.L.plan_restore([node])
        self.assertEqual(plan.bytes, node.removed_bytes)

    def test_when_the_library_cannot_be_read_the_tree_number_is_kept(self):
        node = [r for r in self.L.browse().value if r.collection == "placeholder-audio"][0]
        shutil.rmtree(os.path.join(self.lib, ".library"))
        plan = self.L.plan_remove([node])                  # estimate fails: fall back, never crash
        self.assertEqual(plan.bytes, node.have_bytes)


if __name__ == "__main__":
    unittest.main()
