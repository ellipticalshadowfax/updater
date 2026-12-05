import os
import shutil
import unittest

from launcher.tests.support import H, make_launcher
from launcher.model import find_packs, NullFetcher
from launcher.errors_map import FetchFailed
from libsync import library, state

TOTAL = 120 + 300 + 150 + 140 + 800 + 800 + 1500 + 2000 + 5000 + H.BRIDGES_SIZE


class ImportFlow(unittest.TestCase):
    def test_preview_then_import(self):
        env, L = make_launcher(self, free=TOTAL + 10 ** 8)
        pack = env.build()
        r = L.preview_import(pack)
        self.assertTrue(r.ok, r.error)
        pv = r.value
        self.assertTrue(pv.can_import)
        self.assertEqual(pv.need_bytes, TOTAL)
        self.assertIn("This will add", pv.lines[0])
        done = L.run_import(pack)
        self.assertTrue(done.ok, done.error)
        self.assertEqual(done.value.result.added, len(H.ALL_PATHS))
        # idempotent: a second preview has nothing to do
        again = L.preview_import(pack).value
        self.assertTrue(again.nothing_to_do)
        self.assertFalse(again.can_import)

    def test_does_not_fit_blocks_and_offers_free_up(self):
        env, L = make_launcher(self, free=TOTAL + 100)           # default reserve is 16 MB
        r = L.preview_import(env.build())
        self.assertTrue(r.ok)
        self.assertFalse(r.value.fits)
        self.assertFalse(r.value.can_import)
        self.assertTrue(r.value.offer_free_up)
        self.assertTrue(any("will not fit" in x for x in r.value.lines))
        self.assertGreater(r.value.shortfall, 0)

    def test_import_into_full_drive_maps_to_space_error(self):
        env, L = make_launcher(self, free=100)
        r = L.run_import(env.build())
        self.assertFalse(r.ok)
        self.assertEqual(r.error.key, "space")
        self.assertTrue(r.error.free_up)
        self.assertGreater(r.error.shortfall, 0)
        self.assertFalse(os.path.exists(os.path.join(L.config.library, "Books")))

    def test_bad_pack_changes_nothing(self):
        env, L = make_launcher(self)
        pack = env.build()
        H.tamper(os.path.join(pack, "manifest.json"))
        r = L.run_import(pack)
        self.assertFalse(r.ok)
        self.assertIn(r.error.key, ("fake", "pack"))
        self.assertEqual(H.content_files(L.config.library), {})

    def test_missing_trust_file_is_setup_problem(self):
        env, L = make_launcher(self)
        os.remove(L.config.trust_path)
        r = L.preview_import(env.build())
        self.assertEqual(r.error.key, "setup")

    def test_find_packs(self):
        env, L = make_launcher(self)
        pack = env.build()
        usb = env.path("usb")
        shutil.copytree(pack, os.path.join(usb, "Update"))
        self.assertEqual(find_packs(usb), [os.path.join(usb, "Update")])
        self.assertEqual(find_packs(pack), [pack])
        self.assertEqual(find_packs(env.path("nope")), [])
        self.assertEqual(find_packs(env.path("keys")), [])


