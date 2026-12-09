"""Launcher side: the notice on the update-check result, after imports, with no network, "Got it", and the
"last checked" lines. Fakes only (fake onion over a pack folder, fake SOCKS); nothing contacts any real host."""
import functools
import hashlib
import os
import unittest
from unittest import mock

from nacl.signing import SigningKey

from launcher.tests.support import H, make_launcher
from launcher.tests.test_tk_smoke import pump
from launcher import online, strings
from launcher.model import Launcher
from libsync import notices as N, state
from libsync.util import canonical
from fetch import notices as FN
from fetch import socks5
from fetch.errors import Cancelled
from fetch_tests.servers import FakeOnion, FakeSocks

try:
    import tkinter as tk
    _r = tk.Tk()
    _r.destroy()
    HAVE_DISPLAY = True
except Exception:
    HAVE_DISPLAY = False

ONION = "abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcd.onion"
D = "2026-11-30"
DAY = 86400


def note(nid="n1", date=D, expires=None, title=None, text=None):
    d = {"id": nid, "date": date, "title": title or {"en": "New bridges", "es": "Puentes nuevos"},
         "text": text or {"en": "New bridges are out. Update soon.", "es": "Hay puentes nuevos. Actualice pronto."}}
    if expires:
        d["expires"] = expires
    return d


def doc(*notes):
    return canonical({"format": 1, "notices": list(notes)})


class Base(unittest.TestCase):
    def setUp(self):
        self.env = H.Env(self)
        self.src = self.env.source()
        self.versions = 0

    def sign(self, who, data):
        return SigningKey(H.read(self.env.key[who])).sign(data).signature

    def build(self, data=None, sig=None, version=1):
        sysdir = os.path.join(self.src, H.SYSTEM)
        for name, blob in (("notices.json", data), ("notices.json.sig", sig)):
            p = os.path.join(sysdir, name)
            if blob is not None:
                H.write(p, blob)
            elif os.path.exists(p):
                os.remove(p)
        return self.env.build(source=self.src, version=version)

    def serve(self, pack):
        self.onion = FakeOnion(self, pack)
        self.socks = FakeSocks(self, self.onion.port)

    def launcher(self, lang="en", free=10 ** 9, online_on=True, lib=None, now=None):
        env, L = make_launcher(self, env=self.env, free=free, lang=lang, lib=lib)
        if now is not None:
            L._now = now
        if online_on:
            self.fetcher = online.CoreFetcher(
                L.config, {"onion": ONION}, now=H.NOW, free_bytes=free, sleep=lambda s: None, backoff=0,
                connect=functools.partial(socks5.connect, ("127.0.0.1", self.socks.port)))
            L.fetcher = self.fetcher
        return L

    def preview(self, L):
        r = L.online_preview()
        self.assertTrue(r.ok, r.error and r.error.detail)
        return r.value

    def store_paths(self):
        return [p for p in self.onion.paths() if p.startswith("/store/")]

    def installed_text(self, plan):
        return "\n".join(plan.view.lines)


