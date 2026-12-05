"""Portable layout. Everything is found relative to the launcher, so the drive works under any letter.

    <drive>/Launcher.exe          the frozen launcher (or, in development, the repo root)
    <drive>/trust.json            the two root public keys (libsync.keys.TrustAnchors format)
    <drive>/Library/              the library root handed to libsync (it adds Library/.library/)

trust.json sits beside the exe, NOT inside Library/, so a library wipe or a pack can never replace it.
Read-only extras for online updates, supplied per drive by the operator (see online.py): online.json (server
address), ClientAuth/ (access key), Tor/ (tor and its transports).
Nothing else is ever written by the launcher: no settings file, no log, no language preference
(the language is picked from the PC's locale at start and can be switched on screen).
Overrides for development/testing: --library PATH, --trust PATH (see __main__).
"""
import os
import sys

LIBRARY_DIRNAME = "Library"
TRUST_FILENAME = "trust.json"


def default_app_dir():
    if getattr(sys, "frozen", False):               # PyInstaller: the exe's folder, not the temp unpack dir
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Config(object):
    def __init__(self, app_dir=None, library=None, trust=None):
        self.app_dir = os.path.abspath(app_dir or default_app_dir())
        self.library = os.path.abspath(library or os.path.join(self.app_dir, LIBRARY_DIRNAME))
        self.trust_path = os.path.abspath(trust or os.path.join(self.app_dir, TRUST_FILENAME))
        # Scratch space for online downloads lives on the drive inside libsync's reserved folder,
        # never in the PC's temp folder (no copies of the library's files on the host PC).
        self.fetch_dir = os.path.join(self.library, ".library", "fetch")


def detect_language(environ=None, default="en"):
    """'es' if the PC's locale is Spanish, else 'en'. Windows: LANG is unset, so fall back to locale."""
    env = os.environ if environ is None else environ
    for var in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        v = env.get(var, "")
        if v:
            return "es" if v.lower().startswith("es") else default
    try:
        import locale
        v = locale.getdefaultlocale()[0] or ""
        return "es" if v.lower().startswith("es") else default
    except Exception:
        return default
