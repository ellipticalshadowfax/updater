import os
import shutil
import subprocess
import tempfile
import unittest

from tests.helpers import Env, content_files, write
from libsync import library
from libsync.errors import LibsyncError
from fetch import bridges, torrc, tor
from fetch.errors import AllTransportsFailed, BootstrapTimeout, Cancelled, TorError

SNOW = "snowflake 192.0.2.3:80 2B280B23E1107BB62ABFC40DDCC8824814F80A72 url=https://example.invalid/ ice=stun:stun.example.invalid:3478"
OBFS = "obfs4 192.0.2.5:443 0123456789ABCDEF0123456789ABCDEF01234567 cert=AAAA iat-mode=0"
WEBT = "webtunnel [2001:db8::1]:443 0123456789ABCDEF0123456789ABCDEF01234567 url=https://example.invalid/x ver=0.0.1"
BRIDGES = {"snowflake": [SNOW], "obfs4": [OBFS], "webtunnel": [WEBT]}
PTS = {"snowflake": "/pt/snowflake-client", "obfs4": "/pt/lyrebird", "webtunnel": "/pt/lyrebird"}


class Torrc(unittest.TestCase):
    def test_direct(self):
        t = torrc.build_torrc("/d/tor", 9150, 9151, owning_pid=42, client_auth_dir="/d/auth")
        for line in ('DataDirectory "/d/tor"', "ClientOnly 1", "SocksPort 127.0.0.1:9150", "ControlPort 127.0.0.1:9151",
                     "CookieAuthentication 1", 'ClientOnionAuthDir "/d/auth"', "__OwningControllerProcess 42"):
            self.assertIn(line, t.splitlines())
        self.assertNotIn("UseBridges", t)
        self.assertNotIn("Log ", t)

    def test_bridges_group_shared_binary(self):
        t = torrc.build_torrc("/d", 1, 2, "obfs4", [OBFS], PTS)
        self.assertIn('ClientTransportPlugin obfs4,webtunnel exec "/pt/lyrebird"', t.splitlines())
        self.assertIn("UseBridges 1", t.splitlines())
        self.assertIn("Bridge " + OBFS, t.splitlines())
        t = torrc.build_torrc("/d", 1, 2, "snowflake", [SNOW], PTS)
        self.assertIn('ClientTransportPlugin snowflake exec "/pt/snowflake-client"', t.splitlines())

    def test_windows_paths_are_escaped(self):
        t = torrc.build_torrc("E:\\My Drive\\tor", 1, 2)
        self.assertIn('DataDirectory "E:\\\\My Drive\\\\tor"', t)

    def test_injection_and_bad_input_rejected(self):
        with self.assertRaises(TorError):
            torrc.build_torrc("/d\nSocksPort 1", 1, 2)
        with self.assertRaises(TorError):
            torrc.build_torrc("/d", 1, 2, "obfs4", [OBFS + "\nExitRelay 1"], PTS)
        with self.assertRaises(TorError):
            torrc.build_torrc("/d", 1, 2, "obfs4", [SNOW], PTS)              # wrong transport for the line
        with self.assertRaises(TorError):
            torrc.build_torrc("/d", 1, 2, "obfs4", [], PTS)                  # no bridges
        with self.assertRaises(TorError):
            torrc.build_torrc("/d", 1, 2, "obfs4", [OBFS], {})               # no binary
        with self.assertRaises(TorError):
            torrc.build_torrc("/d", 1, 2, "meek")
        with self.assertRaises(TorError):
            torrc.build_torrc("/d", 0, 2)


class FakeProc(object):
    def __init__(self, dies=False):
        self.dead, self.calls, self.hang = dies, [], False

    def poll(self):
        return 1 if self.dead else None

    def wait(self, timeout=None):
        self.calls.append("wait")
        if self.hang and "terminate" not in self.calls:
            raise subprocess.TimeoutExpired("tor", timeout)
        return 0

    def terminate(self):
        self.calls.append("terminate")

    def kill(self):
        self.calls.append("kill")


