"""Built-in notices, publisher/shared side (libsync.notices, the `notice` command, the release hook, the
optional "notices_seen" field of state.json). Fakes and scratch folders only; no network."""
import contextlib
import io
import json
import os
import unittest

from nacl.signing import SigningKey

from tests.helpers import Env, NOW, SYSTEM, read, write
from libsync import cli, faults, importer, keys, notices as N, release, state
from libsync.check import repair_library, verify_library
from libsync.errors import BadSignature, LibsyncError
from libsync.util import canonical

DATE = "2026-11-30"      # NOW (1700000000) is 2023-11-14, so these dates are in its future; tests pass now= where it matters


def sign(env, who, data):
    return SigningKey(read(env.key[who])).sign(data).signature


def note(nid="n1", date=DATE, expires=None, title=None, text=None, **extra):
    d = {"id": nid, "date": date,
         "title": title if title is not None else {"en": "New bridges", "es": "Puentes nuevos"},
         "text": text if text is not None else {"en": "New bridges are out. Update soon.",
                                                "es": "Hay puentes nuevos. Actualice pronto."}}
    if expires:
        d["expires"] = expires
    d.update(extra)
    return d


def doc(*notes, **extra):
    d = {"format": 1, "notices": list(notes)}
    d.update(extra)
    return canonical(d)


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class Detector(unittest.TestCase):
    YES = ["see https://example.org/a", "ftp://files.test", "http://", "go to abcdefgh.onion now", "xyz.onion",
           "www.example", "WWW.EXAMPLE", "example.com", "mail.example.org", "bit.ly/abc", "EXAMPLE.COM",
           "a.b.cc", "visit example．com", "file.txt", "Dr.Smith", "update soon.Thanks", "news.example.es.",
           "write to me at someone@example.net", "Example.Org", "exämple.de"]
    NO = ["", "New bridges are out.", "Version 1.2.3 is out.", "v2.0", "version 1.10.4", "Hello. World", "The end.",
          "wait... what", "e.g. this", "i.e. that", "3.14159", "10.5 GB", "Update soon.", "Mr. Smith", "U.S.",
          "a.m. or p.m.", "1.2.3.4", "Update 2.1rc", "step 1. then step 2.", "Actualice pronto.", "¿Listo? Sí.",
          "Wi-Fi", "it costs 5.50", "see page 3.", "ok.", "...", "a . b"]

    def test_addresses_are_detected(self):
        for s in self.YES:
            self.assertTrue(N.find_address(s), s)

    def test_ordinary_text_is_not(self):
        for s in self.NO:
            self.assertIsNone(N.find_address(s), s)

    def test_the_match_is_returned_for_the_publisher_message(self):
        self.assertEqual(N.find_address("visit www.example.org today").lower(), "www.example.org")

    def test_a_file_is_scanned_after_json_decoding_not_as_raw_text(self):
        raw = b'{"format":1,"notices":[{"id":"a","date":"2026-11-30","title":{"en":"t"},' \
              b'"text":{"en":"go to example\\u002ecom"}}]}'
        self.assertNotIn(b"example.com", raw)
        self.assertTrue(N.needs_root_signature(raw))

    def test_every_field_is_scanned(self):
        for build in (lambda a: note(title={"en": a}), lambda a: note(text={"es": a}),
                      lambda a: note(text={"en": "fine", "es": a})):
            self.assertTrue(N.needs_root_signature(doc(build("www.example.org"))))
        self.assertFalse(N.needs_root_signature(doc(note())))


