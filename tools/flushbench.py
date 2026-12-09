"""Flush benchmark for the updater's staging step (Windows NTFS, also runs on Linux).

Usage:  python tools/flushbench.py   (or flushbench.exe from the CI build) <target-folder-on-the-drive> [--small N] [--big MB] [--runs R] [--out results.txt]

Safety: the script only ever creates ONE new folder named _flushbench_<pid> inside <target-folder>, writes into
it, and deletes it again. It never opens, lists, or modifies anything else on the drive. It refuses to run if
<target-folder> does not exist.

It writes the same data in every mode (N small files of 2-64 KiB plus a few big ones, fixed random seed) and
reports seconds per mode:
  none        no flush at all (the lower bound; NOT crash safe)
  per-file    flush each file right after writing it (what Windows does today)
  threads-N   N worker threads, each writes and flushes its own files
  big-only    flush only files over 1 MiB (small files unflushed; recovery would have to cover them)
  volume      write everything unflushed, then ONE flush of the whole volume (Windows: needs an administrator
              prompt; this is the closest thing to os.sync()). Skipped if not permitted.
"""
import argparse
import os
import random
import shutil
import statistics
import sys
import threading
import time

BIG_FLUSH_ABOVE = 1024 * 1024


def make_plan(n_small, big_mb, seed=12345):
    rnd = random.Random(seed)
    sizes = [rnd.randint(2 * 1024, 64 * 1024) for _ in range(n_small)]
    sizes += [big_mb * 1024 * 1024] * (2 if big_mb else 0)
    rnd.shuffle(sizes)
    blob = bytes(bytearray(rnd.getrandbits(8) for _ in range(1024 * 1024)))
    return sizes, blob


def write_file(path, size, blob, flush):
    with open(path, "wb") as f:
        left = size
        while left > 0:
            n = min(left, len(blob))
            f.write(blob[:n])
            left -= n
        if flush:
            f.flush()
            os.fsync(f.fileno())


def run_mode(root, mode, sizes, blob):
    d = os.path.join(root, mode.replace("/", "_"))
    os.mkdir(d)
    t0 = time.time()
    try:
        if mode == "none":
            for i, s in enumerate(sizes):
                write_file(os.path.join(d, "%05d" % i), s, blob, False)
        elif mode == "per-file":
            for i, s in enumerate(sizes):
                write_file(os.path.join(d, "%05d" % i), s, blob, True)
        elif mode.startswith("threads-"):
            nthreads = int(mode.split("-")[1])
            err = []

            def work(k):
                try:
                    for i in range(k, len(sizes), nthreads):
                        write_file(os.path.join(d, "%05d" % i), sizes[i], blob, True)
                except Exception as e:       # report, do not hide
                    err.append(e)
            ts = [threading.Thread(target=work, args=(k,)) for k in range(nthreads)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
            if err:
                raise err[0]
        elif mode == "big-only":
            for i, s in enumerate(sizes):
                write_file(os.path.join(d, "%05d" % i), s, blob, s > BIG_FLUSH_ABOVE)
        elif mode == "volume":
            for i, s in enumerate(sizes):
                write_file(os.path.join(d, "%05d" % i), s, blob, False)
            flush_volume(root)
        return time.time() - t0
    finally:
        shutil.rmtree(d, ignore_errors=True)


def flush_volume(path):
    if hasattr(os, "sync"):
        os.sync()
        return
    import ctypes
    from ctypes import wintypes
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    h = k32.CreateFileW(u"\\\\.\\" + drive, 0x40000000, 3, None, 3, 0, None)   # GENERIC_WRITE, share r/w, OPEN_EXISTING
    if h in (None, wintypes.HANDLE(-1).value):
        raise PermissionError("cannot open volume %s (run as administrator): winerror %d" % (drive, ctypes.get_last_error()))
    try:
        if not k32.FlushFileBuffers(h):
            raise OSError("FlushFileBuffers failed: winerror %d" % ctypes.get_last_error())
    finally:
        k32.CloseHandle(h)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("target")
    ap.add_argument("--small", type=int, default=1500)
    ap.add_argument("--big", type=int, default=32, help="size in MiB of the 2 big files (0 = none)")
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--out", default="flushbench_results.txt")
    a = ap.parse_args()
    if not os.path.isdir(a.target):
        sys.exit("target folder does not exist: %s" % a.target)
    root = os.path.join(a.target, "_flushbench_%d" % os.getpid())
    os.mkdir(root)
    sizes, blob = make_plan(a.small, a.big)
    total = sum(sizes)
    lines = ["target %s | %d files, %.1f MiB | python %s | %s" % (
        a.target, len(sizes), total / 1048576.0, sys.version.split()[0], sys.platform)]
    modes = ["none", "per-file", "threads-4", "threads-8", "threads-16", "big-only", "volume"]
    try:
        for m in modes:
            times = []
            try:
                for _ in range(a.runs):
                    times.append(run_mode(root, m, sizes, blob))
            except Exception as e:
                lines.append("%-10s skipped: %s" % (m, e))
                print(lines[-1])
                continue
            med = statistics.median(times)
            lines.append("%-10s median %7.2f s  (runs: %s)  %6.1f ms/file" % (
                m, med, ", ".join("%.2f" % x for x in times), 1000.0 * med / len(sizes)))
            print(lines[-1])
            sys.stdout.flush()
    finally:
        shutil.rmtree(root, ignore_errors=True)
    lines.append("cleaned up: %s" % (not os.path.exists(root)))
    print(lines[-1])
    here = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
    with open(os.path.join(here, a.out), "w") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
