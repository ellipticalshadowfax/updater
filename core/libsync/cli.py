"""Command-line front end. The Tk launcher will call the library directly; this is for the publisher,
for scripting, and for manual testing."""
import argparse
import os
import sys
import time

from . import adopt, amend, build, check, endpoints, fill, importer, keys, launcher_release, library, notices, pairs, release, request, supersedes
from .errors import LibsyncError


def _mb(n):
    return "%.1f MB" % (n / 1e6)


def _progress_printer(enabled):
    """One-line percentage on stderr, only when asked. Returns a progress(phase, done, total) callback."""
    if not enabled:
        return None
    last = {}

    def cb(phase, done, total):
        pct = 100 if total <= 0 else min(100, int(done * 100 / total))
        if last.get(phase) != pct:
            last[phase] = pct
            sys.stderr.write("\r%s: %d%%" % (phase, pct) + ("\n" if pct == 100 else ""))
            sys.stderr.flush()
    return cb


def cmd_keygen(a):
    pub = keys.generate_key(a.out)
    print("Keep %s OFFLINE. Public key:\n%s" % (a.out, pub))


def cmd_trust(a):
    keys.TrustAnchors(a.root, a.backup_root).save(a.out)
    print("Trust file written:", a.out)


def cmd_delegate(a):
    expires = a.expires if a.expires is not None else int(time.time()) + int(a.days * 86400)
    keys.issue_delegation(a.root_key, a.signing_pub, a.serial, expires, a.out)
    print("Delegation serial %d valid until unix time %d: %s" % (a.serial, expires, a.out))


def cmd_build(a):
    import json
    with open(a.spec, "rb") as f:
        spec = json.loads(f.read().decode("utf-8"))
    prog = None
    if a.progress:
        n = [0]

        def prog(rel, size):
            n[0] += 1
            if n[0] % 500 == 0:
                sys.stderr.write("hashed %d files, now %s\n" % (n[0], rel[:80]))
                sys.stderr.flush()
    stats = {}
    man = build.build_pack(spec, a.source, a.key, a.delegation, a.out, store=not a.manifest_only, progress=prog, workers=a.workers,
                           known_hashes=_read_known_hashes(a.known_hashes) if a.known_hashes else None, stats=stats,
                           **_publisher_fields(a))
    if spec.get("sidecars") or any(isinstance(c, dict) and c.get("sidecars") for c in spec.get("collections", {}).values()):
        print("sidecars: %d linked to a main file, %d left as their own lines" % (stats["sidecars_linked"], stats["sidecars_unlinked"]))
    print("built version %d with %d files%s" % (man["version"], len(man["files"]),
                                                " (manifest only: no files copied)" if a.manifest_only else ""))


def _publisher_fields(a):
    """The build/release keywords for the manifest fields supersedes and notes, from --supersedes, --prev-pack, --notes."""
    if a.supersedes and not a.prev_pack:
        raise LibsyncError("--supersedes needs --prev-pack (the previous pack folder, to read the old hashes from).")
    return dict(supersedes=supersedes.read_pairs(a.supersedes) if a.supersedes else None,
                notes=supersedes.read_notes(a.notes) if a.notes else None, prev_pack=a.prev_pack)


def _read_known_hashes(path):
    """Lines of `<64 hex>  <manifest path>` (sha256sum's layout). Anything else is an error, never skipped."""
    out = {}
    with open(path, "rb") as f:
        for n, line in enumerate(f.read().decode("utf-8").split("\n"), 1):
            if not line:
                continue
            h, sep, p = line.partition("  ")
            if not (sep and p and len(h) == 64 and all(c in "0123456789abcdef" for c in h)):
                raise LibsyncError("%s line %d is not '<sha256>  <path>'" % (path, n))
            out[p] = h
    return out


def cmd_amend(a):
    import json
    with open(a.add, "rb") as f:
        add = json.loads(f.read().decode("utf-8"))
    man = amend.amend_pack(a.pack, add, a.source, a.key, a.out, keys.TrustAnchors.load(a.trust), now=a.now)
    print("amended to version %d with %d files; %s holds the new files only (delegation kept)"
          % (man["version"], len(man["files"]), a.out))


