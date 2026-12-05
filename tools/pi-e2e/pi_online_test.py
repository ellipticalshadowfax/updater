"""Drive the launcher model (no Tk window) against the real publisher Pi over real Tor.

    python pi_online_test.py <drive-dir> <fast|slow> [--preview-only] [--chooser]

--chooser also prints one line per collection of the chooser (`[on]` ticked, `[off]` not) after the preview.

<drive-dir> holds trust.json, Library/, online.json, ClientAuth/*.auth_private and Tor/tor (see README.md).
Run it with the interpreter you want to prove (the Python 3.8 environment for the Windows 7/8 build). Prints
rate-limited progress lines, the preview text, the apply result and timings. Never prints the onion address
or any key. Not part of any build.
"""
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
from launcher.__main__ import build_model          # noqa: E402
from launcher.config import Config                  # noqa: E402

drive, mode = sys.argv[1], sys.argv[2]
preview_only = "--preview-only" in sys.argv
t0 = time.time()
last = [0.0, ""]


def prog(frac, text):
    now = time.time()
    if text != last[1] or now - last[0] > 5:
        last[0], last[1] = now, text
        shown = ("%3d%%" % int(frac * 100)) if frac is not None else "   "
        print("  [%5.1fs] %s %s" % (now - t0, shown, text), flush=True)


model = build_model(Config(app_dir=drive), "en")
print("python", sys.version.split()[0], "fetcher", type(model.fetcher).__name__, flush=True)
r = model.online_preview(progress=prog)
print("preview ok=%s  %.1fs" % (r.ok, time.time() - t0), flush=True)
if not r.ok:
    print("ERROR:", getattr(r.error, "text", r.error), flush=True)
    sys.exit(2)
plan = r.value
for line in plan.view.lines:
    print("  |", line)
print("  notice:", plan.notice if plan.notice is None else getattr(plan.notice, "title", plan.notice))
if "--chooser" in sys.argv:           # the chooser's collection lines: which are ticked before anything is downloaded
    chooser = model.catalogue_view(plan)
    if chooser is None:
        print("  chooser: the plan has no list of files")
    else:
        for node in chooser.roots():
            row = chooser.row(node)
            print("  chooser: [%s] %s  %s  %s" % (row.state, row.label, row.have, row.size))
if preview_only:
    model._close_fetcher()
    sys.exit(0)
t1 = time.time()
r2 = model.online_apply(plan, progress=prog, mode=mode)
print("apply ok=%s  %.1fs" % (r2.ok, time.time() - t1), flush=True)
if not r2.ok:
    print("ERROR:", getattr(r2.error, "text", r2.error), flush=True)
    sys.exit(3)
v = r2.value
print("result:", {k: (x if not isinstance(x, (list, dict)) else len(x))
                  for k, x in getattr(v, "__dict__", {}).items() if not k.startswith("_")})
sys.exit(0)