class FakeController(object):
    def __init__(self, phases):
        self.phases, self.signals, self.closed = list(phases), [], False

    def get_info(self, key):
        assert key == "status/bootstrap-phase"
        p = self.phases.pop(0) if len(self.phases) > 1 else self.phases[0]
        return 'NOTICE BOOTSTRAP PROGRESS=%d TAG=x SUMMARY="s"' % p

    def signal(self, s):
        self.signals.append(s)

    def close(self):
        self.closed = True


class World(object):
    """Scripted behaviour per transport; records every spawn."""

    def __init__(self, test, script):
        self.script, self.spawned, self.controllers, self.procs, self.torrcs = script, [], [], [], []
        self.now = 0.0
        self.tmp = tempfile.mkdtemp()
        test.addCleanup(shutil.rmtree, self.tmp, True)
        self.data = os.path.join(self.tmp, "tor-data")
        self.pending = None

    def clock(self):
        return self.now

    def sleep(self, s):
        self.now += s

    def spawn(self, argv, **kw):
        with open(argv[2]) as f:
            text = f.read()
        self.torrcs.append(text)
        transport = "direct"
        for t in ("snowflake", "obfs4", "webtunnel"):
            if "ClientTransportPlugin" in text and "Bridge %s " % t in text:
                transport = t
        self.spawned.append((argv, kw, transport))
        behaviour = self.script[transport]
        p = FakeProc(dies=(behaviour == "dies"))
        self.procs.append(p)
        self.pending = behaviour
        return p

    def controller(self, port):
        if self.pending == "refuse_once":
            self.pending = "refuse_done"
            raise OSError("not listening")
        if self.pending in ("dies", "stuck"):
            c = FakeController([5] if self.pending == "stuck" else [0])
        else:
            c = FakeController([0, 10, 10, 50, 100])
        self.controllers.append(c)
        return c

    def mgr(self, **kw):
        kw.setdefault("pt_paths", PTS)
        return tor.TorManager("/bin/tor", self.data, spawn=self.spawn, controller_factory=self.controller,
                              free_port=iter(range(30000, 30100)).__next__, clock=self.clock, sleep=self.sleep,
                              poll_interval=1, **kw)