def cmd_pairs(a):
    prev = supersedes.read_prev_manifest(a.prev_pack)
    nxt = supersedes.read_prev_manifest(a.next_pack)
    moves = supersedes.read_pairs(a.moves) if a.moves else None
    rows, unmatched_old, unmatched_new = pairs.suggest(prev, nxt, moves)
    pairs.write_outputs(rows, unmatched_old, unmatched_new, a.out)
    print("proposed %d pairs; %d old and %d new files have no pair; wrote %s and %s"
          % (len(rows), len(unmatched_old), len(unmatched_new), a.out,
             os.path.join(os.path.dirname(a.out) or ".", pairs.UNMATCHED_NAME)))


def cmd_adopt(a):
    n = adopt.adopt_library(a.lib, a.pack, keys.TrustAnchors.load(a.trust), verify=a.verify,
                            progress=_progress_printer(a.progress), refresh=a.refresh)
    print("Adopted %d files at the pack's version. Nothing was copied or changed." % n)


def cmd_endpoints(a):
    """Build and root-sign the server list. Prints no key and no key line."""
    import json
    with open(a.draft, "rb") as f:
        draft = json.loads(f.read(endpoints.MAX_BYTES + 1).decode("utf-8"))
    expires = a.expires if a.expires is not None else int(time.time()) + int(a.days * 86400)
    ids = list(release.default_identifiers()) + list(a.forbid or [])
    got = endpoints.issue_endpoints(a.root_key, draft, a.serial, expires, a.out, keys.TrustAnchors.load(a.trust),
                                    identifiers=ids, scan=release.scan_bytes)
    print("Server list serial %d with %d server(s), signed by the %s key, valid until unix time %d.\n"
          "Copy endpoints.json and endpoints.json.sig from %s into the System collection's source folder, "
          "raise the collection and spec versions, and release as usual."
          % (got.serial, len(got.endpoints), got.signer.replace("_", " "), got.expires, a.out))


def cmd_launcher_release(a):
    """Issue: list a built launcher folder and root-sign the list. verify: check a release the way a client does.
    Prints no key."""
    anchors = keys.TrustAnchors.load(a.trust)
    if a.action == "issue":
        for need in ("root_key", "folder", "version", "serial", "out"):
            if getattr(a, need) is None:
                raise LibsyncError("issue needs --%s." % need.replace("_", "-"))
        expires = a.expires if a.expires is not None else int(time.time()) + int(a.days * 86400)
        ids = list(release.default_identifiers()) + list(a.forbid or [])
        got = launcher_release.issue_release(a.root_key, a.folder, a.version, a.serial, expires, a.out, anchors,
                                             identifiers=ids, scan=release.scan_bytes)
        print("Launcher release %s, serial %d, %d file(s), %s, signed by the %s key, valid until unix time %d.\n"
              "Copy launcher-release.json and launcher-release.json.sig from %s into the System collection's source "
              "folder, put the launcher folder's files where the spec's Launcher collection reads them, raise the "
              "collection and spec versions, and release as usual."
              % (got.version, got.serial, len(got.files), _mb(got.total_bytes), got.signer.replace("_", " "),
                 got.expires, a.out))
        return
    if a.release is None or a.sig is None:
        raise LibsyncError("verify needs --release and --sig.")
    with open(a.release, "rb") as f:
        data = f.read(launcher_release.MAX_BYTES + 1)
    with open(a.sig, "rb") as f:
        sig = f.read(1025)
    got = launcher_release.verify_release(anchors, data, sig, now=a.now, min_serial=a.min_serial)
    print("OK: version %s, serial %d, %d file(s), %s, signed by the %s key, valid until unix time %d."
          % (got.version, got.serial, len(got.files), _mb(got.total_bytes), got.signer.replace("_", " "), got.expires))
    if a.folder:
        have = dict((e.path, e) for e in launcher_release.scan_folder(a.folder))
        diff = [f.path for f in got.files if have.get(f.path) != f]
        print("The folder %s the release." % ("matches" if not diff else "DIFFERS from"))
        for p in diff[:20]:
            print("  differs: " + p)
        return 0 if not diff else 1


