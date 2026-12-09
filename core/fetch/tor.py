"""Tor process manager: spawn a hidden tor, watch bootstrap through stem, fall back across transports.

Each attempt writes a fresh torrc and starts a fresh tor (simple and robust; the DataDirectory on the
drive keeps the consensus cache so retries are fast). Order: direct -> snowflake -> obfs4 -> webtunnel.

Injection points for tests: spawn (default subprocess.Popen), controller_factory (default: stem, imported
lazily), free_port, clock, sleep.
"""
import os
import re
import socket
import subprocess
import time

from . import torrc as torrc_mod
from .bridges import TRANSPORTS
from .errors import AllTransportsFailed, BootstrapTimeout, Cancelled, TorError

DEFAULT_ORDER = ("direct",) + TRANSPORTS
DEFAULT_TIMEOUTS = {"direct": 60, "snowflake": 120, "obfs4": 90, "webtunnel": 90}
_PROGRESS = re.compile(r"\bPROGRESS=(\d+)")


def hidden_popen_kwargs(windows=None, sp=subprocess):
    """Popen kwargs so the child has no console window on Windows and no stdio pipes to fill up."""
    kw = {"stdin": sp.DEVNULL, "stdout": sp.DEVNULL, "stderr": sp.DEVNULL, "close_fds": True}
    if windows is None:
        windows = os.name == "nt"
    if windows:
        kw["creationflags"] = getattr(sp, "CREATE_NO_WINDOW", 0x08000000)
        if hasattr(sp, "STARTUPINFO"):
            si = sp.STARTUPINFO()
            si.dwFlags |= getattr(sp, "STARTF_USESHOWWINDOW", 1)
            si.wShowWindow = getattr(sp, "SW_HIDE", 0)
            kw["startupinfo"] = si
    return kw


def default_free_port():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def stem_controller(port):
    try:
        from stem.control import Controller
    except ImportError:
        raise TorError("The Tor controller library (stem) is missing.")
    c = Controller.from_port(address="127.0.0.1", port=port)
    try:
        c.authenticate()
    except Exception:
        c.close()
        raise
    return c


def parse_progress(info):
    m = _PROGRESS.search(info or "")
    return int(m.group(1)) if m else None


class TorManager(object):
    def __init__(self, tor_path, data_dir, pt_paths=None, client_auth_dir=None, spawn=None,
                 controller_factory=None, free_port=default_free_port, clock=time.monotonic,
                 sleep=time.sleep, poll_interval=0.5, windows=None):
        self.tor_path, self.data_dir = tor_path, data_dir
        self.pt_paths, self.client_auth_dir = pt_paths or {}, client_auth_dir
        self.spawn = spawn or subprocess.Popen
        self.controller_factory = controller_factory or stem_controller
        self.free_port, self.clock, self.sleep = free_port, clock, sleep
        self.poll_interval, self.windows = poll_interval, windows
        self.proc = self.controller = None
        self.socks_port = self.transport = None
        self._last_newnym = None

    @property
    def socks_address(self):
        return ("127.0.0.1", self.socks_port)

    def _write_torrc(self, transport, lines):
        os.makedirs(self.data_dir, exist_ok=True)
        try:
            os.chmod(self.data_dir, 0o700)               # tor insists on this on POSIX
        except OSError:
            pass
        self.socks_port, control = self.free_port(), self.free_port()
        text = torrc_mod.build_torrc(self.data_dir, self.socks_port, control, transport, lines,
                                     self.pt_paths, self.client_auth_dir, os.getpid())
        path = os.path.join(self.data_dir, "torrc")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path, control

    def start(self, transport="direct", bridge_lines=(), timeout=60, progress=None, cancel=None):
        """Start tor and wait for bootstrap 100%. Raises TorError/BootstrapTimeout (tor is stopped then)."""
        self.stop()
        rc, control = self._write_torrc(transport, bridge_lines)
        report = progress or (lambda t, pct, state: None)
        report(transport, 0, "starting")
        try:
            kw = hidden_popen_kwargs(self.windows)
            if os.name != "nt":                      # a Tor bundle's own libraries (libevent, openssl) sit beside tor
                env = dict(os.environ)
                if "LD_LIBRARY_PATH_ORIG" in env:    # PyInstaller: the user's own value, not the frozen app's libs
                    env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
                here = os.path.dirname(os.path.abspath(self.tor_path))
                env["LD_LIBRARY_PATH"] = here + (os.pathsep + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
                kw["env"] = env
            self.proc = self.spawn([self.tor_path, "-f", rc], **kw)
        except OSError as e:
            raise TorError("Could not start Tor: %s" % e)
        deadline, last = self.clock() + timeout, -1
        try:
            while True:
                if cancel and cancel():
                    raise Cancelled()
                if self.proc.poll() is not None:
                    raise TorError("Tor stopped unexpectedly.")
                if self.controller is None:
                    try:
                        self.controller = self.controller_factory(control)
                    except TorError:
                        raise
                    except Exception:
                        self.controller = None            # not listening yet
                if self.controller is not None:
                    try:
                        pct = parse_progress(self.controller.get_info("status/bootstrap-phase"))
                    except Exception:
                        pct = None
                    if pct is not None and pct != last:
                        last = pct
                        report(transport, pct, "bootstrapping")
                    if pct == 100:
                        self.transport = transport
                        report(transport, 100, "connected")
                        return transport
                if self.clock() >= deadline:
                    raise BootstrapTimeout("Tor did not finish connecting (%s) in time." % transport)
                self.sleep(self.poll_interval)
        except BaseException:
            self.stop()
            raise

    def start_with_fallback(self, bridges=None, order=DEFAULT_ORDER, timeouts=None, progress=None, cancel=None):
        """Try each transport in order; return the one that connected. `bridges` as from bridges.merge."""
        tmo = dict(DEFAULT_TIMEOUTS)
        tmo.update(timeouts or {})
        report = progress or (lambda t, pct, state: None)
        failed = []
        for t in order:
            lines = (bridges or {}).get(t, [])
            if t != "direct" and not (self.pt_paths.get(t) and lines):
                report(t, 0, "skipped")
                failed.append((t, "not available"))
                continue
            try:
                return self.start(t, lines, tmo[t], progress, cancel)
            except Cancelled:
                raise
            except TorError as e:
                report(t, 0, "failed")
                failed.append((t, str(e)))
        raise AllTransportsFailed(failed)

    def newnym(self, min_interval=10.0):
        """Ask Tor for fresh circuits (the NEWNYM signal). Used only by the download recovery rule, never on a
        schedule. Tor ignores it when sent more than about once in ten seconds, so a second call inside
        `min_interval` does nothing. Returns True if the signal was sent."""
        c = self.controller
        if c is None:
            return False
        now = self.clock()
        if self._last_newnym is not None and now - self._last_newnym < min_interval:
            return False
        try:
            c.signal("NEWNYM")
        except Exception:
            return False
        self._last_newnym = now
        return True

    def stop(self):
        c, p = self.controller, self.proc
        self.controller = self.proc = self.transport = None
        if c is not None:
            try:
                c.signal("HALT")
            except Exception:
                pass
            try:
                c.close()
            except Exception:
                pass
        if p is not None:
            try:
                p.wait(timeout=5)
            except Exception:
                try:
                    p.terminate()
                    p.wait(timeout=5)
                except Exception:
                    try:
                        p.kill()
                    except Exception:
                        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop()