class Validation(unittest.TestCase):
    def ok(self, *notes, **kw):
        return N.parse_notices(doc(*notes, **kw))

    def bad(self, data):
        with self.assertRaises(N.NoticesRefused):
            N.parse_notices(data)

    def test_a_good_notice_and_its_fields(self):
        n, = self.ok(note(expires="2027-01-31"))
        self.assertEqual((n.id, n.date, n.expires), ("n1", DATE, "2027-01-31"))
        self.assertEqual(n.text_for("es"), ("Puentes nuevos", "Hay puentes nuevos. Actualice pronto."))

    def test_one_language_is_enough_and_the_other_is_the_fallback(self):
        n, = self.ok(note(title={"es": "Solo español"}, text={"es": "texto"}))
        self.assertEqual(n.text_for("en"), ("Solo español", "texto"))
        n, = self.ok(note(title={"en": "Only English"}, text={"en": "text"}))
        self.assertEqual(n.text_for("es"), ("Only English", "text"))

    def test_title_and_text_languages_fall_back_independently(self):
        n, = self.ok(note(title={"en": "T"}, text={"es": "x"}))
        self.assertEqual(n.text_for("es"), ("T", "x"))

    def test_an_empty_list_is_fine(self):
        self.assertEqual(self.ok(), [])

    def test_caps_on_every_field(self):
        self.bad(doc(note(nid="x" * (N.MAX_ID + 1))))
        self.bad(doc(note(title={"en": "x" * (N.MAX_TITLE + 1)})))
        self.bad(doc(note(text={"en": "x" * (N.MAX_TEXT + 1)})))
        self.bad(doc(*[note(nid="n%d" % i) for i in range(N.MAX_NOTICES + 1)]))
        self.bad(b" " * (N.MAX_BYTES + 1))
        self.ok(note(nid="x" * N.MAX_ID, title={"en": "x" * N.MAX_TITLE}, text={"en": "x" * N.MAX_TEXT}))

    def test_markup_is_refused(self):
        for t in ("<b>hi</b>", "a < b", "x > y", "<script>alert(1)</script>", "<!-- c -->", "<a href=x>t</a>"):
            self.bad(doc(note(text={"en": t})))
            self.bad(doc(note(title={"en": t})))

    def test_control_and_direction_characters_are_refused(self):
        for t in ("a\x00b", "a\x1bb", "a\u202eb", "a\u200bb", "tab\there", "a\rb"):
            self.bad(doc(note(text={"en": t})))
        self.ok(note(text={"en": "line one\nline two"}))

    def test_bad_shapes(self):
        self.bad(b"not json")
        self.bad(b"\xff\xfe")
        self.bad(b"[]")
        self.bad(canonical({"format": 2, "notices": []}))
        self.bad(canonical({"format": True, "notices": []}))
        self.bad(canonical({"notices": []}))
        self.bad(canonical({"format": 1}))
        self.bad(doc(note(), extra=1))
        self.bad(doc(note(color="red")))
        self.bad(doc(note(nid="bad id")))
        self.bad(doc(note(nid="../x")))
        self.bad(doc(note(nid="")))
        self.bad(doc(note(nid=7)))
        self.bad(doc(note(date="2026-13-01")))
        self.bad(doc(note(date="20261130")))
        self.bad(doc(note(date="2026-11-30T00:00")))
        self.bad(doc(note(expires="soon")))
        self.bad(doc(note(title={})))
        self.bad(doc(note(text={})))
        self.bad(doc(note(title={"fr": "x"})))
        self.bad(doc(note(text={"en": 5})))
        self.bad(doc(note(text="plain string")))
        self.bad(doc(note(text={"en": ""})))
        self.bad(doc(note(nid="a"), note(nid="a")))
        self.bad(doc("not an object"))

    def test_one_bad_notice_refuses_the_whole_file(self):
        self.bad(doc(note(nid="good"), note(nid="bad", text={"en": "<b>"})))

    def test_expiry_and_dates(self):
        n, = self.ok(note(date="2026-11-30", expires="2026-12-05"))
        self.assertFalse(N.is_expired(n, 1796126400))                   # 2026-12-01
        self.assertFalse(N.is_expired(n, 1796428800 - 1))               # 2026-12-04 23:59:59 UTC
        self.assertTrue(N.is_expired(n, 1796428800 + 86400 * 2))        # 2026-12-07
        m, = self.ok(note())
        self.assertFalse(N.is_expired(m, 4 * 10 ** 9))                   # no expiry: never


