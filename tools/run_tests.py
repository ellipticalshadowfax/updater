#!/usr/bin/env python3
"""Run the three test suites at once, each in its own process and scratch dir.

    python tools/run_tests.py [INTERPRETER]

INTERPRETER defaults to the Python running this script (it needs PyNaCl; use
the venv's). Prints one line per suite; exits 1 if any suite fails. Output of
a failing suite is shown after the count lines. Stdlib only, Python 3.8+.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUITES = [
    ("core", os.path.join(ROOT, "core"), "tests"),
    ("fetch", os.path.join(ROOT, "core"), "fetch_tests"),
    ("launcher", ROOT, "launcher/tests"),
]


def main(argv):
    py = argv[1] if len(argv) > 1 else sys.executable
    base = tempfile.mkdtemp(prefix="updater-tests-")
    started = time.time()
    jobs = []
    for name, cwd, start in SUITES:
        scratch = os.path.join(base, name)
        os.mkdir(scratch)
        env = dict(os.environ, TMPDIR=scratch, TEMP=scratch, TMP=scratch)
        log = open(os.path.join(base, name + ".log"), "w+")
        p = subprocess.Popen([py, "-m", "unittest", "discover", "-s", start, "-t", "."],
                             cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT)
        jobs.append((name, p, log, time.time()))
    failed = False
    outputs = []
    for name, p, log, t0 in jobs:
        code = p.wait()
        secs = time.time() - t0
        log.seek(0)
        text = log.read()
        log.close()
        ran = re.search(r"^Ran (\d+) tests? in", text, re.M)
        tail = re.findall(r"^(OK.*|FAILED.*)$", text, re.M)
        status = tail[-1] if tail else "no result"
        ok = code == 0 and status.startswith("OK")
        failed = failed or not ok
        print("%-9s %s tests, %s (%.0fs)" % (name, ran.group(1) if ran else "?", status, secs))
        if not ok:
            outputs.append((name, text))
    for name, text in outputs:
        print("\n===== %s output =====\n%s" % (name, text))
    print("total %.0fs" % (time.time() - started))
    shutil.rmtree(base, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
