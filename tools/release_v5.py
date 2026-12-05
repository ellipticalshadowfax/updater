#!/usr/bin/env python3
"""Small publisher helpers for the v5 release (docs/operator-runbook.md, "Release v5 and the first hop"). No keys, no network.

    release_v5.py merge-spec --spec spec.json --add samples/release-inputs/launcher-collection.json --out SPEC
        copy of the spec with the extra collections added (refuses an id that already exists; never overwrites --out)
    release_v5.py online-bridges --online <DRIVE>/online.json --bridges samples/release-inputs/online-bridges-snippet.json
        sets the "bridges" key of a drive's online.json in place (writes a temp file and renames; prints nothing from it)
    release_v5.py summary MANIFEST.json
        files per collection, default flags, thumbnails left (exit 1 if any), files with a sidecar link
    release_v5.py leak-scan FILE... [--forbid NAME ...]
        exit 1 if this machine's user or host name or a --forbid name occurs in a file
"""
import argparse
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.join(os.path.dirname(HERE), "core")
if CORE not in sys.path:
    sys.path.insert(0, CORE)


THUMB_MARKERS = (".thumbnails", "@__thumb")      # thumbnail folders that must not be published


class HelperError(Exception):
    pass


def _load(path):
    with open(path, "rb") as f:
        return json.loads(f.read().decode("utf-8"))


def merge_spec(spec_path, add_path, out_path):
    spec, add = _load(spec_path), _load(add_path)
    extra = add.get("collections") if isinstance(add, dict) else None
    if not isinstance(extra, dict) or not extra:
        raise HelperError("%s has no collections to add." % add_path)
    dup = sorted(set(extra) & set(spec.get("collections", {})))
    if dup:
        raise HelperError("The spec already has collection(s): %s" % ", ".join(dup))
    if os.path.lexists(out_path):
        raise HelperError("%s already exists; this tool never overwrites." % out_path)
    spec.setdefault("collections", {}).update(extra)
    with open(out_path, "w") as f:
        json.dump(spec, f, indent=2)
        f.write("\n")
    return sorted(extra)


def online_bridges(online_path, bridges_path):
    settings = _load(online_path)
    snip = _load(bridges_path)
    bridges = snip.get("bridges") if isinstance(snip, dict) else None
    if not (isinstance(settings, dict) and isinstance(bridges, dict) and bridges):
        raise HelperError("online.json must be an object and the snippet must hold a \"bridges\" object.")
    from fetch import bridges as bridges_mod
    for t, lines in bridges.items():
        if t not in bridges_mod.TRANSPORTS or not isinstance(lines, list):
            raise HelperError("The snippet's bridge list for %r is not usable." % t)
        for ln in lines:
            if not (isinstance(ln, str) and ln.split(" ", 1)[0] == t):
                raise HelperError("A %s line does not start with its transport name." % t)
    settings["bridges"] = bridges
    tmp = online_path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(settings, f, indent=2)
        f.write("\n")
    os.replace(tmp, online_path)
    return dict((t, len(v)) for t, v in sorted(bridges.items()))


def summary(manifest_path):
    man = _load(manifest_path)
    per = collections.Counter(e["col"] for e in man["files"])
    rows = []
    for cid in sorted(man["collections"]):
        c = man["collections"][cid]
        rows.append((per.get(cid, 0), cid, bool(c.get("default")), c.get("dest")))
    thumbs = sum(1 for e in man["files"] if any(m in e["path"].lower() for m in THUMB_MARKERS))
    return {"version": man.get("version"), "files": len(man["files"]), "rows": rows, "thumbnails": thumbs,
            "linked": sum(1 for e in man["files"] if e.get("with"))}


def leak_scan(paths, forbid):
    from libsync import release
    ids = list(release.default_identifiers()) + [x for x in forbid if len(x) >= 3]
    hits = []
    for p in paths:
        with open(p, "rb") as f:
            if release.scan_bytes(f.read(), ids):
                hits.append(p)
    return hits


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("merge-spec")
    p.add_argument("--spec", required=True)
    p.add_argument("--add", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("online-bridges")
    p.add_argument("--online", required=True)
    p.add_argument("--bridges", required=True)
    p = sub.add_parser("summary")
    p.add_argument("manifest")
    p = sub.add_parser("leak-scan")
    p.add_argument("files", nargs="+")
    p.add_argument("--forbid", action="append", default=[])
    a = ap.parse_args(argv)
    try:
        if a.cmd == "merge-spec":
            print("Added %s to %s." % (", ".join(merge_spec(a.spec, a.add, a.out)), a.out))
        elif a.cmd == "online-bridges":
            print("bridges set: %s" % ", ".join("%s %d" % kv for kv in online_bridges(a.online, a.bridges).items()))
        elif a.cmd == "summary":
            s = summary(a.manifest)
            for n, cid, default, dest in s["rows"]:
                print("%6d  %-24s %-8s %s" % (n, cid, "default" if default else "", dest))
            print("version %s, %d files, %d with a sidecar link; thumbnails left: %d" % (s["version"], s["files"], s["linked"], s["thumbnails"]))
            return 1 if s["thumbnails"] else 0
        elif a.cmd == "leak-scan":
            hits = leak_scan(a.files, a.forbid)
            print("LEAK in: %s" % ", ".join(hits) if hits else "clean")
            return 1 if hits else 0
        else:
            ap.print_help()
            return 2
    except (HelperError, OSError, ValueError) as e:
        print("Nothing was changed: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
