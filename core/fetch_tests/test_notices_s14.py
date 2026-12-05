"""Client side: the preview fetches the one notice file by hash, and the loader chooses what to show.
Fake onion and fake SOCKS only; nothing here contacts any real host or says anything about real Tor."""
import functools
import hashlib
import os
import unittest

from nacl.signing import SigningKey

from tests.helpers import Env, NOW, SYSTEM, read, snapshot, write
from libsync import notices as N, state
from libsync.util import canonical
from fetch import notices as FN
from fetch import socks5
from fetch.downloader import Fetcher
from fetch.errors import Cancelled
from .base import ONION
from .servers import FakeOnion, FakeSocks

D = "2026-11-30"
ON_DATE = 1796126400            # 2026-12-01 12:00 UTC


def sign(env, who, data):
    return SigningKey(read(env.key[who])).sign(data).signature


def note(nid="n1", date=D, expires=None, title=None, text=None):
    d = {"id": nid, "date": date, "title": title or {"en": "New bridges", "es": "Puentes nuevos"},
         "text": text or {"en": "New bridges are out.", "es": "Hay puentes nuevos."}}
    if expires:
        d["expires"] = expires
    return d


def doc(*notes):
    return canonical({"format": 1, "notices": list(notes)})


class World(unittest.TestCase):
    """A server pack (optionally with a notice) and a library at the same or an older state."""

    def setUp(self):
        self.env = Env(self)
        self.src = self.env.source()
        self.lib = self.env.lib()

    def pack(self, data=None, sig=None, version=1, source=None):
        src = source or self.src
        sysdir = os.path.join(src, SYSTEM)
        for name, blob in (("notices.json", data), ("notices.json.sig", sig)):
            p = os.path.join(sysdir, name)
            if blob is not None:
                write(p, blob)
            elif os.path.exists(p):
                os.remove(p)
        return self.env.build(source=src, version=version)

    def serve(self, pack):
        self.onion = FakeOnion(self, pack)
        self.socks = FakeSocks(self, self.onion.port)
        return pack

    def fetcher(self, **kw):
        kw.setdefault("now", NOW)
        kw.setdefault("free_bytes", 10 ** 9)
        kw.setdefault("reserve", 0)
        kw.setdefault("sleep", lambda s: None)
        return Fetcher(self.lib, self.env.anchors, functools.partial(socks5.connect, ("127.0.0.1", self.socks.port)),
                       ONION, **kw)

    def preview_files(self, wanted=None, **kw):
        f = self.fetcher(**kw)
        f.fetch_metadata()
        return f, f.fetch_small_files(wanted or {N.NOTICES_PATH: N.MAX_BYTES, N.SIG_PATH: 1024})

    def store_paths(self):
        return [p for p in self.onion.paths() if p.startswith("/store/")]

    def hash_of(self, pack, path):
        return self.env.entry(pack, path)["h"]