class Signatures(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)

    def verify(self, data, sig=None):
        return N.verify_notices(self.env.anchors, data, sig)

    PLAIN = note()
    WITH_ADDR = note("n2", text={"en": "The server moved: http://example.org/new", "es": "El servidor cambió"})
    ONION = note("n3", text={"en": "Try abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcd.onion"})

    def test_no_address_needs_no_signature(self):
        got = self.verify(doc(self.PLAIN))
        self.assertEqual([n.id for n in got.notices], ["n1"])
        self.assertIsNone(got.signer)

    def test_no_address_with_a_bad_signature_is_still_shown(self):
        got = self.verify(doc(self.PLAIN), b"\x00" * 64)
        self.assertEqual(len(got.notices), 1)

    def test_an_address_without_a_signature_is_refused_whole(self):
        for n in (self.WITH_ADDR, self.ONION):
            for sig in (None, b"", b"\x00" * 64, b"short"):
                with self.assertRaises(N.NoticesRefused):
                    self.verify(doc(n), sig)

    def test_an_address_signed_only_by_the_delegated_key_is_refused(self):
        data = doc(self.WITH_ADDR)
        for who in ("signing", "rogue", "rogue_root"):
            with self.assertRaises(N.NoticesRefused):
                self.verify(data, sign(self.env, who, data))

    def test_an_address_with_a_root_or_backup_root_signature_is_shown(self):
        data = doc(self.WITH_ADDR)
        got = self.verify(data, sign(self.env, "root", data))
        self.assertEqual((got.signer, len(got.notices)), ("root", 1))
        got = self.verify(data, sign(self.env, "backup", data))
        self.assertEqual(got.signer, "backup_root")

    def test_the_signature_must_cover_these_exact_bytes(self):
        data = doc(self.WITH_ADDR)
        sig = sign(self.env, "root", data)
        with self.assertRaises(N.NoticesRefused):
            self.verify(doc(self.WITH_ADDR, note(nid="n2")), sig)

    def test_one_notice_with_an_address_refuses_the_whole_file_without_a_signature(self):
        with self.assertRaises(N.NoticesRefused):
            self.verify(doc(self.PLAIN, self.WITH_ADDR))
        data = doc(self.PLAIN, self.WITH_ADDR)
        self.assertEqual(len(self.verify(data, sign(self.env, "root", data)).notices), 2)

    def test_the_refusal_is_a_plain_sentence_and_holds_no_key(self):
        try:
            self.verify(doc(self.WITH_ADDR))
        except N.NoticesRefused as e:
            self.assertNotIn("Traceback", str(e))
            self.assertTrue(str(e).endswith("."))
            self.assertNotIn(self.env.pub["root"], str(e))

    def test_it_is_the_same_routine_as_endpoints(self):
        import inspect
        self.assertIn("verify_root_signature", inspect.getsource(N))
        self.assertNotIn("VerifyKey", inspect.getsource(N))


