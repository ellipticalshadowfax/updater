"""Test doubles: a TLS mirror (throwaway self-signed certificate made at test time with the openssl
command-line tool, never committed), a SOCKS proxy that routes by host name, and publisher helpers that put a
root-signed endpoints file into a library the way a release does. Local fakes only; no real host is contacted."""
import os
import shutil
import socket
import ssl
import struct
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from nacl.signing import SigningKey

from tests.helpers import NOW, SYSTEM, read, write
from libsync.util import canonical
from .servers import FakeOnion, FakeSocks

OPENSSL = shutil.which("openssl") or ("/usr/bin/openssl" if os.path.exists("/usr/bin/openssl") else None)
FAKE_KEY_BODY = "A" * 52                       # an obviously fake client key (valid base32 shape, no real key)
MIRROR = "mirror.example.org"


def onion(n):
    """A well-formed but made-up onion address: 56 times one letter."""
    return chr(ord("a") + n) * 56 + ".onion"


def auth_line(host, body=FAKE_KEY_BODY):
    return "%s:descriptor:x25519:%s" % (host[:-len(".onion")], body)


def doc(serial=1, expires=NOW + 100 * 86400, endpoints=None, **extra):
    d = {"format": 1, "serial": serial, "expires": expires,
         "endpoints": endpoints if endpoints is not None else [{"kind": "onion", "host": onion(0)}]}
    d.update(extra)
    return d


def sign(env, signer, data):
    return SigningKey(read(env.key[signer])).sign(data).signature


def need_openssl(test):
    if not OPENSSL:
        raise unittest.SkipTest("the openssl command-line tool is not installed, so no throwaway certificate "
                                "can be made for the TLS tests")


def make_cert(directory, host=MIRROR):
    """(certfile, keyfile): a self-signed EC certificate for `host`, valid one day, in `directory`."""
    cert, key = os.path.join(directory, "mirror.crt"), os.path.join(directory, "mirror.key")
    subprocess.check_call([OPENSSL, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                           "-nodes", "-keyout", key, "-out", cert, "-days", "1", "-subj", "/CN=" + host,
                           "-addext", "subjectAltName=DNS:" + host],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return cert, key


class TlsMirror(FakeOnion):
    """FakeOnion over HTTPS."""

    def __init__(self, test, root, certfile, keyfile):
        self.root, self.overrides, self.cut, self.no_range, self.missing = root, {}, {}, False, set()
        self.requests, self.lock = [], threading.Lock()
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                with outer.lock:
                    outer.requests.append((self.path, dict((k.lower(), v) for k, v in self.headers.items())))
                outer.handle(self)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(certfile, keyfile)
        self.httpd.socket = ctx.wrap_socket(self.httpd.socket, server_side=True)
        self.port = self.httpd.server_address[1]
        t = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01})
        t.daemon = True
        t.start()
        test.addCleanup(self.close)


class RoutedSocks(FakeSocks):
    """A fake Tor SOCKS5 proxy that relays by requested host name: routes {host: local port}. A host in `down`
    (or not routed) is refused with SOCKS reply 4. `connects` lists (host, port) in request order."""

    def __init__(self, test, routes, down=()):
        self.routes, self.down = dict(routes), set(down)
        FakeSocks.__init__(self, test, 0)

    def serve(self, c):
        up = None
        try:
            ver, n = self.rd(c, 2)
            self.rd(c, n)
            c.sendall(b"\x05\x00")
            ver, cmd, _, atyp = self.rd(c, 4)
            assert atyp == 3
            host = self.rd(c, self.rd(c, 1)[0]).decode()
            port = struct.unpack(">H", self.rd(c, 2))[0]
            self.connects.append((host, port))
            if host in self.down or host not in self.routes:
                c.sendall(bytes([5, 4, 0, 1]) + b"\0" * 6)
                return
            up = socket.create_connection(("127.0.0.1", self.routes[host]))
            for sock in (c, up):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            c.sendall(b"\x05\x00\x00\x01" + b"\0" * 6)

            def pump(a, b):
                try:
                    while True:
                        d = a.recv(65536)
                        if not d:
                            break
                        b.sendall(d)
                except OSError:
                    pass
                finally:
                    for s in (a, b):
                        try:
                            s.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass
            t = threading.Thread(target=pump, args=(up, c))
            t.daemon = True
            t.start()
            pump(c, up)
        except (EOFError, OSError, AssertionError):
            pass
        finally:
            c.close()
            if up is not None:
                up.close()


class Publisher(object):
    """Puts System/endpoints.json (+ .sig) into a library through a real signed pack and import."""

    def __init__(self, env, lib):
        self.env, self.lib, self.version = env, lib, 0
        self.src = env.source()
        self.sysdir = os.path.join(self.src, SYSTEM)

    def publish(self, data, sig, name="endpoints.json"):
        self.version += 1
        if data is not None:
            write(os.path.join(self.sysdir, name), data)
        if sig is not None:
            write(os.path.join(self.sysdir, name + ".sig"), sig)
        pack = self.env.build(source=self.src, version=self.version)
        self.env.do_import(self.lib, pack)
        return pack

    def signed(self, serial=1, signer="root", endpoints=None, expires=None, **extra):
        d = doc(serial, NOW + 100 * 86400 if expires is None else expires, endpoints, **extra)
        data = canonical(d)
        return self.publish(data, sign(self.env, signer, data))
