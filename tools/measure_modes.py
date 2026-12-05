#!/usr/bin/env python3
"""Operator-run measurement of the download modes against a TEST onion service. NOT part of any build.

    python3 tools/measure_modes.py --onion <test>.onion --tor /path/to/tor --auth-dir DIR --data-dir DIR \\
        --path /store/<hash of a big test file> --size BYTES --mode slow --connection keepalive \\
        --out results.json --confirm-test-onion [--pi-cpu 12.5]

What it counts per run: streams opened (Tor STREAM events with status NEW), circuits built (CIRC events with status
BUILT), bytes read, total seconds, and the Pi's CPU percentage if you pass it. Compare fast against slow, and
`--connection keepalive` against `--connection reconnect` (a new connection for every chunk), on the same file.

Rules it enforces (see tests in launcher/tests/test_tools_s12.py):
 - the onion address comes from the command line only (no environment, no file); it is never written anywhere;
 - the output file and the Tor data directory must not be inside a drive or library folder (a folder that holds
   .library, trust.json or online.json, or lies under one);
 - nothing about relays is stored: events are only counted, their text is dropped;
 - --confirm-test-onion must be given: this is never to be pointed at the production service.
Delete the output after reading it. Nothing here claims a result; it only measures.
"""
import argparse
import json
import os
import random
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "core"))

_ONION = re.compile(r"^[a-z2-7]{56}\.onion$")
_MARKERS = (".library", "trust.json", "online.json")
BLOCK = 2 << 20


class Refused(Exception):
    pass


def inside_a_drive(path):
    """True if path is, or lies under, a folder that looks like a drive or library (has a marker beside it)."""
    cur = os.path.abspath(path)
    while True:
        if os.path.basename(cur) in _MARKERS:
            return True
        if os.path.isdir(cur) and any(os.path.exists(os.path.join(cur, m)) for m in _MARKERS):
            return True
        parent = os.path.dirname(cur)
        if parent == cur:
            return False
        cur = parent


def check_args(onion, out, data_dir):
    if not isinstance(onion, str) or not _ONION.match(onion.strip().lower()):
        raise Refused("pass the TEST onion address of 56 characters ending .onion with --onion")
    for what, p in (("output file", out), ("Tor data directory", data_dir)):
        if inside_a_drive(p):
            raise Refused("the %s must not be inside a drive or library folder: %s" % (what, p))


def count_events(events):
    """Events: iterable of (kind, status) with kind 'CIRC' or 'STREAM'. Returns (streams_opened, circuits_built)."""
    streams = sum(1 for k, s in events if k == "STREAM" and s == "NEW")
    circuits = sum(1 for k, s in events if k == "CIRC" and s == "BUILT")
    return streams, circuits


def record(mode, connection, size, nbytes, seconds, events, pi_cpu=None):
    """One result row. No addresses, no relay data."""
    streams, circuits = count_events(events)
    return {"mode": mode, "connection": connection, "file_bytes": size, "bytes": nbytes, "seconds": round(seconds, 2),
            "streams_opened": streams, "circuits_built": circuits, "pi_cpu_percent": pi_cpu}


def run(a):
    from fetch import socks5
    from fetch.downloader import SLOW
    from fetch.httpget import Transport
    from fetch.tor import TorManager
    import functools

    events = []
    rng = random.SystemRandom()
    tor = TorManager(a.tor, a.data_dir, client_auth_dir=a.auth_dir)
    try:
        tor.start_with_fallback()
        from stem.control import EventType

        def on_circ(ev):
            events.append(("CIRC", str(ev.status)))

        def on_stream(ev):
            events.append(("STREAM", str(ev.status)))
        tor.controller.add_event_listener(on_circ, EventType.CIRC)
        tor.controller.add_event_listener(on_stream, EventType.STREAM)
        http = Transport(a.onion.strip().lower(), 80, functools.partial(socks5.connect, tuple(tor.socks_address)))
        # A cold Tor often needs a second try to reach an onion service (the real fetcher retries too).
        from fetch.errors import NetworkError
        for attempt in range(3):
            try:
                http.open("/manifest.json").close()
                break
            except NetworkError:
                if attempt == 2:
                    raise
        del events[:]                      # count only what happens after the first successful connection
        t0, got = time.monotonic(), 0
        if a.mode == "idle":
            time.sleep(max(0, a.idle_seconds))
        elif a.mode == "fast":
            r = http.open(a.path)
            try:
                while True:
                    b = r.read(64 << 10)
                    if not b:
                        break
                    got += len(b)
            finally:
                r.close()
        else:
            at = 0
            while at < a.size:
                end = min(at + rng.randint(SLOW.blocks_min, SLOW.blocks_max) * BLOCK, a.size) - 1
                r = http.open(a.path, start=at, end=end, reuse=(a.connection == "keepalive"))
                try:
                    while True:
                        b = r.read(64 << 10)
                        if not b:
                            break
                        got += len(b)
                finally:
                    r.close()
                at = end + 1
                if at < a.size:
                    time.sleep(rng.uniform(SLOW.delay_min, SLOW.delay_max))
        http.close_idle()
        seconds = time.monotonic() - t0
    finally:
        tor.stop()
    return record(a.mode, a.connection, a.size, got, seconds, events, a.pi_cpu)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--onion", required=True)
    ap.add_argument("--tor", required=True)
    ap.add_argument("--auth-dir", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--path", required=True, help="/store/<hash> of a big file on the test onion")
    ap.add_argument("--size", type=int, required=True)
    ap.add_argument("--mode", choices=("fast", "slow", "idle"), required=True,
                    help="idle: fetch one small file, then only wait --idle-seconds (a baseline of Tor's own circuits)")
    ap.add_argument("--idle-seconds", type=int, default=0)
    ap.add_argument("--connection", choices=("keepalive", "reconnect"), default="keepalive")
    ap.add_argument("--out", required=True)
    ap.add_argument("--pi-cpu", type=float)
    ap.add_argument("--confirm-test-onion", action="store_true")
    a = ap.parse_args(argv)
    try:
        if not a.confirm_test_onion:
            raise Refused("add --confirm-test-onion: this tool must only ever talk to a test onion service")
        check_args(a.onion, a.out, a.data_dir)
    except Refused as e:
        print("refused: %s" % e, file=sys.stderr)
        return 2
    row = run(a)
    with open(a.out, "w") as f:
        json.dump(row, f, indent=2)
    print("wrote %s (delete it after reading)" % a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
