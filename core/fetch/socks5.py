"""Minimal SOCKS5 client (RFC 1928, no-auth, CONNECT by domain name).

The destination is always sent as a domain name so Tor resolves it (an .onion name never touches local
DNS). No username/password is sent unless the caller asks (per-stream isolation): we leak no identifier.
Alternative: PySocks would work, but this is ~40 lines and keeps the bundle dependency-free.
"""
import socket
import struct

from .errors import SocksError

TOR_ERRORS = {   # Tor's extended SOCKS5 reply codes (proposal 304)
    0x01: "The server is not reachable.",
    0x04: "The update server could not be found. It may be offline.",
    0xF0: "The update server could not be found. It may be offline.",
    0xF1: "The update server's address is invalid.",
    0xF2: "Could not reach the update server (introduction failed).",
    0xF3: "Could not reach the update server (rendezvous failed).",
    0xF4: "This drive needs an access key for the update server, and none was found.",
    0xF5: "The update server rejected this drive's access key.",
    0xF6: "The update server's address is invalid.",
    0xF7: "Timed out reaching the update server.",
}


def _recv(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise SocksError("The network proxy closed the connection.")
        buf += chunk
    return buf


def connect(proxy, host, port, timeout=60, create=socket.create_connection, auth=None):
    """Return a socket connected to host:port through the SOCKS5 proxy (host, port). auth=(user, password) sends
    them (RFC 1929): Tor keeps connections with different credentials on different circuits (the parallel streams of
    fast mode use random ones; they identify nothing and are never reused)."""
    try:
        hb = host.encode("ascii")
    except UnicodeError:
        raise SocksError("Bad server name.")
    if not 0 < len(hb) < 256:
        raise SocksError("Bad server name.")
    try:
        sock = create(tuple(proxy), timeout)
    except OSError as e:
        raise SocksError("Could not reach the network proxy: %s" % e)
    try:
        sock.settimeout(timeout)
        if auth is None:
            sock.sendall(b"\x05\x01\x00")
            if _recv(sock, 2) != b"\x05\x00":
                raise SocksError("The network proxy refused the connection.")
        else:
            ub, pb = [x.encode("utf-8") if isinstance(x, str) else bytes(x) for x in auth]
            if not (0 < len(ub) < 256 and 0 < len(pb) < 256):
                raise SocksError("Bad proxy credentials.")
            sock.sendall(b"\x05\x01\x02")
            if _recv(sock, 2) != b"\x05\x02":
                raise SocksError("The network proxy refused the connection.")
            sock.sendall(b"\x01" + bytes([len(ub)]) + ub + bytes([len(pb)]) + pb)
            if _recv(sock, 2) != b"\x01\x00":
                raise SocksError("The network proxy refused the connection.")
        sock.sendall(b"\x05\x01\x00\x03" + bytes([len(hb)]) + hb + struct.pack(">H", port))
        ver, rep, _rsv, atyp = _recv(sock, 4)
        if ver != 5:
            raise SocksError("The network proxy gave an unexpected answer.")
        if rep != 0:
            raise SocksError(TOR_ERRORS.get(rep, "The network proxy could not connect (code %d)." % rep))
        if atyp == 1:
            _recv(sock, 6)
        elif atyp == 4:
            _recv(sock, 18)
        elif atyp == 3:
            _recv(sock, _recv(sock, 1)[0] + 2)
        else:
            raise SocksError("The network proxy gave an unexpected answer.")
        return sock
    except (OSError, SocksError) as e:
        sock.close()
        if isinstance(e, SocksError):
            raise
        raise SocksError("Network error: %s" % e)