def cmd_notice(a):
    """Create or edit notices.json (and, when it holds an address, notices.json.sig) from plain text. Prints no key."""
    if a.remove:
        add = None
    else:
        title = dict((l, getattr(a, "title_" + l)) for l in notices.LANGS if getattr(a, "title_" + l) is not None)
        text = dict((l, getattr(a, "text_" + l)) for l in notices.LANGS if getattr(a, "text_" + l) is not None)
        add = {"id": a.id, "date": a.date, "title": title, "text": text}
        if a.expires:
            add["expires"] = a.expires
        if not (a.id and a.date):
            raise LibsyncError("A notice needs --id and --date (or use --remove ID).")
    anchors = keys.TrustAnchors.load(a.trust) if a.trust else None
    ids = list(release.default_identifiers()) + list(a.forbid or [])
    got = notices.issue_notices(a.out, add=add, remove=a.remove, anchors=anchors, root_key_path=a.root_key,
                                identifiers=ids, scan=release.scan_bytes)
    print("%d notice(s) in %s%s.\nCopy notices.json%s from %s into the System collection's source folder%s, raise the "
          "collection and spec versions, and release as usual."
          % (len(got.notices), os.path.join(a.out, "notices.json"),
             ", signed by the %s key" % got.signer.replace("_", " ") if got.signer else ", no address, so no signature",
             " and notices.json.sig" if got.signer else "", a.out,
             "" if got.signer else " (delete any old notices.json.sig there)"))


def _push_runner(a):
    """Hand the verified pack to server/scripts/push.sh (unchanged). None means build and verify only."""
    if not (a.push or a.local_dest):
        return None
    import os
    import subprocess

    def run(pack):
        script = a.push_script or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                               "..", "..", "server", "scripts", "push.sh")
        env = dict(os.environ)
        if a.local_dest:
            env["PUSH_LOCAL_DIR"] = os.path.abspath(a.local_dest)
        cmd = ["sh", script] + (["-n"] if a.dry_run else []) + [pack]
        if subprocess.call(cmd, env=env) != 0:
            raise LibsyncError("The push step failed. The release is built and verified in %s; "
                               "fix the problem and run push.sh again." % pack)
    return run


def cmd_release(a):
    import json
    with open(a.spec, "rb") as f:
        spec = json.loads(f.read().decode("utf-8"))
    r = release.release(spec, a.source, a.key, a.delegation, keys.TrustAnchors.load(a.trust), a.out,
                        now=a.now, warn_days=a.warn_days, min_serial=a.min_serial,
                        forbid=a.forbid or [], push=_push_runner(a), **_publisher_fields(a))
    for w in r.warnings:
        print("WARNING:", w, file=sys.stderr)
    print("released version %d (%d files), delegation serial %d, %d days left%s"
          % (r.version, r.files, r.serial, r.days_left, "" if r.pushed else "; built and verified, not pushed"))


def cmd_preview(a):
    pv = importer.preview_pack(a.lib, a.pack, keys.TrustAnchors.load(a.trust))
    print("This will add %s (free space: %s)." % (_mb(pv.need_bytes), _mb(pv.free_bytes)))
    if pv.missing_bytes:
        print("%s more is not in this pack and must be downloaded or supplied later." % _mb(pv.missing_bytes))
    print("OK, it fits." if pv.fits else "It does NOT fit: %s more space is needed." % _mb(pv.shortfall))
    return 0 if pv.fits else 1