class SeenField(unittest.TestCase):
    """State.json may carry "notices_seen" (a list of ids); nothing else treats it as anything but data."""

    def setUp(self):
        self.env = Env(self)
        self.lib, self.v1 = self.env.installed(version=1)

    def put(self, ids):
        st = state.load_state(self.lib)
        st[N.SEEN_KEY] = ids
        state.save_state(self.lib, st)

    def test_mark_seen_roundtrip_and_no_duplicates(self):
        self.assertEqual(N.seen_ids(self.lib), [])
        N.mark_seen(self.lib, "a")
        N.mark_seen(self.lib, "b")
        N.mark_seen(self.lib, "a")
        self.assertEqual(N.seen_ids(self.lib), ["a", "b"])
        self.assertEqual(state.load_state(self.lib)[N.SEEN_KEY], ["a", "b"])

    def test_the_list_is_capped_and_keeps_the_newest(self):
        for i in range(N.MAX_SEEN + 10):
            N.mark_seen(self.lib, "id%d" % i)
        ids = N.seen_ids(self.lib)
        self.assertEqual(len(ids), N.MAX_SEEN)
        self.assertEqual(ids[-1], "id%d" % (N.MAX_SEEN + 9))

    def test_garbage_in_the_field_reads_as_nothing_seen_and_never_raises(self):
        for junk in ("abc", 5, {"a": 1}, [1, 2], [None], ["ok", 3], ["../x"], ["x" * 500]):
            self.put(junk)
            state.load_state(self.lib)                                   # the loader accepts the file
            got = N.seen_ids(self.lib)
            self.assertTrue(all(isinstance(i, str) and N.valid_id(i) for i in got), junk)
        self.put("abc")
        N.mark_seen(self.lib, "fine")                                    # replaces the junk
        self.assertEqual(N.seen_ids(self.lib), ["fine"])

    def test_a_damaged_state_file_is_ignored_silently(self):
        write(state.meta_path(self.lib, "state.json"), b"{broken")
        self.assertEqual(N.seen_ids(self.lib), [])
        N.mark_seen(self.lib, "a")                                       # no exception, nothing written over the damage
        self.assertEqual(read(state.meta_path(self.lib, "state.json")), b"{broken")

    def test_a_state_without_the_field_is_the_old_state_and_loads(self):
        st = state.load_state(self.lib)
        self.assertNotIn(N.SEEN_KEY, st)
        self.assertEqual(N.seen_ids(self.lib), [])

    def test_import_keeps_it(self):
        N.mark_seen(self.lib, "a")
        v2 = self.env.build(version=2)
        self.env.do_import(self.lib, v2)
        self.assertEqual(state.load_state(self.lib)["version"], 2)
        self.assertEqual(N.seen_ids(self.lib), ["a"])

    def test_an_older_pack_keeps_it_too(self):
        v2 = self.env.build(version=2)
        self.env.do_import(self.lib, v2)
        N.mark_seen(self.lib, "a")
        r = self.env.do_import(self.lib, self.v1)
        self.assertFalse(r.adopted_manifest)
        self.assertEqual(N.seen_ids(self.lib), ["a"])

    def test_check_and_repair_keep_it(self):
        N.mark_seen(self.lib, "a")
        rep = verify_library(self.lib, self.env.anchors)
        self.assertTrue(rep.clean)
        os.remove(os.path.join(self.lib, "Books", "History", "ancient", "rome.txt"))
        rep = verify_library(self.lib, self.env.anchors)
        self.assertEqual(len(rep.missing), 1)
        repair_library(self.lib, rep)
        self.assertEqual(N.seen_ids(self.lib), ["a"])
        self.assertEqual(state.load_state(self.lib)["format"], 1)

    def test_remove_and_restore_keep_it(self):
        from libsync import library
        N.mark_seen(self.lib, "a")
        library.remove_files(self.lib, ["Books/History/ancient/rome.txt"])
        self.assertEqual(N.seen_ids(self.lib), ["a"])
        library.restore_files(self.lib, ["Books/History/ancient/rome.txt"])
        self.assertEqual(N.seen_ids(self.lib), ["a"])

    def test_the_crash_safe_journal_tolerates_it_at_every_step(self):
        N.mark_seen(self.lib, "a")
        v2 = self.env.build(version=2)
        steps = []
        ref = self.env.clone(self.lib)
        faults.set_hook(lambda label: steps.append(label))
        self.addCleanup(faults.set_hook, None)
        self.env.do_import(ref, v2)
        faults.set_hook(None)
        self.assertGreater(len(steps), 5)

        class Boom(Exception):
            pass
        for k in range(len(steps)):
            lib = self.env.clone(self.lib)
            n = [0]

            def hook(label, k=k, n=n):
                if n[0] == k:
                    n[0] += 1
                    raise Boom(label)
                n[0] += 1
            faults.set_hook(hook)
            try:
                self.env.do_import(lib, v2)
            except Boom:
                pass
            finally:
                faults.set_hook(None)
            importer.recover(lib)
            self.assertEqual(N.seen_ids(lib), ["a"], "step %d (%s)" % (k, steps[k]))
            self.env.do_import(lib, v2)                                  # and the retry completes
            self.assertEqual(N.seen_ids(lib), ["a"], "step %d (%s)" % (k, steps[k]))

    def test_a_client_that_does_not_know_the_field_loads_the_state(self):
        # The loader of the previous release is state.load_state as it stood: it checks the keys it knows and
        # ignores the rest. Prove it against a copy of its checks, not against our own reader.
        N.mark_seen(self.lib, "a")
        st = json.loads(read(state.meta_path(self.lib, "state.json")).decode("utf-8"))
        self.assertEqual(st[N.SEEN_KEY], ["a"])
        assert st["format"] == 1 and type(st["version"]) is int and type(st["delegation_serial"]) is int
        assert isinstance(st["have"], dict) and isinstance(st["removed"], list)
        self.assertEqual(set(st) - {"format", "version", "delegation_serial", "have", "removed"}, {N.SEEN_KEY})
        self.assertEqual(state.empty_state().keys(), {"format", "version", "delegation_serial", "have", "removed"})


