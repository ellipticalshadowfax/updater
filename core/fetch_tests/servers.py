"""Test doubles: a fake onion service (plain HTTP on localhost) and a fake Tor SOCKS5 proxy in front of it."""
import os
import socket
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tests.helpers import read


class FakeOnion(object):
    """Serves a pack folder. Knobs: overrides {path: bytes}, cut {path: n} (send n body bytes then drop the
    connection, once), no_range, requests log of (path, headers dict)."""

    def __init__(self, test, root):
        self.root, self.overrides, self.cut, self.no_range, self.missing = root, {}, {}, False, set()
        self.requests, self.lock = [], threading.Lock()
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            disable_nagle_algorithm = True         # headers and body are two writes: without this a kept connection waits 40 ms each

            def log_message(self, *a):
                pass

            def do_GET(self):
                with outer.lock:
                    outer.requests.append((self.path, dict((k.lower(), v) for k, v in self.headers.items())))
                outer.handle(self)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        t = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01})
        t.daemon = True
        t.start()
        test.addCleanup(self.close)

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def paths(self):
        return [p for p, _ in self.requests]

    def body_for(self, path):
        if path in self.overrides:
            return self.overrides[path]
        if path in self.missing:
            return None
        full = os.path.normpath(os.path.join(self.root, path.lstrip("/")))
        if not full.startswith(self.root) or not os.path.isfile(full):
            return None
        return read(full)

    def handle(self, h):
        body = self.body_for(h.path)
        if body is None:
            h.send_response(404)
            h.send_header("Content-Length", "0")
            h.end_headers()
            return
        start, rng = 0, h.headers.get("Range")
        if rng and not self.no_range:
            start = int(rng.split("=")[1].rstrip("-"))
            if start >= len(body):
                h.send_response(416)
                h.send_header("Content-Length", "0")
                h.end_headers()
                return
            h.send_response(206)
            h.send_header("Content-Range", "bytes %d-%d/%d" % (start, len(body) - 1, len(body)))
        else:
            h.send_response(200)
        part = body[start:]
        h.send_header("Content-Length", str(len(part)))
        h.end_headers()
        n = self.cut.pop(h.path, None)
        if n is not None:
            h.wfile.write(part[:n])
            h.wfile.flush()
            h.close_connection = True
            h.connection.shutdown(socket.SHUT_RDWR)
            return
        h.wfile.write(part)


class FakeSocks(object):
    """Accepts SOCKS5 no-auth CONNECT-by-domain and relays to target_port on localhost.
    Records the requested (domain, port). reply_code != 0 makes it refuse."""

    def __init__(self, test, target_port, reply_code=0):
        self.target_port, self.reply_code, self.connects = target_port, reply_code, []
        self.auths = []                                  # (user, password) per connection, None for no-auth ones
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(16)
        self.port = self.srv.getsockname()[1]
        t = threading.Thread(target=self.loop)
        t.daemon = True
        t.start()
        test.addCleanup(self.srv.close)

    @staticmethod
    def rd(s, n):
        b = b""
        while len(b) < n:
            c = s.recv(n - len(b))
            if not c:
                raise EOFError
            b += c
        return b

    def loop(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            t = threading.Thread(target=self.serve, args=(c,))
            t.daemon = True
            t.start()

    def serve(self, c):
        up = None
        try:
            ver, n = self.rd(c, 2)
            methods = self.rd(c, n)
            if 2 in methods:                             # RFC 1929 username/password
                c.sendall(b"\x05\x02")
                self.rd(c, 1)
                user = self.rd(c, self.rd(c, 1)[0]).decode()
                pw = self.rd(c, self.rd(c, 1)[0]).decode()
                c.sendall(b"\x01\x00")
                self.auths.append((user, pw))
            else:
                c.sendall(b"\x05\x00")
                self.auths.append(None)
            ver, cmd, _, atyp = self.rd(c, 4)
            assert atyp == 3, "client must send a domain name"
            host = self.rd(c, self.rd(c, 1)[0]).decode()
            port = struct.unpack(">H", self.rd(c, 2))[0]
            self.connects.append((host, port))
            if self.reply_code:
                c.sendall(bytes([5, self.reply_code, 0, 1]) + b"\0" * 6)
                return
            up = socket.create_connection(("127.0.0.1", self.target_port))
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