class Preview(World):
    def test_the_preview_fetches_only_the_notice_file_and_its_hash_checks_out(self):
        data = doc(note())
        self.serve(self.pack(data))
        f, got = self.preview_files()
        self.assertEqual(got, {N.NOTICES_PATH: data})
        self.assertEqual(self.store_paths(), ["/store/" + hashlib.sha256(data).hexdigest()])

    def test_the_signature_file_is_fetched_too_when_the_manifest_has_one(self):
        data = doc(note(text={"en": "see www.example.org"}))
        sig = sign(self.env, "root", data)
        self.serve(self.pack(data, sig))
        f, got = self.preview_files()
        self.assertEqual(got, {N.NOTICES_PATH: data, N.SIG_PATH: sig})
        self.assertEqual(len(self.store_paths()), 2)

    def test_no_notice_in_the_manifest_means_no_extra_request(self):
        self.serve(self.pack())
        f, got = self.preview_files()
        self.assertEqual(got, {})
        self.assertEqual(self.store_paths(), [])

    def test_the_request_has_no_new_header_and_no_identifier(self):
        self.serve(self.pack(doc(note())))
        self.preview_files()
        by = dict(self.onion.requests[::-1])           # last request per path
        manifest_headers = dict(self.onion.requests)["/manifest.json"]
        notice_headers = [h for p, h in self.onion.requests if p.startswith("/store/")][0]
        self.assertEqual(sorted(notice_headers), sorted(manifest_headers))
        self.assertLessEqual(set(notice_headers), {"host", "accept-encoding", "connection"})
        self.assertEqual(notice_headers.get("host"), manifest_headers.get("host"))
        for k, v in notice_headers.items():
            self.assertNotIn("cookie", k)
            self.assertNotIn("id", k.split("-"))
        self.assertTrue(by)

    def test_a_wrong_hash_is_dropped_silently(self):
        data = doc(note())
        pack = self.serve(self.pack(data))
        self.onion.overrides["/store/" + hashlib.sha256(data).hexdigest()] = doc(note("other"))
        f, got = self.preview_files()
        self.assertEqual(got, {})

    def test_a_short_or_long_body_is_dropped(self):
        data = doc(note())
        self.serve(self.pack(data))
        url = "/store/" + hashlib.sha256(data).hexdigest()
        for body in (data[:-1], data + b" "):
            self.onion.overrides[url] = body
            f, got = self.preview_files()
            self.assertEqual(got, {}, len(body))

    def test_a_file_the_manifest_lists_above_the_cap_is_never_requested(self):
        data = doc(note(text={"en": "x" * 1900}))
        self.serve(self.pack(data))
        f, got = self.preview_files({N.NOTICES_PATH: len(data) - 1})
        self.assertEqual(got, {})
        self.assertEqual(self.store_paths(), [])

    def test_a_missing_file_and_a_dropped_connection_are_dropped_silently(self):
        data = doc(note())
        self.serve(self.pack(data))
        url = "/store/" + hashlib.sha256(data).hexdigest()
        self.onion.missing.add(url)
        self.assertEqual(self.preview_files()[1], {})
        self.onion.missing.discard(url)
        self.onion.cut[url] = 5
        self.assertEqual(self.preview_files()[1], {})

    def test_a_file_already_held_is_not_fetched_again(self):
        data = doc(note())
        pack = self.pack(data, version=1)
        self.env.do_import(self.lib, pack)
        self.serve(self.pack(data, version=2))                 # a newer manifest, the notice file unchanged
        f, got = self.preview_files()
        self.assertEqual(got, {})
        self.assertEqual(self.store_paths(), [])

    def test_a_changed_file_is_fetched_when_the_held_hash_differs(self):
        self.env.do_import(self.lib, self.pack(doc(note("a")), version=1))
        new = doc(note("b"))
        self.serve(self.pack(new, version=2))
        f, got = self.preview_files()
        self.assertEqual(got, {N.NOTICES_PATH: new})

    def test_an_older_manifest_on_the_server_never_brings_a_notice(self):
        old = self.pack(doc(note("old")), version=1)
        self.env.do_import(self.lib, self.pack(doc(note("new")), version=2))
        self.serve(old)
        f, got = self.preview_files()
        self.assertEqual(got, {})
        self.assertEqual(self.store_paths(), [])

    def test_the_library_and_the_state_are_untouched(self):
        self.env.do_import(self.lib, self.pack(doc(note("a")), version=1))
        before = snapshot(self.lib)
        self.serve(self.pack(doc(note("b")), version=2))
        self.preview_files()
        after = snapshot(self.lib)
        changed = set(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        self.assertTrue(all(k.startswith(".library/fetch") for k in changed), changed)

    def test_cancel_is_not_swallowed(self):
        self.serve(self.pack(doc(note())))
        f = self.fetcher()
        f.fetch_metadata()
        f.cancel = lambda: True
        with self.assertRaises(Cancelled):
            f.fetch_small_files({N.NOTICES_PATH: N.MAX_BYTES})

    def test_nothing_is_stored_in_the_pack_and_no_other_file_is_requested(self):
        self.serve(self.pack(doc(note())))
        f, got = self.preview_files()
        self.assertFalse(os.path.isdir(f.store) and os.listdir(f.store))
        self.assertEqual(len(self.store_paths()), 1)


class Choosing(World):
    """Fetch.notices.choose: what the user is shown, from the library and/or what the preview fetched."""

    def imported(self, data, sig=None, version=1):
        self.env.do_import(self.lib, self.pack(data, sig, version=version))

    def choose(self, lang="en", fetched=None, now=ON_DATE):
        return FN.choose(self.lib, self.env.anchors, now=now, lang=lang, fetched=fetched)

    def test_nothing_without_a_library_file(self):
        self.imported(None)
        self.assertIsNone(self.choose())

    def test_a_stored_notice_is_shown_with_its_date_and_text_in_both_languages(self):
        self.imported(doc(note()))
        en, es = self.choose("en"), self.choose("es")
        self.assertEqual((en.id, en.date, en.title, en.text), ("n1", D, "New bridges", "New bridges are out."))
        self.assertEqual((es.title, es.text), ("Puentes nuevos", "Hay puentes nuevos."))

    def test_the_other_language_is_the_fallback(self):
        self.imported(doc(note(title={"es": "Solo"}, text={"es": "texto"})))
        self.assertEqual(self.choose("en").text, "texto")

    def test_an_expired_notice_is_not_shown_and_the_expiry_day_still_is(self):
        self.imported(doc(note(expires="2026-11-30")))
        self.assertIsNone(self.choose())
        self.assertIsNotNone(self.choose(now=ON_DATE - 86400))            # on 2026-11-30 itself

    def test_a_seen_notice_is_not_shown_again_even_after_a_restart(self):
        self.imported(doc(note("a"), note("b", date="2026-12-01")))
        self.assertEqual(self.choose().id, "b")                           # the newest first
        N.mark_seen(self.lib, "b")
        self.assertEqual(self.choose().id, "a")
        N.mark_seen(self.lib, "a")
        self.assertIsNone(self.choose())
        self.assertIsNone(FN.choose(self.lib, self.env.anchors, now=ON_DATE, lang="en"))     # a fresh call, same drive

    def test_a_tampered_library_file_is_ignored(self):
        self.imported(doc(note()))
        write(os.path.join(self.lib, "System", "notices.json"), doc(note("evil")))
        self.assertIsNone(self.choose())

    def test_a_missing_or_oversized_library_file_is_ignored(self):
        self.imported(doc(note()))
        os.remove(os.path.join(self.lib, "System", "notices.json"))
        self.assertIsNone(self.choose())
        write(os.path.join(self.lib, "System", "notices.json"), b" " * (N.MAX_BYTES + 5))
        self.assertIsNone(self.choose())

    def test_bad_format_and_markup_and_oversize_are_ignored(self):
        for bad in (b"not json", canonical({"format": 2, "notices": []}), doc(note(text={"en": "<b>x</b>"})),
                    doc(note(text={"en": "x" * (N.MAX_TEXT + 1)})), canonical([1])):
            self.setUp()
            self.imported(bad)
            self.assertIsNone(self.choose(), bad[:30])

    def test_an_address_needs_the_root_signature_in_the_library_too(self):
        data = doc(note(text={"en": "see www.example.org"}))
        self.imported(data)
        self.assertIsNone(self.choose())                                  # no signature file
        self.setUp()
        self.imported(data, sign(self.env, "signing", data))              # delegated key only
        self.assertIsNone(self.choose())
        self.setUp()
        self.imported(data, sign(self.env, "root", data))
        got = self.choose()
        self.assertEqual(got.text, "see www.example.org")
        self.setUp()
        self.imported(data, sign(self.env, "backup", data))
        self.assertIsNotNone(self.choose())

    def test_a_tampered_signature_file_in_the_library_counts_as_no_signature(self):
        data = doc(note(text={"en": "see www.example.org"}))
        self.imported(data, sign(self.env, "root", data))
        good = sign(self.env, "root", data)
        # flip a bit: replacing the last byte with 0x00 left a valid signature one run in 256 (keys are random per run)
        write(os.path.join(self.lib, "System", "notices.json.sig"), good[:-1] + bytes([good[-1] ^ 1]))
        self.assertIsNone(self.choose())

    def test_fetched_files_win_over_the_library_and_a_bad_fetched_file_falls_back(self):
        self.imported(doc(note("held")))
        new = doc(note("fresh", date="2026-12-01"))
        self.assertEqual(self.choose(fetched={N.NOTICES_PATH: new}).id, "fresh")
        self.assertEqual(self.choose(fetched={N.NOTICES_PATH: b"junk"}).id, "held")
        self.assertEqual(self.choose(fetched={N.NOTICES_PATH: doc(note("x", text={"en": "a.com"}))}).id, "held")

    def test_a_verified_fetched_file_that_has_nothing_to_show_hides_the_old_stored_one(self):
        self.imported(doc(note("held")))
        self.assertIsNone(self.choose(fetched={N.NOTICES_PATH: doc()}))
        self.assertIsNone(self.choose(fetched={N.NOTICES_PATH: doc(note("old", expires="2026-01-01"))}))

    def test_a_fetched_signature_goes_with_a_held_file_and_vice_versa(self):
        data = doc(note(text={"en": "see www.example.org"}))
        self.imported(data)                                               # held without a signature
        sig = sign(self.env, "root", data)
        self.assertEqual(self.choose(fetched={N.SIG_PATH: sig}).id, "n1")

    def test_a_fetched_file_is_never_written_to_the_library(self):
        self.imported(None)
        before = snapshot(self.lib)
        self.choose(fetched={N.NOTICES_PATH: doc(note())})
        self.assertEqual(snapshot(self.lib), before)

    def test_a_damaged_state_means_nothing_is_shown_and_nothing_raises(self):
        self.imported(doc(note()))
        write(state.meta_path(self.lib, "state.json"), b"{")
        self.assertIsNone(self.choose())


class Local(World):
    def test_last_check_roundtrip_and_junk(self):
        os.makedirs(os.path.join(self.lib, ".library"))
        self.assertIsNone(FN.last_check(self.lib))
        FN.write_last_check(self.lib, 1700000123)
        self.assertEqual(FN.last_check(self.lib), 1700000123)
        for junk in (b"{", b"[]", b'{"format":1,"at":"x"}', b'{"format":1,"at":-5}', b'{"format":2,"at":5}', b""):
            write(os.path.join(self.lib, ".library", "last-check.json"), junk)
            self.assertIsNone(FN.last_check(self.lib), junk)

    def test_the_last_check_file_is_not_the_state_and_changes_no_managed_file(self):
        self.env.do_import(self.lib, self.pack())
        st = read(state.meta_path(self.lib, "state.json"))
        FN.write_last_check(self.lib, NOW)
        self.assertEqual(read(state.meta_path(self.lib, "state.json")), st)
        from libsync.check import verify_library
        self.assertTrue(verify_library(self.lib, self.env.anchors).clean)

    def test_the_age_of_the_installed_list_comes_from_the_drive(self):
        self.assertIsNone(FN.manifest_installed_at(self.lib))
        self.env.do_import(self.lib, self.pack())
        path = state.meta_path(self.lib, "manifest.json")
        os.utime(path, (1699000000, 1699000000))
        self.assertEqual(FN.manifest_installed_at(self.lib), 1699000000)


class Source(unittest.TestCase):
    def test_nothing_in_the_notice_code_can_open_or_run_anything(self):
        import re
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        files = [os.path.join(root, "libsync", "notices.py"), os.path.join(root, "fetch", "notices.py")]
        for p in files:
            src = read(p).decode("utf-8")
            code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
            for bad in ("webbrowser", "subprocess", "os.system", "startfile", "eval(", "exec(", "__import__", "socket",
                        "urllib", "http.client", "popen", "Popen"):
                self.assertNotIn(bad, code, (os.path.basename(p), bad))


if __name__ == "__main__":
    unittest.main()