class OnlineStub(unittest.TestCase):
    def test_default_fetcher_is_unavailable_and_cleans_up(self):
        env, L = make_launcher(self)
        r = L.online_preview()
        self.assertFalse(r.ok)
        self.assertEqual(r.error.key, "offline")
        self.assertFalse(os.path.exists(L.config.fetch_dir))

    def test_injected_fetcher_manifest_only_preview_and_apply(self):
        env = H.Env(self)
        pack = env.build()
        store_src = env.clone(pack)

        class Fake(NullFetcher):
            def fetch_manifest(self, dest, progress=None):
                for n in ("manifest.json", "manifest.json.sig", "delegation.json", "delegation.json.sig"):
                    shutil.copy(os.path.join(store_src, n), dest)
                return dest

            def fetch_files(self, pack_dir, wanted, progress=None):
                shutil.copytree(os.path.join(store_src, "store"), os.path.join(pack_dir, "store"))

        env, L = make_launcher(self, env=env, fetcher=Fake(), free=TOTAL + 10 ** 8)
        r = L.online_preview()
        self.assertTrue(r.ok, r.error)
        self.assertEqual(r.value.view.need_bytes, 0)
        self.assertEqual(r.value.view.missing_bytes, TOTAL)
        self.assertIn("download", r.value.view.lines[0])
        self.assertTrue(r.value.view.can_import)
        done = L.online_apply(r.value)
        self.assertTrue(done.ok, done.error)
        self.assertEqual(done.value.result.added, len(H.ALL_PATHS))
        self.assertFalse(os.path.exists(L.config.fetch_dir))

    def test_online_not_enough_room_for_download(self):
        env = H.Env(self)
        src = env.build()

        class Fake(NullFetcher):
            def fetch_manifest(self, dest, progress=None):
                for n in ("manifest.json", "manifest.json.sig", "delegation.json", "delegation.json.sig"):
                    shutil.copy(os.path.join(src, n), dest)
                return dest
        env, L = make_launcher(self, env=env, fetcher=Fake(), free=TOTAL)
        v = L.online_preview().value.view
        self.assertFalse(v.can_import)
        self.assertTrue(v.offer_free_up)

    def test_fetch_failure_mapped(self):
        class Bad(NullFetcher):
            def fetch_manifest(self, dest, progress=None):
                raise FetchFailed("x")
        env, L = make_launcher(self, fetcher=Bad())
        self.assertEqual(L.online_preview().error.key, "offline")


class Share(unittest.TestCase):
    def test_request_then_fill(self):
        env = H.Env(self)
        donor, _ = env.installed()
        env2, friend = make_launcher(self, env=env)               # friend: empty drive, own trust.json
        # the friend makes a request, the donor fills it
        req = env.path("req.json")
        self.assertTrue(friend.make_request(req, max_gb=1).ok)
        env3 = env
        cfg_lib = donor
        _e, D = make_launcher(self, lib=cfg_lib, env=env)
        out = env.path("outpack")
        r = D.make_pack(req, out)
        self.assertTrue(r.ok, r.error)
        self.assertTrue(r.value.sent_any)
        self.assertTrue(os.path.isdir(os.path.join(out, "store")))

    def test_bad_request_mapped(self):
        env = H.Env(self)
        lib, _ = env.installed()
        _e, D = make_launcher(self, lib=lib, env=env)
        bad = env.path("bad.json")
        H.write(bad, "not json")
        r = D.make_pack(bad, env.path("o"))
        self.assertEqual(r.error.key, "request")