def cmd_import(a):
    r = importer.import_pack(a.lib, a.pack, keys.TrustAnchors.load(a.trust),
                             progress=_progress_printer(a.progress))
    print("Added %d, replaced %d, reorganized %d, retired %d, still missing %d, skipped (removed by you) %d"
          % (r.added, r.replaced, r.moved, r.retired, len(r.missing), r.skipped_removed))
    if r.deferred:
        print("Waiting for the complete collection: " + ", ".join(r.deferred))
    if r.damaged:
        print("Skipped damaged files: " + ", ".join(r.damaged))
    if not r.adopted_manifest:
        print("This pack was older than your library; it was only used for missing files.")


def cmd_request(a):
    request.write_request(a.lib, a.out, types=a.types or [], langs=a.langs or [],
                          collections=a.collections or [], max_bytes=int(a.max_gb * 1e9))
    print("Request saved to", a.out)


def cmd_fill(a):
    anchors = keys.TrustAnchors.load(a.trust)
    if not a.yes:
        pv = fill.preview_fill(a.lib, a.request, anchors, out_dir=a.out)
        print("This will make a pack of %s (free space where it is written: %s)." % (_mb(pv.send_bytes), _mb(pv.free_bytes)))
        if not pv.fits:
            print("It does NOT fit: %s more space is needed." % _mb(pv.shortfall))
            return 1
        print("OK, it fits.")
    report = fill.fill_pack(a.lib, a.request, a.out, anchors, progress=_progress_printer(a.progress))
    for cid, r in sorted(report.items()):
        print("%s: %s (%d/%d) %s" % (cid, r["status"], r["sent"], r["needed"], ",".join(r["reasons"])))


def cmd_remove(a):
    print("Freed", _mb(library.remove_files(a.lib, a.paths)))


def cmd_remove_collection(a):
    print("Freed", _mb(library.remove_collection(a.lib, a.collection)))


def cmd_restore(a):
    library.restore_files(a.lib, a.paths)
    print("Restored; the files will come back with the next update or pack.")


def cmd_status(a):
    for cid, c in library.library_status(a.lib).items():
        print("%s: have %s of %s, removed by you %s" % (cid, _mb(c["have_bytes"]), _mb(c["total_bytes"]),
                                                       _mb(c["removed_bytes"])))


CHECK_HELP = (
    "How thoroughly to check (default --quick). --quick: names and sizes only, reads no file; finds missing and "
    "cut-short files in seconds but cannot see a changed byte. --sample [PERCENT]: quick, plus the content of a "
    "random share (default 5 percent) of the files is hashed; flipped bytes elsewhere stay unseen. --full: every "
    "file is hashed against its record; the only mode that proves the bytes, and it takes hours on a slow USB "
    "drive. --resume: full, but skips files an earlier --resume run verified, if their size and modified time "
    "are unchanged (kept in .library/check-state.json). Quick and sample do not prove the bytes.")


def _check_args(a):
    """Kwargs for check.verify_library from the check flags; quick unless told otherwise."""
    if a.resume or a.full:
        return dict(mode="full", resume=bool(a.resume))
    if a.sample is not None:
        if not 0 < a.sample <= 100:
            raise LibsyncError("--sample takes a percentage between 0 and 100.")
        return dict(mode="sample", sample=a.sample / 100.0)
    return dict(mode="quick")


def _print_check(r):
    print("Check mode: %s." % r.mode)
    print("Checked %d files (%s): %d fine, %d damaged, %d missing." % (
        r.checked_files, _mb(r.checked_bytes), r.ok, len(r.damaged), len(r.missing)))
    if r.mode != "quick":
        print("Read and hashed %d files (%s)%s." % (r.hashed_files, _mb(r.hashed_bytes),
              ", %d already verified earlier were skipped" % r.skipped_verified if r.skipped_verified else ""))
    if r.mode == "quick":
        print("This was a quick check (names and sizes only): the contents of the files were not read, so the "
              "bytes are not proven. Use --sample or --full to look inside.")
    elif r.mode == "sample":
        print("This was a sample check: only some files were read, so the bytes of the others are not proven. "
              "Use --full to prove them all.")
    for d in r.damaged:
        print("  damaged: " + d["path"])
    for m in r.missing:
        print("  missing: " + m["path"])
    if r.extra:
        print("%d other file(s) are not managed by the updater and will not be touched." % len(r.extra))


