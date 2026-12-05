"""Torrc generation. Pure functions; no I/O except write_torrc.

Quoting: values are written as torrc quoted strings (backslash and quote escaped); any control
character is rejected so a hostile bridge line or path cannot inject extra options.
UNVERIFIED without a real Tor on Windows: that tor accepts quoted, backslash-escaped paths in
`ClientTransportPlugin ... exec` lines. If it does not, switch to forward slashes in quote().
"""
import os
import re

from .bridges import TRANSPORTS
from .errors import TorError

_BAD = re.compile(r"[\x00-\x1f\x7f]")


def quote(value):
    value = str(value)
    if _BAD.search(value):
        raise TorError("Invalid character in Tor configuration.")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_torrc(data_dir, socks_port, control_port, transport="direct", bridge_lines=(),
                pt_paths=None, client_auth_dir=None, owning_pid=None):
    """Transport: 'direct' or one of bridges.TRANSPORTS. pt_paths: {transport: path of PT executable}
    (obfs4 and webtunnel normally share lyrebird). Returns torrc text."""
    if transport != "direct" and transport not in TRANSPORTS:
        raise TorError("Unknown transport: %r" % (transport,))
    for p in (socks_port, control_port):
        if type(p) is not int or not 0 < p < 65536:
            raise TorError("Bad port.")
    cookie = os.path.join(data_dir, "control_auth_cookie")
    lines = [
        "DataDirectory " + quote(data_dir),
        "ClientOnly 1",
        "SocksPort 127.0.0.1:%d" % socks_port,
        "ControlPort 127.0.0.1:%d" % control_port,
        "CookieAuthentication 1",
        "CookieAuthFile " + quote(cookie),
        "SafeLogging 1",
        "AvoidDiskWrites 1",
    ]
    if client_auth_dir:
        lines.append("ClientOnionAuthDir " + quote(client_auth_dir))
    if owning_pid:
        lines.append("__OwningControllerProcess %d" % owning_pid)   # tor exits if we die
    if transport != "direct":
        pt = (pt_paths or {}).get(transport)
        if not pt:
            raise TorError("No program for %s is available." % transport)
        if not bridge_lines:
            raise TorError("No %s bridges are known." % transport)
        group = sorted(t for t in TRANSPORTS if (pt_paths or {}).get(t) == pt)   # same binary -> one plugin line
        lines.append("UseBridges 1")
        lines.append("ClientTransportPlugin %s exec %s" % (",".join(group), quote(pt)))
        for ln in bridge_lines:
            if _BAD.search(ln) or ln.split(" ", 1)[0] != transport:
                raise TorError("Bad bridge line.")
            lines.append("Bridge " + ln)
    return "\n".join(lines) + "\n"
