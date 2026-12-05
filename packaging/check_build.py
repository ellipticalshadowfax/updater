#!/usr/bin/env python3
"""Check a built launcher folder before it goes on a drive: no names or paths from the build machine,
and no files that must never ship. Usage: python check_build.py dist/<build>/Launcher [--forbid NAME ...]

It reads raw bytes (UTF-8 and UTF-16), zip members and embedded zlib streams (PyInstaller's PYZ).
It cannot see inside other compression or encryption, so a pass is evidence, not proof.
"""
import argparse
import fnmatch
import getpass
import io
import os
import socket
import sys
import zipfile
import zlib

EXE_NAMES = ("Launcher.exe", "Launcher")
BAD_FILES = ("*.key", "trust.json", "online.json", "*.auth_private", "*.log", "*.md", "*.py", ".env")
BAD_DIRS = (".git", "ClientAuth", "tests", "fetch_tests", "samples", "server", "tools")   # tools/: operator-run measurement harness
GENERIC = ("localhost", "root", "user", "admin", "runner", "build")


def default_identifiers():
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    found = [os.path.expanduser("~"), repo]
    for get in (getpass.getuser, socket.gethostname):
        try:
            found.append(get())
        except Exception:
            pass
    return sorted(set(x for x in found if len(x) >= 3 and x.lower() not in GENERIC))


def _inflated(data):
    """Yield the contents of zlib streams found anywhere in data."""
    for magic in (b"\x78\x01", b"\x78\x5e", b"\x78\x9c", b"\x78\xda"):
        at = data.find(magic)
        while at != -1:
            try:
                d = zlib.decompressobj()
                out = d.decompress(data[at:], 32 << 20)
                if d.eof:
                    yield out
            except zlib.error:
                pass
            at = data.find(magic, at + 1)


def _views(data):
    yield data
    if data[:2] == b"PK" or zipfile.is_zipfile(io.BytesIO(data)):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for name in z.namelist():
                    yield z.read(name)
        except (zipfile.BadZipFile, RuntimeError, zlib.error):
            pass
    for out in _inflated(data):
        yield out


def check(folder, identifiers):
    """[problem strings]; empty means the folder passed."""
    if not os.path.isdir(folder):
        return ["not a folder: %s" % folder]
    problems = []
    if not any(os.path.isfile(os.path.join(folder, n)) for n in EXE_NAMES):
        problems.append("no launcher program at the top of the folder")
    needles = [(i, (i.lower().encode("utf-8"), i.lower().encode("utf-16-le"))) for i in identifiers]
    for dp, _dns, fns in os.walk(folder):
        for fn in sorted(fns):
            path = os.path.join(dp, fn)
            rel = os.path.relpath(path, folder).replace(os.sep, "/")
            parts = rel.split("/")
            # Tcl/Tk and dependency metadata legitimately contain .md/.py-like files
            vendor = any(p.endswith((".dist-info", ".egg-info")) or p in ("tcl", "tk", "tcl8", "_tcl_data", "_tk_data")
                         for p in parts[:-1])
            if any(p in BAD_DIRS for p in parts[:-1]) and not vendor:
                problems.append("folder that must not ship: " + rel)
            elif any(fnmatch.fnmatch(fn.lower(), pat) for pat in BAD_FILES) and not vendor:
                problems.append("file that must not ship: " + rel)
            for ident, _n in needles:
                if ident.lower() in rel.lower():
                    problems.append("%r in the file name: %s" % (ident, rel))
            with open(path, "rb") as f:
                data = f.read()
            left = dict(needles)
            for view in _views(data):
                low = view.lower()
                for ident in [i for i, ns in left.items() if any(n in low for n in ns)]:
                    problems.append("%r inside %s" % (ident, rel))
                    del left[ident]
                if not left:
                    break
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--forbid", action="append", default=[], help="extra name that must not appear")
    a = ap.parse_args(argv)
    problems = check(a.folder, default_identifiers() + [x for x in a.forbid if len(x) >= 3])
    for p in problems:
        print(p)
    print("FAILED: %d problem(s)" % len(problems) if problems else "OK")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
