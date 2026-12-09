"""Tiny HTTP/1.1 GET client over an arbitrary connect(host, port) -> socket function.

Requests carry only: Host, Accept-Encoding: identity, Connection: close, and (resume) Range. No
User-Agent, cookies, referer or anything per-drive. Redirects are never followed.

The downloader asks open(..., reuse=True) for file data, chunks and block lists: the request then carries no
Connection header (HTTP/1.1 keeps the connection open by default) and the connection is kept for the next request
when the answer was read to its end, so thousands of small files cost a handful of Tor circuits instead of one each.
A connection the server has dropped meanwhile is replaced once, transparently (a GET can be repeated), and one left
idle for more than IDLE_LIMIT seconds is closed rather than reused (the server drops idle ones after 120 s).
Everything else (the default) sends Connection: close on a fresh connection.

Clearnet endpoints pass `tls=` (an ssl.SSLContext): the connection from `connect` is then wrapped in TLS with
the host name as server name, and the certificate and name are checked by the context (the default context checks
both). Plain HTTP is used only without `tls`, i.e. inside Tor to an onion service.
"""
import http.client
import socket
import ssl
import time

from .errors import NetworkError, ServerError


IDLE_LIMIT = 90        # seconds a kept connection may sit unused before it is closed instead of reused (< 100; server: 120)


class Timeout(NetworkError):
    """A read, connect or handshake ran out of time (as opposed to a refused or dropped connection)."""


def tls_context():
    """The default client context: system root certificates, host name checked, TLS 1.2 or later."""
    ctx = ssl.create_default_context()
    try:
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    except (AttributeError, ValueError):
        pass
    return ctx


class _Conn(http.client.HTTPConnection):
    def __init__(self, host, port, connect, tls=None):
        http.client.HTTPConnection.__init__(self, host, port)
        self._connect, self._tls = connect, tls
        if tls is not None:
            self.default_port = 443                    # Host header without :443

    def connect(self):
        sock = self._connect(self.host, self.port)
        if self._tls is not None:
            try:
                sock = self._tls.wrap_socket(sock, server_hostname=self.host)
            except socket.timeout as e:
                _close(sock)
                raise Timeout("The secure connection to the mirror timed out: %s" % e)
            except ssl.SSLCertVerificationError:
                _close(sock)
                raise NetworkError("The mirror's security certificate was not accepted, so nothing was sent to it.")
            except (ssl.SSLError, OSError) as e:
                _close(sock)
                raise NetworkError("A secure connection to the mirror could not be made: %s" % e)
        self.sock = sock


def _close(sock):
    try:
        sock.close()
    except Exception:
        pass


class Response(object):
    def __init__(self, conn, resp, keep=None):
        self._conn, self._resp, self._keep = conn, resp, keep
        self.status = resp.status
        self.length = resp.length                      # None when unknown
        self.content_range = resp.getheader("Content-Range")

    def read(self, n):
        try:
            return self._resp.read(n)
        except socket.timeout as e:
            raise Timeout("The connection timed out: %s" % e)
        except (OSError, http.client.HTTPException) as e:
            raise NetworkError("The connection was interrupted: %s" % e)

    def close(self):
        keep, self._keep = self._keep, None
        if keep is not None:
            if self._resp.length == 0 and not self._resp.will_close:      # read to the end: ready for the next request
                if not self._resp.isclosed():
                    self._resp.read()                    # an empty body (404, 416) was never read: nothing to wait for
                keep.touch()
                return
            keep.discard(self._conn)
        try:
            self._conn.close()
        except Exception:
            pass


def parse_content_range(value):
    """'bytes a-b/total' -> (a, b, total) or None."""
    try:
        unit, rest = value.strip().split(" ", 1)
        rng, total = rest.split("/")
        a, b = rng.split("-")
        if unit != "bytes":
            return None
        return int(a), int(b), int(total)
    except (AttributeError, ValueError):
        return None


class Transport(object):
    def __init__(self, host, port, connect, tls=None, clock=time.monotonic, idle_limit=IDLE_LIMIT):
        self.host, self.port, self._connect, self._tls = host, port, connect, tls
        self._kept = None
        self._clock, self._idle_limit, self._used = clock, idle_limit, 0.0

    def touch(self):
        self._used = self._clock()

    def discard(self, conn):
        if self._kept is conn:
            self._kept = None

    def close_idle(self):
        conn, self._kept = self._kept, None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def _send(self, conn, path, start, end, reuse):
        conn.putrequest("GET", path)
        if end is not None:
            conn.putheader("Range", "bytes=%d-%d" % (start, end))
        elif start:
            conn.putheader("Range", "bytes=%d-" % start)
        if not reuse:
            conn.putheader("Connection", "close")
        conn.endheaders()
        return conn.getresponse()

    def open(self, path, start=0, end=None, reuse=False):
        """GET path. end (inclusive) makes the Range bounded; reuse keeps the connection for the next call."""
        if not path.startswith("/") or "\r" in path or "\n" in path or " " in path:
            raise ServerError("Bad request path.")
        if self._kept is not None and self._clock() - self._used > self._idle_limit:
            self.close_idle()                                # too long idle: the server may be about to drop it
        conn, old = (self._kept, True) if reuse and self._kept is not None else (None, False)
        for attempt in (0, 1):
            if conn is None:
                conn, old = _Conn(self.host, self.port, self._connect, self._tls), False
            try:
                resp = self._send(conn, path, start, end, reuse)
                if reuse:
                    self._kept = conn
                return Response(conn, resp, self if reuse else None)
            except (OSError, http.client.HTTPException) as e:
                conn.close()
                self.discard(conn)
                if old and attempt == 0 and not isinstance(e, NetworkError):
                    conn, old = None, False                  # the server dropped an idle connection: once more, fresh
                    continue
                if isinstance(e, NetworkError):
                    raise
                if isinstance(e, socket.timeout):
                    raise Timeout("The update server did not answer in time: %s" % e)
                raise NetworkError("Could not talk to the update server: %s" % e)