class Manager(unittest.TestCase):
    def test_direct_bootstraps_and_reports_progress(self):
        w = World(self, {"direct": "ok"})
        seen = []
        m = w.mgr()
        self.assertEqual(m.start_with_fallback(BRIDGES, progress=lambda *a: seen.append(a)), "direct")
        self.assertEqual([s[1] for s in seen if s[2] == "bootstrapping"], [0, 10, 50, 100])
        self.assertEqual(seen[-1], ("direct", 100, "connected"))
        self.assertEqual(len(w.spawned), 1)
        argv = w.spawned[0][0]
        self.assertEqual(argv[:2], ["/bin/tor", "-f"])
        self.assertTrue(os.path.exists(argv[2]))
        self.assertEqual(m.socks_address, ("127.0.0.1", 30000))
        m.stop()

    def test_fallback_order_and_timeouts(self):
        w = World(self, {"direct": "stuck", "snowflake": "stuck", "obfs4": "ok", "webtunnel": "ok"})
        seen = []
        m = w.mgr()
        got = m.start_with_fallback(BRIDGES, timeouts={"direct": 10, "snowflake": 20}, progress=lambda *a: seen.append(a))
        self.assertEqual(got, "obfs4")
        self.assertEqual([s[2] for s in w.spawned], ["direct", "snowflake", "obfs4"])
        self.assertEqual([t for t, _p, st in seen if st == "failed"], ["direct", "snowflake"])
        self.assertTrue(all(c.closed and c.signals == ["HALT"] for c in w.controllers[:2]))   # failed attempts cleaned up
        self.assertGreaterEqual(w.now, 30)                                                     # timeouts really elapsed
        self.assertIn("Bridge " + OBFS, w.torrcs[-1])
        m.stop()

    def test_webtunnel_last(self):
        w = World(self, {"direct": "dies", "snowflake": "dies", "obfs4": "dies", "webtunnel": "ok"})
        self.assertEqual(w.mgr().start_with_fallback(BRIDGES), "webtunnel")
        self.assertEqual([s[2] for s in w.spawned], ["direct", "snowflake", "obfs4", "webtunnel"])

    def test_transports_without_bridges_or_binary_are_skipped(self):
        w = World(self, {"direct": "stuck", "webtunnel": "ok"})
        seen = []
        m = w.mgr(pt_paths={"snowflake": "/pt/s", "webtunnel": "/pt/lyrebird"})
        got = m.start_with_fallback({"snowflake": [], "obfs4": [OBFS], "webtunnel": [WEBT]}, progress=lambda *a: seen.append(a))
        self.assertEqual(got, "webtunnel")
        self.assertEqual([s[2] for s in w.spawned], ["direct", "webtunnel"])
        self.assertEqual([t for t, _p, st in seen if st == "skipped"], ["snowflake", "obfs4"])

    def test_all_fail(self):
        w = World(self, {"direct": "stuck", "snowflake": "dies", "obfs4": "stuck", "webtunnel": "stuck"})
        with self.assertRaises(AllTransportsFailed) as cm:
            w.mgr().start_with_fallback(BRIDGES, timeouts={"direct": 3, "obfs4": 3, "webtunnel": 3})
        self.assertEqual([r[0] for r in cm.exception.reasons], ["direct", "snowflake", "obfs4", "webtunnel"])
        self.assertTrue(all(p.calls for p in w.procs))             # everything was shut down

    def test_controller_not_ready_is_retried(self):
        w = World(self, {"direct": "refuse_once"})
        self.assertEqual(w.mgr().start("direct", timeout=10), "direct")

    def test_timeout_raises_and_stops(self):
        w = World(self, {"direct": "stuck"})
        m = w.mgr()
        with self.assertRaises(BootstrapTimeout):
            m.start("direct", timeout=5)
        self.assertIsNone(m.proc)
        self.assertEqual(w.controllers[0].signals, ["HALT"])

    def test_cancel(self):
        w = World(self, {"direct": "stuck"})
        with self.assertRaises(Cancelled):
            w.mgr().start_with_fallback(BRIDGES, cancel=lambda: True)
        self.assertEqual(len(w.spawned), 1)
        self.assertTrue(w.procs[0].calls)

    def test_stop_is_clean_and_idempotent_and_escalates(self):
        w = World(self, {"direct": "ok"})
        m = w.mgr()
        m.start("direct")
        w.procs[0].hang = True
        m.stop()
        m.stop()
        self.assertEqual(w.procs[0].calls, ["wait", "terminate", "wait"])      # polite wait, then terminate
        self.assertEqual(w.controllers[0].signals, ["HALT"])
        self.assertTrue(w.controllers[0].closed)

    def test_context_manager_stops(self):
        w = World(self, {"direct": "ok"})
        with w.mgr() as m:
            m.start("direct")
        self.assertTrue(w.controllers[0].closed)

    def test_spawn_failure(self):
        m = tor.TorManager("/nope", os.path.join(tempfile.mkdtemp(), "d"), spawn=lambda *a, **k: (_ for _ in ()).throw(OSError("x")))
        self.addCleanup(shutil.rmtree, os.path.dirname(m.data_dir), True)
        with self.assertRaises(TorError):
            m.start()

    def test_missing_stem_is_a_clear_error(self):
        import sys
        saved = sys.modules.get("stem.control")
        sys.modules["stem.control"] = None            # makes `from stem.control import Controller` raise ImportError
        try:
            with self.assertRaises(TorError):
                tor.stem_controller(1)
        finally:
            if saved is None:
                del sys.modules["stem.control"]
            else:
                sys.modules["stem.control"] = saved

    def test_parse_progress(self):
        self.assertEqual(tor.parse_progress('NOTICE BOOTSTRAP PROGRESS=85 TAG=x'), 85)
        self.assertIsNone(tor.parse_progress("garbage"))


