import functools
import os
import shutil

from tests.helpers import Env, NOW, write, content_files, read
from fetch import socks5
from fetch.downloader import Fetcher
from fetch.errors import NetworkError
from .servers import FakeOnion, FakeSocks

ONION = "abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcd.onion"
BIG = "Video/480p/big.mp4"
BIG_COL = "placeholder-video-480p"


def big_source(env, size=300000):
    """Sample source plus a big video, so Range/resume has something to chew on."""
    src = env.source()
    data = bytes(bytearray((i * 7 + (i >> 8)) & 255 for i in range(size)))
    write(os.path.join(src, BIG_COL, "big.mp4"), data)
    return src, data


class Base(object):
    """Mixin for unittest.TestCase."""

    def setup_world(self, source=None, version=1):
        self.env = Env(self)
        self.src = source or self.env.source()
        self.pack = self.env.build(source=self.src, version=version)
        self.serve(self.pack)
        self.lib = self.env.lib()

    def serve(self, pack):
        self.onion = FakeOnion(self, pack)
        self.socks = FakeSocks(self, self.onion.port)

    def fetcher(self, lib=None, **kw):
        kw.setdefault("now", NOW)
        kw.setdefault("free_bytes", 10 ** 9)
        kw.setdefault("reserve", 0)
        kw.setdefault("sleep", lambda s: None)
        port = self.socks.port
        kw.setdefault("stream_connect", lambda auth: functools.partial(socks5.connect, ("127.0.0.1", port), auth=auth))
        return Fetcher(lib or self.lib, self.env.anchors,
                       functools.partial(socks5.connect, ("127.0.0.1", port)), ONION, **kw)

    def store_requests(self):
        return [p for p in self.onion.paths() if p.startswith("/store/")]