class Browser(unittest.TestCase):
    def setUp(self):
        self.env = H.Env(self)
        self.lib, _ = self.env.installed()
        _e, self.L = make_launcher(self, lib=self.lib, env=self.env)

    def roots(self):
        r = self.L.browse()
        self.assertTrue(r.ok, r.error)
        return dict((n.collection, n) for n in r.value)

    def test_tree_shape_and_totals(self):
        roots = self.roots()
        hist = roots[H.HIST]
        self.assertEqual(hist.label, "World History")
        self.assertEqual(hist.total_bytes, hist.have_bytes)
        self.assertEqual(hist.status, "have")
        self.assertEqual(hist.children[0].kind, "folder")
        self.assertIn("Have", self.L.collection_totals(hist))
        self.L.set_language("es")
        self.assertEqual(dict((n.collection, n) for n in self.L.browse().value)[H.HIST].label, "Historia Universal")

    def test_confirmation_text_uses_the_true_freed_number_with_duplicates(self):
        from launcher import tree
        src = self.env.source()
        H.write(os.path.join(src, H.VIDEO, "intro-copy.mp4"), H.read(os.path.join(src, H.VIDEO, "intro.mp4")))
        lib, _ = self.env.installed(source=src)
        _e, L = make_launcher(self, lib=lib, env=self.env)
        idx = tree.index(list(dict((n.collection, n) for n in L.browse().value).values()))
        plan = tree.plan_remove([idx["f:" + H.INTRO]])
        self.assertEqual(plan.bytes, 2000)                 # the tree only knows the one path
        _t, body = L.confirm_remove_text(plan)
        self.assertIn(L.t.size(4000), body)                # both copies go, so say so
        self.assertEqual(L.apply_remove(plan).value, 4000)

    def test_remove_file_restore_cycle_and_confirmation_text(self):
        from launcher import tree
        idx = tree.index(list(self.roots().values()))
        node = idx["f:" + H.ROME]
        plan = tree.plan_remove([node])
        self.assertEqual(plan.files, [H.ROME])
        title, body = self.L.confirm_remove_text(plan)
        self.assertIn("free", body)
        self.assertIn("get it back later from a new update", body)
        r = self.L.apply_remove(plan)
        self.assertTrue(r.ok, r.error)
        self.assertEqual(r.value, 120)
        self.assertFalse(os.path.exists(os.path.join(self.lib, *H.ROME.split("/"))))
        idx = tree.index(list(self.roots().values()))
        self.assertEqual(idx["f:" + H.ROME].status, "removed")
        self.assertEqual(idx["d:%s:Books/History/ancient" % H.HIST].status, "mixed")
        self.assertTrue(tree.plan_remove([idx["f:" + H.ROME]]).blocked)
        rp = tree.plan_restore([idx["f:" + H.ROME]])
        self.assertTrue(self.L.apply_restore(rp).ok)
        self.assertEqual(tree.index(list(self.roots().values()))["f:" + H.ROME].status, "not_downloaded")

    def test_folder_remove_covers_only_present_files(self):
        from launcher import tree
        idx = tree.index(list(self.roots().values()))
        plan = tree.plan_remove([idx["d:%s:Books/History/ancient" % H.HIST]])
        self.assertEqual(sorted(plan.files), sorted([H.ROME, H.GREECE]))
        self.assertEqual(plan.bytes, 120 + 300)

    def test_atomic_files_only_whole(self):
        from launcher import tree
        idx = tree.index(list(self.roots().values()))
        part = idx["f:" + H.ATLAS1]
        plan = tree.plan_remove([part])
        self.assertTrue(plan.empty)
        self.assertEqual(plan.blocked, "lib.atomic_note")
        whole = tree.plan_remove([idx["c:" + H.ATLAS]])
        self.assertEqual(whole.collections, [H.ATLAS])
        self.assertEqual(whole.bytes, 1600)
        self.assertTrue(self.L.apply_remove(whole).ok)
        self.assertFalse(os.path.exists(os.path.join(self.lib, *H.ATLAS1.split("/"))))
        idx = tree.index(list(self.roots().values()))
        self.assertEqual(idx["c:" + H.ATLAS].status, "removed")
        rp = tree.plan_restore([idx["c:" + H.ATLAS]])
        self.assertTrue(self.L.apply_restore(rp).ok)

    def test_collection_plus_child_selection_not_double_counted(self):
        from launcher import tree
        idx = tree.index(list(self.roots().values()))
        plan = tree.plan_remove([idx["c:" + H.HIST], idx["f:" + H.ROME]])
        self.assertEqual(plan.collections, [H.HIST])
        self.assertEqual(plan.files, [])

    def test_free_up_order_and_never_automatic(self):
        status = self.L.status().value
        items = self.L.free_up_suggestions().value
        self.assertEqual([i.ctype for i in items], ["video", "audio", "data", "books", "books"])   # System is hidden
        self.assertTrue(all(i.bytes > 0 for i in items))
        items = self.L.free_up_suggestions(shortfall=7500).value
        self.assertEqual([i.enough for i in items], [False, True, False, False, False])  # video 7000 + audio 1500
        self.assertEqual(items[1].cumulative, 8500)
        # suggestions alone must not touch the drive
        self.assertEqual(self.L.status().value, status)

    def test_apply_free_up_removes_chosen_only(self):
        items = self.L.free_up_suggestions().value
        chosen = items[:1]
        title, body = self.L.confirm_free_up_text(chosen)
        self.assertIn("free", body)
        self.assertTrue(self.L.apply_free_up(chosen).ok)
        st = self.L.status().value
        self.assertEqual(st[chosen[0].collection]["have_bytes"], 0)
        self.assertGreater(st[H.HIST]["have_bytes"], 0)

    def test_free_up_then_import_fits(self):
        env, L = make_launcher(self, free=TOTAL + 20 * 10 ** 6)
        pack = env.build()
        self.assertTrue(L.run_import(pack).ok)
        self.assertTrue(L.apply_remove(__import__("launcher.tree", fromlist=["x"]).plan_remove(
            [n for n in L.browse().value if n.collection == H.VIDEO])).ok)
        # state still consistent: preview is a no-op (removed = tombstoned, not missing)
        self.assertTrue(L.preview_import(pack).value.nothing_to_do)

    def test_empty_library_browse(self):
        env, L = make_launcher(self)
        self.assertEqual(L.browse().value, [])
        self.assertFalse(L.home_info().value["has_library"])


