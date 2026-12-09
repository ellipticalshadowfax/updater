"""Python -m launcher [--library PATH] [--trust PATH] [--lang en|es]"""
import argparse
import sys

import atexit

from . import selfupdate
from libsync import keys
from .config import Config, detect_language
from .model import Launcher
from .online import make_fetcher


def self_update_start(config):
    """The start-up step of a program update (launcher/selfupdate.py). Does nothing unless the drive carries an update
    journal. A problem with the update itself never stops the program from starting."""
    try:
        if not selfupdate.pending(config.app_dir):
            out = selfupdate.unseen_outcome(config.app_dir)      # a roll-back that restarted the program: say it now
        else:
            out = selfupdate.start_step(config.app_dir, keys.TrustAnchors.load(config.trust_path))
        if out.kind and not out.restart:
            selfupdate.mark_told(config.app_dir)                  # the screen will say it, once
        return out
    except Exception:
        return selfupdate.Outcome()


def build_model(config, lang):
    """The launcher model; online updates are wired in only when the drive carries an online.json
    (otherwise the Update online button keeps saying it is not ready)."""
    fetcher = make_fetcher(config)
    model = Launcher(config, lang=lang, fetcher=fetcher)
    if fetcher is not None and hasattr(fetcher, "close"):
        atexit.register(fetcher.close)           # never leave a Tor process behind
    return model


def main(argv=None):
    ap = argparse.ArgumentParser(prog="launcher")
    ap.add_argument("--app-dir", help="the drive folder (trust.json, online.json, Tor/, ClientAuth/, Library/); "
                                      "default: the repo root when run from source")
    ap.add_argument("--library")
    ap.add_argument("--trust")
    ap.add_argument("--lang", choices=("en", "es"))
    a = ap.parse_args(argv)
    config = Config(app_dir=a.app_dir, library=a.library, trust=a.trust)
    outcome = self_update_start(config)   # finish, undo or leave alone a staged program update
    if outcome.restart:
        selfupdate.relaunch(argv if argv is not None else sys.argv[1:])
        return 0
    model = build_model(config, a.lang or detect_language())
    model.self_update_outcome = outcome         # for the screen to say (selfupdate.outcome_text); None kind: nothing
    import tkinter as tk
    from .app import App
    try:
        root = tk.Tk()
    except tk.TclError:
        if sys.stderr:                           # a windowed exe has no stderr
            sys.stderr.write("No display available.\n")
        return 1
    App(model, root)
    root.update()
    try:
        selfupdate.confirm_start(config.app_dir)  # the window is up: a clean start (two in a row end the trial)
    except Exception:
        pass
    root.mainloop()
    if getattr(model, "restart_requested", False):    # "Restart now" after a program update was downloaded
        try:
            model._close_fetcher()                    # no Tor process left behind
            selfupdate.relaunch(argv if argv is not None else sys.argv[1:])
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