class FakeSubprocess(object):
    DEVNULL = -3
    CREATE_NO_WINDOW = 0x08000000
    STARTF_USESHOWWINDOW = 1
    SW_HIDE = 0

    class STARTUPINFO(object):
        def __init__(self):
            self.dwFlags, self.wShowWindow = 0, None


class Hidden(unittest.TestCase):
    def test_windows_child_has_no_console_window(self):
        kw = tor.hidden_popen_kwargs(True, FakeSubprocess)
        self.assertTrue(kw["creationflags"] & 0x08000000)
        self.assertEqual((kw["startupinfo"].dwFlags & 1, kw["startupinfo"].wShowWindow), (1, 0))
        self.assertEqual((kw["stdin"], kw["stdout"], kw["stderr"]), (-3, -3, -3))

    def test_posix_child(self):
        kw = tor.hidden_popen_kwargs(False, FakeSubprocess)
        self.assertNotIn("creationflags", kw)
        self.assertNotIn("startupinfo", kw)

    def test_manager_passes_the_kwargs_to_spawn(self):
        w = World(self, {"direct": "ok"})
        m = w.mgr(windows=True)
        m.start("direct")
        kw = w.spawned[0][1]
        self.assertTrue(kw["creationflags"] & 0x08000000)
        m.stop()


class Bridges(unittest.TestCase):
    def test_parse(self):
        import json
        data = json.dumps(dict(BRIDGES, format=1)).encode()
        self.assertEqual(bridges.parse_bridges(data), BRIDGES)
        self.assertEqual(bridges.parse_bridges(b'{"format":1}'), {"snowflake": [], "obfs4": [], "webtunnel": []})

    def test_rejects_bad_files(self):
        import json
        bad = [b"nope", b"[]", b'{"format":2}', json.dumps({"format": 1, "obfs4": [SNOW]}).encode(),
               json.dumps({"format": 1, "obfs4": [OBFS + "\nUseBridges 0"]}).encode(),
               json.dumps({"format": 1, "obfs4": "x"}).encode(),
               json.dumps({"format": 1, "obfs4": [OBFS] * 21}).encode(),
               json.dumps({"format": 1, "obfs4": [5]}).encode()]
        for b in bad:
            with self.assertRaises(LibsyncError):
                bridges.parse_bridges(b)

    def test_merge_prefers_updated_per_transport(self):
        m = bridges.merge({"snowflake": ["snowflake a"], "obfs4": ["obfs4 b"]}, {"obfs4": ["obfs4 c"], "snowflake": []})
        self.assertEqual(m, {"snowflake": ["snowflake a"], "obfs4": ["obfs4 c"], "webtunnel": []})

    def _library_with_bridges(self, content):
        env = Env(self)
        src = env.source()
        write(os.path.join(src, "placeholder-system", "bridges.json"), content)
        spec = env.spec()
        spec["collections"]["placeholder-system"] = {"title": {"en": "System"}, "type": "books", "lang": "en",
                                                     "dest": "System", "atomic": False, "version": 1}
        pack = env.build(source=src, spec=spec)
        lib = env.lib()
        env.do_import(lib, pack)
        return lib

    def test_loaded_from_the_imported_signed_file(self):
        import json
        lib = self._library_with_bridges(json.dumps(dict(BRIDGES, format=1)))
        self.assertEqual(bridges.load_from_library(lib), BRIDGES)
        write(os.path.join(lib, "System", "bridges.json"), json.dumps(dict(BRIDGES, format=1, obfs4=[])))   # hash no longer matches
        self.assertEqual(bridges.load_from_library(lib), {})

    def test_missing_list_is_empty(self):
        self.assertEqual(bridges.load_from_library(Env(self).lib()), {})


if __name__ == "__main__":
    unittest.main()
