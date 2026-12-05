"""Reuse core's scratch-tree fixtures (Env) without clashing with the package name 'tests'."""
import importlib.util
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_p = os.path.join(REPO, "core", "tests", "helpers.py")
_spec = importlib.util.spec_from_file_location("core_helpers", _p)
H = importlib.util.module_from_spec(_spec)
sys.modules["core_helpers"] = H
_spec.loader.exec_module(H)

from launcher.config import Config  # noqa: E402
from launcher.model import Launcher  # noqa: E402


def make_launcher(test, lib=None, free=10 ** 9, lang="en", fetcher=None, env=None):
    """A Launcher over a scratch drive: trust.json written, library = lib (or new empty)."""
    env = env or H.Env(test)
    app = env.path("drive")
    os.makedirs(app, exist_ok=True)
    env.anchors.save(os.path.join(app, "trust.json"))
    cfg = Config(app_dir=app, library=lib or os.path.join(app, "Library"))
    return env, Launcher(cfg, lang=lang, fetcher=fetcher, free_bytes=free, now=H.NOW)