if __name__ == "__main__":
    unittest.main()


class CheckMyDrive(unittest.TestCase):
    def setUp(self):
        self.env = H.Env(self)
        self.lib, self.pack = self.env.installed()

    def launcher(self, **kw):
        return make_launcher(self, lib=self.lib, env=self.env, **kw)[1]

    def test_clean_drive_in_both_languages(self):
        for lang in ("en", "es"):
            r = self.launcher(lang=lang).check_drive()
            self.assertTrue(r.ok, r.error)
            self.assertFalse(r.value.can_repair)
            self.assertIn(str(len(H.ALL_PATHS)), r.value.lines[0])
            self.assertNotIn("check.", r.value.lines[0])

    def test_no_library_is_not_an_error(self):
        _e, L = make_launcher(self)
        r = L.check_drive()
        self.assertTrue(r.ok)
        self.assertFalse(r.value.can_repair)

    def test_progress_reaches_the_ui(self):
        got = []
        self.launcher().check_drive(progress=lambda f, t: got.append((f, t)))
        self.assertTrue(got)
        self.assertEqual(got[-1][0], 1.0)
        self.assertFalse(got[-1][1].startswith("progress."))

    def test_problems_confirm_text_with_free_space_note_then_repair(self):
        H.tamper(os.path.join(self.lib, *H.ROME.split("/")))
        os.remove(os.path.join(self.lib, *H.GREECE.split("/")))
        for lang in ("en", "es"):
            L = self.launcher(lang=lang)
            r = L.check_drive()
            self.assertTrue(r.value.can_repair)
            title, body = L.confirm_repair_text(r.value)
            self.assertNotIn("{", body)
            self.assertTrue(title and ".yours" in body)
        L = self.launcher(free=10)
        view = L.check_drive().value
        _t, body = L.confirm_repair_text(view)
        self.assertIn("not enough free space", body)
        L = self.launcher()
        view = L.check_drive().value
        self.assertNotIn("not enough free space", L.confirm_repair_text(view)[1])
        res = L.repair_drive(view)
        self.assertTrue(res.ok, res.error)
        self.assertTrue(os.path.exists(os.path.join(self.lib, *H.ROME.split("/")) + ".yours"))
        self.assertTrue(L.check_drive().value.report.clean)

    def test_missing_trust_file_is_setup_problem(self):
        L = self.launcher()
        os.remove(L.config.trust_path)
        self.assertEqual(L.check_drive().error.key, "setup")