def cmd_check(a):
    r = check.verify_library(a.lib, keys.TrustAnchors.load(a.trust), progress=_progress_printer(a.progress),
                             **_check_args(a))
    _print_check(r)
    return 0 if r.clean else 1


def cmd_repair(a):
    anchors = keys.TrustAnchors.load(a.trust)
    r = check.verify_library(a.lib, anchors, progress=_progress_printer(a.progress), **_check_args(a))
    _print_check(r)
    if r.clean:
        return 0
    if not a.yes:
        print("Nothing was changed. Damaged files would be kept beside the original as .yours (%s) and "
              "%s would need to come back with the next update or pack. Run again with --yes to repair."
              % (_mb(r.damaged_bytes), _mb(r.resupply_bytes)))
        return 1
    res = check.repair_library(a.lib, r)
    print("Repaired: %d kept aside as .yours, %d dropped from the records, %d skipped (changed again)."
          % (res.set_aside, res.dropped, len(res.skipped)))
    print("The missing files will come back with the next update or pack.")


_PUBLISHER_FLAGS = (
    (("--supersedes",), dict(default=None, help="file of old,new path pairs (JSON or CSV): files the new release replaces")),
    (("--prev-pack",), dict(default=None, help="the previous pack folder (its manifest gives the old files' hashes)")),
    (("--notes",), dict(default=None, help="JSON file {language: text}: a short note shown with the update")))