class OnlineCheck(Base):
    def test_the_notice_is_fetched_by_the_preview_alone_and_shown_with_date_and_text_in_both_languages(self):
        data = doc(note())
        self.serve(self.build(data))
        for lang, title, text in (("en", "New bridges", "New bridges are out. Update soon."),
                                  ("es", "Puentes nuevos", "Hay puentes nuevos. Actualice pronto.")):
            L = self.launcher(lang)
            self.onion.requests[:] = []
            plan = self.preview(L)
            n = plan.notice
            self.assertEqual((n.id, n.date, n.title, n.text), ("n1", D, title, text))
            self.assertIn(D, "\n".join(n.lines))
            self.assertIn(text, "\n".join(n.lines))
            # before any big download is offered: the only file asked for is the notice, nothing else of the store
            self.assertEqual(self.store_paths(), ["/store/" + hashlib.sha256(data).hexdigest()])
            self.assertTrue(plan.view.can_import)
            self.assertGreater(plan.view.missing_bytes, 0)
            L.online_cancel(plan)

    def test_the_request_for_the_notice_carries_no_new_header_or_identifier(self):
        self.serve(self.build(doc(note())))
        self.preview(self.launcher())
        headers = [h for _p, h in self.onion.requests]
        names = set(k for h in headers for k in h)
        self.assertLessEqual(names, {"host", "accept-encoding", "connection"})
        self.assertEqual(len(set(tuple(sorted(h)) for h in headers)), 1)

    def test_got_it_is_remembered_on_the_drive_and_survives_a_restart(self):
        self.serve(self.build(doc(note())))
        L = self.launcher()
        plan = self.preview(L)
        L.online_cancel(plan)
        plan = self.preview(L)                          # not marked yet: shown again
        self.assertEqual(plan.notice.id, "n1")
        L.notice_seen(plan.notice)
        L.online_cancel(plan)
        self.assertEqual(N.seen_ids(L.config.library), ["n1"])
        self.assertIsNone(self.preview(L).notice)
        L2 = self.launcher(lib=L.config.library)       # "restart": a new launcher over the same drive
        plan2 = self.preview(L2)
        self.assertIsNone(plan2.notice)
        self.assertIsNone(L2.pending_notice())

    def test_a_new_notice_after_a_seen_one_is_shown(self):
        self.serve(self.build(doc(note("a"))))
        L = self.launcher()
        plan = self.preview(L)
        L.notice_seen(plan.notice)
        L.online_cancel(plan)
        self.serve(self.build(doc(note("a"), note("b", date="2026-12-02")), version=2))
        L = self.launcher(lib=L.config.library)
        self.assertEqual(self.preview(L).notice.id, "b")

    def test_a_held_notice_is_not_fetched_again_and_is_shown_from_the_library(self):
        self.serve(self.build(doc(note())))
        L = self.launcher()
        res = L.online_apply(self.preview(L))
        self.assertTrue(res.ok, res.error and res.error.detail)
        self.serve(self.build(doc(note()), version=2))
        L = self.launcher(lib=L.config.library)
        plan = self.preview(L)
        self.assertEqual(plan.notice.id, "n1")           # from the library: the hash is the one already held
        self.assertEqual(self.store_paths(), [])

    def test_an_expired_notice_is_not_shown(self):
        self.serve(self.build(doc(note(expires="2023-11-13"))))
        self.assertIsNone(self.preview(self.launcher()).notice)

    def test_the_last_day_of_a_notice_still_shows_it(self):
        self.serve(self.build(doc(note(expires="2023-11-14"))))
        self.assertIsNotNone(self.preview(self.launcher()).notice)

    def test_bad_notices_are_ignored_and_the_update_still_works(self):
        long_text = {"en": "x" * (N.MAX_TEXT + 1)}
        bad = {
            "wrong format number": canonical({"format": 2, "notices": [note()]}),
            "not json": b"this is not json",
            "oversized field": doc(note(text=long_text)),
            "oversized file": b" " * (N.MAX_BYTES + 1),
            "markup": doc(note(text={"en": "<b>hello</b> <a href='x'>x</a>"})),
            "control character": doc(note(text={"en": "a\u202eb"})),
            "address without signature": doc(note(text={"en": "go to www.example.org"})),
            "unknown setting": canonical({"format": 1, "notices": [dict(note(), action="open")]}),
        }
        for what, data in bad.items():
            self.setUp()
            self.serve(self.build(data))
            L = self.launcher()
            plan = self.preview(L)
            self.assertIsNone(plan.notice, what)
            self.assertTrue(plan.view.can_import, what)
            res = L.online_apply(plan)
            self.assertTrue(res.ok, (what, res.error and res.error.detail))
            self.assertIsNone(L.pending_notice(), what)               # nor after the import, from the library

    def test_a_wrong_hash_on_the_wire_is_ignored_and_the_update_still_works(self):
        data = doc(note())
        self.serve(self.build(data))
        self.onion.overrides["/store/" + hashlib.sha256(data).hexdigest()] = doc(note(text={"en": "forged"}))
        L = self.launcher()
        plan = self.preview(L)
        self.assertIsNone(plan.notice)
        self.assertTrue(plan.view.can_import)

    def test_an_address_needs_the_root_signature(self):
        data = doc(note(text={"en": "The server moved: http://example.org/new and abc.onion"}))
        for sig, shown in ((None, False), ("signing", False), ("rogue_root", False), ("root", True), ("backup", True)):
            self.setUp()
            self.serve(self.build(data, self.sign(sig, data) if sig else None))
            plan = self.preview(self.launcher())
            self.assertEqual(plan.notice is not None, shown, sig)
            if shown:
                self.assertIn("http://example.org/new", plan.notice.text)           # shown as plain text, verbatim

    def test_an_older_server_manifest_brings_no_notice(self):
        new = self.build(doc(note("new")), version=2)
        L = self.launcher(online_on=False)
        os.makedirs(L.config.library)
        self.env.do_import(L.config.library, new)
        old = self.build(doc(note("old")), version=1)
        self.serve(old)
        L = self.launcher(lib=L.config.library)
        plan = self.preview(L)
        self.assertEqual(self.store_paths(), [])
        self.assertEqual(plan.notice.id, "new")                       # the stored one: it is newer than the server's

    def test_showing_a_notice_changes_no_setting_and_writes_nothing_outside_the_library(self):
        self.serve(self.build(doc(note())))
        L = self.launcher()
        app = L.config.app_dir
        before = H.snapshot(app)
        plan = self.preview(L)
        L.notice_seen(plan.notice)
        L.online_cancel(plan)
        after = H.snapshot(app)
        changed = set(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        self.assertTrue(all(k.startswith("Library/.library") for k in changed), changed)

    def test_after_the_update_the_notice_in_the_library_is_not_shown_twice_once_seen(self):
        self.serve(self.build(doc(note())))
        L = self.launcher()
        plan = self.preview(L)
        L.notice_seen(plan.notice)
        res = L.online_apply(plan)
        self.assertTrue(res.ok, res.error and res.error.detail)
        self.assertEqual(N.seen_ids(L.config.library), ["n1"])         # the import kept the seen list
        self.assertIsNone(L.pending_notice())

    def test_an_unseen_notice_is_offered_again_after_the_update(self):
        self.serve(self.build(doc(note())))
        L = self.launcher()
        plan = self.preview(L)
        res = L.online_apply(plan)
        self.assertTrue(res.ok)
        self.assertEqual(L.pending_notice().id, "n1")


class FromPacks(Base):
    def test_a_notice_that_came_in_a_usb_pack_is_shown_after_the_import(self):
        pack = self.build(doc(note()))
        env, L = make_launcher(self, env=self.env)
        self.assertIsNone(L.pending_notice())
        r = L.run_import(pack)
        self.assertTrue(r.ok, r.error and r.error.detail)
        n = L.pending_notice()
        self.assertEqual((n.id, n.title, n.date), ("n1", "New bridges", D))
        L.notice_seen(n)
        self.assertIsNone(L.pending_notice())
        self.assertIsNone(L.pending_notice())

    def test_a_friend_pack_made_by_fill_carries_it_too(self):
        from libsync import fill, request
        pack = self.build(doc(note()))
        lib = self.env.lib()
        self.env.do_import(lib, pack)
        friend = self.env.lib()
        req = self.env.path("req.json")
        request.write_request(friend, req, max_bytes=10 ** 9)
        out = self.env.path("friend-pack")
        fill.fill_pack(lib, req, out, self.env.anchors, now=H.NOW)
        env, L = make_launcher(self, env=self.env, lib=friend)
        self.assertTrue(L.run_import(out).ok)
        self.assertEqual(L.pending_notice().id, "n1")

    def test_an_older_pack_never_brings_back_an_old_or_seen_notice(self):
        old = self.build(doc(note("old", date="2026-01-01")), version=1)
        new = self.build(doc(note("new", date="2026-06-01")), version=2)
        env, L = make_launcher(self, env=self.env)
        self.assertTrue(L.run_import(new).ok)
        n = L.pending_notice()
        self.assertEqual(n.id, "new")
        L.notice_seen(n)
        r = L.run_import(old)                                         # an older pack: only a source of files
        self.assertTrue(r.ok)
        self.assertIsNone(L.pending_notice())
        self.assertEqual(N.seen_ids(L.config.library), ["new"])

    def test_an_older_pack_on_a_drive_that_never_saw_the_new_notice_still_shows_only_the_newer_one(self):
        old = self.build(doc(note("old", date="2026-01-01")), version=1)
        new = self.build(doc(note("new", date="2026-06-01")), version=2)
        env, L = make_launcher(self, env=self.env)
        self.assertTrue(L.run_import(new).ok)
        self.assertTrue(L.run_import(old).ok)
        self.assertEqual(L.pending_notice().id, "new")

    def test_a_usb_pack_notice_with_an_unsigned_address_is_never_shown(self):
        pack = self.build(doc(note(text={"en": "visit www.example.org"})))
        env, L = make_launcher(self, env=self.env)
        self.assertTrue(L.run_import(pack).ok)
        self.assertIsNone(L.pending_notice())

    def test_a_drive_with_no_network_shows_the_stored_notice(self):
        pack = self.build(doc(note()))
        env, L = make_launcher(self, env=self.env)                    # default NullFetcher: there is no network layer
        self.assertTrue(L.run_import(pack).ok)
        r = L.online_preview()
        self.assertFalse(r.ok)                                        # the check fails, as it always did
        self.assertEqual(L.pending_notice().id, "n1")
        L.set_language("es")
        self.assertEqual(L.pending_notice().title, "Puentes nuevos")

    def test_a_tampered_stored_notice_is_not_shown(self):
        pack = self.build(doc(note()))
        env, L = make_launcher(self, env=self.env)
        self.assertTrue(L.run_import(pack).ok)
        H.write(os.path.join(L.config.library, "System", "notices.json"), doc(note("evil")))
        self.assertIsNone(L.pending_notice())


class TimeLines(Base):
    def test_last_checked_and_the_age_of_the_list_come_from_local_data(self):
        self.serve(self.build(doc(note())))
        L = self.launcher()
        plan = self.preview(L)
        text = self.installed_text(plan)
        self.assertIn("Last checked: not yet", text)
        self.assertIn("no list of files yet", text)
        L.online_cancel(plan)
        res = L.online_apply(self.preview(L))
        self.assertTrue(res.ok)
        lib = L.config.library
        man = state.meta_path(lib, "manifest.json")
        os.utime(man, (H.NOW - 10 * DAY, H.NOW - 10 * DAY))
        self.serve(self.build(doc(note()), version=2))
        L = self.launcher(lib=lib, now=H.NOW + 3 * DAY)
        text = self.installed_text(self.preview(L))
        self.assertRegex(text, r"Last checked: .*3 days ago")
        self.assertRegex(text, r"installed .*13 days ago")

    def test_today_yesterday_and_spanish(self):
        self.serve(self.build())
        L = self.launcher("es")
        self.preview(L)
        L.online_cancel()
        L2 = self.launcher("es", lib=L.config.library)
        text = self.installed_text(self.preview(L2))
        self.assertIn("Última revisión: hoy", text)
        L3 = self.launcher("en", lib=L.config.library, now=H.NOW + DAY)
        self.assertIn("Last checked: yesterday", self.installed_text(self.preview(L3)))

    def test_a_failed_check_does_not_count_as_checked(self):
        self.serve(self.build())
        L = self.launcher()
        self.onion.missing.add("/manifest.json")
        r = L.online_preview()
        self.assertFalse(r.ok)
        self.assertIsNone(FN.last_check(L.config.library))

    def test_the_lines_use_no_network_data(self):
        # the lines are built from the drive's own files: with the fetcher's request log untouched by them
        self.serve(self.build())
        L = self.launcher()
        self.preview(L)
        self.assertEqual(sorted(set(p for p, _h in self.onion.requests)),
                         ["/delegation.json", "/delegation.json.sig", "/manifest.json", "/manifest.json.sig"])


class Inert(Base):
    def test_nothing_is_opened_or_run_for_a_notice_full_of_addresses(self):
        import subprocess
        import webbrowser
        data = doc(note(text={"en": "open http://example.org/x now, or run abc.onion, www.evil.example/a.exe"}))
        self.serve(self.build(data, self.sign("root", data)))
        boom = mock.Mock(side_effect=AssertionError("something was opened or run"))
        with mock.patch.object(webbrowser, "open", boom), mock.patch.object(webbrowser, "open_new", boom), \
                mock.patch.object(webbrowser, "open_new_tab", boom), mock.patch.object(subprocess, "Popen", boom), \
                mock.patch.object(subprocess, "run", boom), mock.patch.object(os, "system", boom), \
                mock.patch.object(os, "startfile", boom, create=True):
            L = self.launcher()
            plan = self.preview(L)
            self.assertIn("www.evil.example/a.exe", plan.notice.text)
            L.notice_seen(plan.notice)
            L.online_cancel(plan)
            L.pending_notice()
        self.assertFalse(boom.called)

    def test_the_notice_view_is_only_text(self):
        data = doc(note())
        self.serve(self.build(data))
        n = self.preview(self.launcher()).notice
        for v in (n.id, n.date, n.title, n.text):
            self.assertIs(type(v), str)
        self.assertTrue(all(type(x) is str for x in n.lines))
        self.assertFalse(hasattr(n, "url") or hasattr(n, "link") or hasattr(n, "action") or hasattr(n, "command"))

    def test_launcher_code_has_no_way_to_open_or_run_anything(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for name in ("model.py", "app.py", "online.py", "strings.py"):
            src = H.read(os.path.join(root, name)).decode("utf-8")
            code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
            for bad in ("webbrowser", "startfile", "subprocess", "os.system", "eval(", "exec(", "os.popen"):
                self.assertNotIn(bad, code, (name, bad))


class Strings(unittest.TestCase):
    def test_every_notice_string_exists_in_both_languages_and_in_plain_words(self):
        keys = [k for k in strings.EN if k.startswith("notice.") or k.startswith("when.") or k.startswith("online.lastcheck")
                or k.startswith("online.listage")]
        self.assertGreaterEqual(len(keys), 8)
        for k in keys:
            self.assertIn(k, strings.ES, k)
            self.assertTrue(strings.ES[k].strip())
        for must in ("notice.gotit", "notice.later", "notice.heading", "notice.date"):
            self.assertIn(must, strings.EN)


@unittest.skipUnless(HAVE_DISPLAY, "no display: the Tk notice window is not built")
class Window(Base):
    """The Tk side through a replaced message box: which buttons it offers and what 'Got it' records. Opens one
    hidden-by-default root window and destroys it."""

    def test_got_it_records_and_later_does_not(self):
        from launcher.app import App
        pack = self.build(doc(note()))
        env, L = make_launcher(self, env=self.env)
        self.assertTrue(L.run_import(pack).ok)
        root = tk.Tk()
        try:
            root.update()                                                # not withdrawn: the status window waits to be mapped
            app = App(L, root)
            seen = []

            def fake(lines, icon="ok", title=None, parent=None, buttons=None, choice=None, answer="later"):
                seen.append((list(lines), title, [b[0] for b in buttons], [b[1] for b in buttons]))
                return fake.answer
            fake.answer = "later"
            with mock.patch.object(app, "message", fake):
                app.show_pending_notice()                                # read on a worker thread, shown on the Tk thread
                self.assertTrue(pump(root, lambda: len(seen) == 1))
                self.assertEqual(N.seen_ids(L.config.library), [])
                fake.answer = "got"
                app.show_pending_notice()
                self.assertTrue(pump(root, lambda: len(seen) == 2))
                self.assertEqual(N.seen_ids(L.config.library), ["n1"])
                app.show_notice(None)                                    # nothing to show: no window
            self.assertEqual(len(seen), 2)
            lines, title, labels, values = seen[0]
            self.assertEqual(lines[0], "New bridges")
            self.assertIn(D, "\n".join(lines))
            self.assertEqual(labels, ["Remind me later", "Got it"])
            self.assertEqual(values, ["later", "got"])
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
