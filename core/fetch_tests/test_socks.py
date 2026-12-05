import socket
import unittest

from fetch import socks5
from fetch.errors import SocksError
from .servers import FakeOnion, FakeSocks
from .base import ONION


class Socks(unittest.TestCase):
    def test_sends_domain_name_and_nothing_else_identifying(self):
        onion = FakeOnion(self, ".")
        socks = FakeSocks(self, onion.port)
        s = socks5.connect(("127.0.0.1", socks.port), ONION, 80)
        s.close()
        self.assertEqual(socks.connects, [(ONION, 80)])

    def test_tor_onion_errors_are_explained(self):
        for code, word in ((0xF4, "access key"), (0xF5, "rejected"), (0xF0, "offline")):
            socks = FakeSocks(self, 1, reply_code=code)
            with self.assertRaises(SocksError) as cm:
                socks5.connect(("127.0.0.1", socks.port), ONION, 80)
            self.assertIn(word, str(cm.exception))

    def test_unreachable_proxy(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        with self.assertRaises(SocksError):
            socks5.connect(("127.0.0.1", port), ONION, 80, timeout=2)

    def test_bad_host_names(self):
        for h in ("", "x" * 256, u"b\u00fccher.onion"):
            with self.assertRaises(SocksError):
                socks5.connect(("127.0.0.1", 9), h, 80)

    def test_proxy_that_hangs_up(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        self.addCleanup(srv.close)
        import threading
        threading.Thread(target=lambda: srv.accept()[0].close(), daemon=True).start()
        with self.assertRaises(SocksError):
            socks5.connect(("127.0.0.1", srv.getsockname()[1]), ONION, 80, timeout=2)


if __name__ == "__main__":
    unittest.main()
