"""Test doubles: a fake onion that understands bounded Range requests and keep-alive, plus a
scripted random source. Kept apart from servers.py so the older tests keep their exact fake."""
import socket

from .servers import FakeOnion


class RangeOnion(FakeOnion):
    """FakeOnion with `bytes=a-b` support. Extra knobs:
    peers            client port of every request (same port = same connection)
    drop_after       {n: True}: after answering the n-th request overall (1-based) close the connection silently
    force_416        {path: n}: answer the next n requests for path with 416
    bad_range        {path: n}: answer the next n ranged requests for path with a wrong Content-Range
    flaky            {path: [times_left, body]}: serve a damaged body that many times
    cut_at           {path: n}: send only n body bytes of the next answer, then drop the connection"""

    def __init__(self, test, root):
        self.peers, self.drop_after, self.force_416 = [], {}, {}
        self.bad_range, self.flaky, self.cut_at, self.count = {}, {}, {}, 0
        FakeOnion.__init__(self, test, root)

    def body_for(self, path):
        f = self.flaky.get(path)
        if f and f[0] > 0:
            f[0] -= 1
            return f[1]
        return FakeOnion.body_for(self, path)

    def handle(self, h):
        with self.lock:
            self.count += 1
            n = self.count
            self.peers.append(h.client_address[1])
        body = self.body_for(h.path)
        if body is None:
            h.send_response(404)
            h.send_header("Content-Length", "0")
            h.end_headers()
            return
        rng = h.headers.get("Range")
        start, end, ranged = 0, len(body) - 1, False
        if rng and not self.no_range:
            a, _, b = rng.split("=")[1].partition("-")
            start, end, ranged = int(a), (int(b) if b else len(body) - 1), True
            end = min(end, len(body) - 1)
            if start >= len(body) or self.force_416.get(h.path, 0) > 0:
                if self.force_416.get(h.path, 0) > 0:
                    self.force_416[h.path] -= 1
                h.send_response(416)
                h.send_header("Content-Length", "0")
                h.end_headers()
                return
        part = body[start:end + 1]
        if ranged:
            h.send_response(206)
            if self.bad_range.get(h.path, 0) > 0:
                self.bad_range[h.path] -= 1
                h.send_header("Content-Range", "bytes %d-%d/%d" % (start + 1, end, len(body)))
            else:
                h.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, len(body)))
        else:
            h.send_response(200)
        h.send_header("Content-Length", str(len(part)))
        h.end_headers()
        cut = self.cut_at.pop(h.path, None)
        if cut is not None:
            h.wfile.write(part[:cut])
            h.wfile.flush()
            h.close_connection = True
            h.connection.shutdown(socket.SHUT_RDWR)
            return
        h.wfile.write(part)
        if self.drop_after.get(n):
            h.wfile.flush()
            h.close_connection = True
            h.connection.shutdown(socket.SHUT_RDWR)


class ScriptedRandom(object):
    """Stands in for random.SystemRandom: answers from lists and records every question with its limits."""

    def __init__(self, sizes=(), delays=()):
        self.sizes, self.delays, self.calls = list(sizes), list(delays), []

    def randint(self, a, b):
        self.calls.append(("randint", a, b))
        v = self.sizes.pop(0) if self.sizes else a
        assert a <= v <= b, "script gave %r outside %r..%r" % (v, a, b)
        return v

    def uniform(self, a, b):
        self.calls.append(("uniform", a, b))
        v = self.delays.pop(0) if self.delays else a
        assert a <= v <= b
        return v