class Publisher(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        e = self.env
        self.trust = e.path("trust.json")
        e.anchors.save(self.trust)
        self.out = e.path("notice-out")
        os.makedirs(self.out)

    def notice(self, *extra, **kw):
        args = ["notice", "--out", self.out, "--id", kw.get("id", "n1"), "--date", kw.get("date", DATE),
                "--title-en", kw.get("title_en", "New bridges"), "--text-en", kw.get("text_en", "New bridges are out."),
                "--title-es", kw.get("title_es", "Puentes nuevos"), "--text-es", kw.get("text_es", "Hay puentes.")]
        return run(*(args + list(extra)))

    def path(self, name):
        return os.path.join(self.out, name)

    def load(self):
        return N.parse_notices(read(self.path("notices.json")))

    def test_create_without_an_address_needs_no_key_and_writes_no_signature(self):
        code, out, err = self.notice()
        self.assertEqual(code, 0, err)
        self.assertEqual([n.id for n in self.load()], ["n1"])
        self.assertFalse(os.path.exists(self.path("notices.json.sig")))
        self.assertIn("System", out)

    def test_an_address_without_a_root_key_writes_nothing(self):
        code, out, err = run("notice", "--out", self.out, "--id", "a1", "--date", DATE, "--title-en", "Moved",
                             "--text-en", "The server moved to www.example.org")
        self.assertEqual(code, 1)
        self.assertIn("root", err.lower())
        self.assertEqual(os.listdir(self.out), [])

    def test_an_address_signed_with_the_signing_key_is_refused_and_writes_nothing(self):
        e = self.env
        code, _, err = run("notice", "--out", self.out, "--id", "a1", "--date", DATE, "--title-en", "Moved",
                           "--text-en", "The server moved to www.example.org", "--root-key", e.key["signing"],
                           "--trust", self.trust)
        self.assertEqual(code, 1)
        self.assertEqual(os.listdir(self.out), [])

    def test_an_address_with_the_root_or_backup_key_writes_a_signature_clients_accept(self):
        for who in ("root", "backup"):
            os.makedirs(self.out, exist_ok=True)
            for f in os.listdir(self.out):
                os.remove(self.path(f))
            code, out, err = run("notice", "--out", self.out, "--id", "a1", "--date", DATE, "--title-en", "Moved",
                                 "--text-en", "The server moved to www.example.org", "--root-key", self.env.key[who],
                                 "--trust", self.trust)
            self.assertEqual(code, 0, err)
            got = N.verify_notices(self.env.anchors, read(self.path("notices.json")), read(self.path("notices.json.sig")))
            self.assertEqual(got.signer, "root" if who == "root" else "backup_root")
            self.assertNotIn(self.env.pub[who], out + err)
            self.assertEqual(len(read(self.path("notices.json.sig"))), 64)

    def test_editing_replaces_the_same_id_adds_others_and_removes(self):
        self.assertEqual(self.notice(id="a")[0], 0)
        self.assertEqual(self.notice(id="b", title_en="Second")[0], 0)
        self.assertEqual([n.id for n in self.load()], ["a", "b"])
        self.assertEqual(self.notice(id="a", title_en="Changed")[0], 0)
        got = {n.id: n for n in self.load()}
        self.assertEqual(got["a"].text_for("en")[0], "Changed")
        self.assertEqual(len(got), 2)
        self.assertEqual(run("notice", "--out", self.out, "--remove", "a")[0], 0)
        self.assertEqual([n.id for n in self.load()], ["b"])
        self.assertEqual(run("notice", "--out", self.out, "--remove", "zzz")[0], 1)

    def test_removing_the_address_notice_drops_the_stale_signature(self):
        r = ["--root-key", self.env.key["root"], "--trust", self.trust]
        self.assertEqual(run("notice", "--out", self.out, "--id", "x", "--date", DATE, "--title-en", "t",
                             "--text-en", "see www.example.org", *r)[0], 0)
        self.assertTrue(os.path.exists(self.path("notices.json.sig")))
        self.assertEqual(run("notice", "--out", self.out, "--remove", "x")[0], 0)
        self.assertFalse(os.path.exists(self.path("notices.json.sig")))
        self.assertEqual(self.load(), [])

    def test_editing_a_file_with_an_address_needs_the_key_again(self):
        r = ["--root-key", self.env.key["root"], "--trust", self.trust]
        self.assertEqual(run("notice", "--out", self.out, "--id", "x", "--date", DATE, "--title-en", "t",
                             "--text-en", "see www.example.org", *r)[0], 0)
        before = read(self.path("notices.json"))
        code, _, err = self.notice(id="y")                                   # no key: the file would still hold the address
        self.assertEqual(code, 1)
        self.assertEqual(read(self.path("notices.json")), before)
        self.assertEqual(self.notice(*r, id="y")[0], 0)
        self.assertEqual(len(N.verify_notices(self.env.anchors, read(self.path("notices.json")),
                                              read(self.path("notices.json.sig"))).notices), 2)

    def test_bad_input_is_refused_with_a_sentence_and_writes_nothing(self):
        for kw in ({"text_en": "<b>x</b>"}, {"date": "tomorrow"}, {"id": "bad id"}, {"text_en": "x" * 3000},
                   {"title_en": ""}):
            code, _, err = self.notice(**kw)
            self.assertEqual(code, 1, kw)
            self.assertNotIn("Traceback", err)
            self.assertEqual(os.listdir(self.out), [], kw)

    def test_one_language_is_accepted(self):
        code, _, err = run("notice", "--out", self.out, "--id", "a", "--date", DATE, "--title-en", "t",
                           "--text-en", "only english")
        self.assertEqual(code, 0, err)

    def test_the_leak_scan_refuses_a_forbidden_name_and_this_machine_names(self):
        code, _, err = self.notice("--forbid", "bridges")
        self.assertEqual(code, 1)
        self.assertEqual(os.listdir(self.out), [])
        ident = release.default_identifiers()
        if ident:
            code, _, err = self.notice(text_en="written by %s" % ident[0])
            self.assertEqual(code, 1)
            self.assertEqual(os.listdir(self.out), [])

    def test_the_published_file_is_what_the_client_parses(self):
        self.assertEqual(self.notice("--expires", "2027-02-01")[0], 0)
        n, = self.load()
        self.assertEqual(n.expires, "2027-02-01")
        self.assertEqual(read(self.path("notices.json")), canonical(json.loads(read(self.path("notices.json")))))


class ReleaseHook(unittest.TestCase):
    """Release.release checks System/notices.json the way a client would, before anything is pushed."""

    def setUp(self):
        self.env = Env(self)
        self.src = self.env.source()
        self.sysdir = os.path.join(self.src, SYSTEM)

    def go(self, forbid=()):
        out = self.env.uniq("rel")
        return release.release(self.env.spec(1), self.src, self.env.key["signing"], self.env.deleg,
                               self.env.anchors, out, now=NOW, forbid=list(forbid))

    def put(self, data, sig=None):
        write(os.path.join(self.sysdir, "notices.json"), data)
        if sig is not None:
            write(os.path.join(self.sysdir, "notices.json.sig"), sig)

    def test_no_notice_is_fine(self):
        self.assertGreater(self.go().files, 5)

    def test_a_notice_without_an_address_passes_alone(self):
        self.put(doc(note()))
        self.go()

    def test_an_address_without_a_signature_stops_the_release(self):
        self.put(doc(note(text={"en": "go to www.example.org"})))
        with self.assertRaises(LibsyncError) as cm:
            self.go()
        self.assertIn("root", str(cm.exception).lower())

    def test_an_address_signed_by_the_delegated_key_stops_the_release(self):
        data = doc(note(text={"en": "go to www.example.org"}))
        self.put(data, sign(self.env, "signing", data))
        with self.assertRaises(LibsyncError):
            self.go()

    def test_an_address_signed_by_the_root_passes(self):
        data = doc(note(text={"en": "go to www.example.org"}))
        self.put(data, sign(self.env, "root", data))
        self.go()

    def test_a_malformed_notice_stops_the_release(self):
        self.put(doc(note(text={"en": "<b>x</b>"})))
        with self.assertRaises(LibsyncError):
            self.go()

    def test_a_signature_without_a_notice_stops_the_release(self):
        write(os.path.join(self.sysdir, "notices.json.sig"), b"\x00" * 64)
        with self.assertRaises(LibsyncError):
            self.go()

    def test_the_leak_scan_covers_the_notice(self):
        self.put(doc(note(text={"en": "from secretname with love"})))
        with self.assertRaises(LibsyncError) as cm:
            self.go(forbid=["secretname"])
        self.assertIn("name", str(cm.exception))


class OlderPacks(unittest.TestCase):
    """An older pack never brings back an old notice: the importer keeps the newer local manifest, so the notice
    file of the library only ever moves forward."""

    def test_an_older_pack_does_not_replace_the_notice_file(self):
        env = Env(self)
        src = env.source()
        sysdir = os.path.join(src, SYSTEM)
        write(os.path.join(sysdir, "notices.json"), doc(note("old", date="2026-01-01")))
        v1 = env.build(source=src, version=1)
        write(os.path.join(sysdir, "notices.json"), doc(note("new", date="2026-06-01")))
        v2 = env.build(source=src, version=2)
        lib = env.lib()
        env.do_import(lib, v2)
        path = os.path.join(lib, "System", "notices.json")
        self.assertEqual([n.id for n in N.parse_notices(read(path))], ["new"])
        r = env.do_import(lib, v1)
        self.assertFalse(r.adopted_manifest)
        self.assertEqual([n.id for n in N.parse_notices(read(path))], ["new"])
        self.assertEqual(state.load_state(lib)["version"], 2)

    def test_a_pack_for_an_empty_library_brings_its_notice(self):
        env = Env(self)
        src = env.source()
        write(os.path.join(src, SYSTEM, "notices.json"), doc(note("first")))
        lib = env.lib()
        env.do_import(lib, env.build(source=src, version=1))
        self.assertEqual([n.id for n in N.parse_notices(read(os.path.join(lib, "System", "notices.json")))], ["first"])


if __name__ == "__main__":
    unittest.main()