def build_parser():
    ap = argparse.ArgumentParser(prog="libsync")
    sp = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, *args):
        s = sp.add_parser(name)
        for flags, kw in args:
            s.add_argument(*flags, **kw)
        s.set_defaults(f=fn)
        return s

    req = lambda *f, **k: (f, dict(required=True, **k))
    add("keygen", cmd_keygen, ((("out",), {})))
    add("trust", cmd_trust, req("--root"), req("--backup-root"), (("out",), {}))
    s = add("delegate", cmd_delegate, req("--root-key"), req("--signing-pub"), req("--serial", type=int),
            req("--out"), (("--days",), dict(type=float, default=365)),
            (("--expires",), dict(type=int, default=None, help="unix time; overrides --days")))
    add("build", cmd_build, req("--spec"), req("--source"), req("--key"), req("--delegation"), req("--out"),
        (("--manifest-only",), dict(action="store_true", help="hash and sign only; copy nothing into store/")),
        (("--workers",), dict(type=int, default=1, help="hash this many files at once")),
        (("--known-hashes",), dict(default=None, help="file of '<sha256>  <manifest path>' lines computed elsewhere")),
        (("--progress",), dict(action="store_true", help="progress lines on stderr")),
        *_PUBLISHER_FLAGS)
    add("amend", cmd_amend, req("--pack"), req("--add"), req("--source"), req("--key"), req("--trust"), req("--out"),
        ((("--now",)), dict(type=int, default=None, help="unix time for the expiry check (tests)")))
    add("adopt", cmd_adopt, req("--lib"), req("--pack"), req("--trust"),
        (("--verify",), dict(action="store_true", help="also hash every file (slow on a big drive)")),
        (("--refresh",), dict(action="store_true", help="a newer release of files already on the drive; replaces the records")),
        (("--progress",), dict(action="store_true", help="show a percentage on stderr")))
    add("release", cmd_release, req("--spec"), req("--source"), req("--key"), req("--delegation"),
        req("--trust"), req("--out"), (("--warn-days",), dict(type=int, default=30)),
        (("--min-serial",), dict(type=int, default=0)), (("--now",), dict(type=int, default=None)),
        (("--forbid",), dict(action="append", help="a name that must not appear anywhere in the pack")),
        (("--push",), dict(action="store_true", help="push with server/scripts/push.sh (PI_HOST etc. from env)")),
        (("--local-dest",), dict(default=None, help="push into this local folder instead (test mode)")),
        (("--dry-run",), dict(action="store_true")), (("--push-script",), dict(default=None)), *_PUBLISHER_FLAGS)
    add("endpoints", cmd_endpoints, req("--draft"), req("--root-key"), req("--trust"), req("--serial", type=int),
        req("--out"), ((("--days",)), dict(type=float, default=180)),
        ((("--expires",)), dict(type=int, default=None, help="unix time; overrides --days")),
        ((("--forbid",)), dict(action="append", help="a name that must not appear in the list")))
    add("launcher-release", cmd_launcher_release, ((("action",)), dict(choices=("issue", "verify"))),
        req("--trust"), (((("--root-key",))), dict(default=None)), ((("--folder",)), dict(default=None)),
        (((("--version",))), dict(default=None)), ((("--serial",)), dict(type=int, default=None)),
        ((("--out",)), dict(default=None)), ((("--days",)), dict(type=float, default=180)),
        ((("--expires",)), dict(type=int, default=None, help="unix time; overrides --days")),
        ((("--release",)), dict(default=None)), ((("--sig",)), dict(default=None)),
        ((("--now",)), dict(type=int, default=None)), ((("--min-serial",)), dict(type=int, default=0)),
        ((("--forbid",)), dict(action="append", help="a name that must not appear in the release list")))
    add("notice", cmd_notice, req("--out"), ((("--id",)), dict(default=None)), (("--date",), dict(default=None)),
        (("--expires",), dict(default=None, help="last day it is shown, YYYY-MM-DD")),
        (("--title-en",), dict(default=None)), (("--text-en",), dict(default=None)),
        (("--title-es",), dict(default=None)), (("--text-es",), dict(default=None)),
        (("--remove",), dict(default=None, help="remove the notice with this id")),
        (("--root-key",), dict(default=None, help="needed when the notice holds an address")),
        (("--trust",), dict(default=None)),
        (("--forbid",), dict(action="append", help="a name that must not appear in the notice")))
    add("pairs", cmd_pairs, req("--prev-pack"), req("--next-pack"), req("--out"),
        (("--moves",), dict(default=None, help="CSV or JSON of old,new rows you already know: they win over the name guess")))
    add("preview", cmd_preview, req("--lib"), req("--pack"), req("--trust"))
    prog = (("--progress",), dict(action="store_true", help="show a percentage on stderr"))
    add("import", cmd_import, req("--lib"), req("--pack"), req("--trust"), prog)
    add("request", cmd_request, req("--lib"), req("--out"), (("--types",), dict(nargs="*")),
        (("--langs",), dict(nargs="*")), (("--collections",), dict(nargs="*")),
        (("--max-gb",), dict(type=float, default=32)))
    add("fill", cmd_fill, req("--lib"), req("--request"), req("--out"), req("--trust"), prog,
        (("--yes",), dict(action="store_true", help="skip the size preview (for scripts)")))
    add("remove", cmd_remove, req("--lib"), (("paths",), dict(nargs="+")))
    add("remove-collection", cmd_remove_collection, req("--lib"), (("collection",), {}))
    add("restore", cmd_restore, req("--lib"), (("paths",), dict(nargs="+")))
    add("status", cmd_status, req("--lib"))
    modes = (((("--quick",)), dict(action="store_true", help="names and sizes only, no reading (the default)")),
             ((("--sample",)), dict(nargs="?", const=5.0, default=None, type=float, metavar="PERCENT",
                                    help="quick, plus hash a random PERCENT of the files (default 5)")),
             ((("--full",)), dict(action="store_true", help="hash every file")),
             ((("--resume",)), dict(action="store_true", help="full, skipping files verified by an earlier run")))
    add("check", cmd_check, req("--lib"), req("--trust"), prog, *modes).description = CHECK_HELP
    rp = add("repair", cmd_repair, req("--lib"), req("--trust"), prog, *modes,
        (("--yes",), dict(action="store_true", help="apply the repair (otherwise only show what it would do)")))
    rp.description = CHECK_HELP
    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        return a.f(a) or 0
    except LibsyncError as e:
        print(str(e), file=sys.stderr)
        return 1
