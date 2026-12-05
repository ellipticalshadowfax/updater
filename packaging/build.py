#!/usr/bin/env python3
"""Build the portable launcher. Pick a build by name and run this from that build's own virtualenv:
    python -m pip install -r packaging/requirements-build-<name>.txt
    python packaging/build.py modern|py38 [--forbid NAME ...]
  modern: a current Python (3.9+), for Windows 10/11.   py38: Python 3.8 exactly, best effort for Windows 7/8/8.1.
Output: dist/<name>/Launcher/ . The build is then checked by check_build.py; a failed check fails the build.
PyInstaller does not cross-compile: the result is for the OS this runs on."""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

BUILDS = {"modern": "a Python newer than 3.8", "py38": "Python 3.8 exactly"}


def pin_file(name):
    return os.path.join(HERE, "requirements-build-%s.txt" % name)


def output_dir(name):
    return os.path.join(ROOT, "dist", name)


def interpreter_problem(name, version):
    """None when this interpreter may build `name`, else why not."""
    version = tuple(version[:2])
    if name == "py38" and version != (3, 8):
        return "The py38 build needs Python 3.8 exactly. This is %d.%d." % version
    if name == "modern" and version <= (3, 8):
        return "The modern build needs a Python newer than 3.8. This is %d.%d; use the py38 build." % version
    return None


def main(argv):
    if not argv or argv[0] not in BUILDS:
        print("Usage: build.py %s [--forbid NAME ...]" % "|".join(sorted(BUILDS)))
        return 2
    name, rest = argv[0], argv[1:]
    problem = interpreter_problem(name, sys.version_info[:2])
    if problem:
        print(problem)
        return 1
    env = dict(os.environ, PYTHONHASHSEED="0")
    subprocess.check_call([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
                           "--distpath", output_dir(name), "--workpath", os.path.join(ROOT, "build", name),
                           os.path.join(HERE, "launcher.spec")], cwd=ROOT, env=env)
    return subprocess.call([sys.executable, os.path.join(HERE, "check_build.py"),
                            os.path.join(output_dir(name), "Launcher")] + rest)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
