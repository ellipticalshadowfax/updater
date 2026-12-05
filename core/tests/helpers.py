"""Shared fixtures: scratch trees, keys, publisher helpers. Tests only; never imported by the library."""
import hashlib
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
SAMPLES = os.path.join(os.path.dirname(CORE), "samples")
if CORE not in sys.path:
    sys.path.insert(0, CORE)

from nacl.signing import SigningKey  # noqa: E402

from libsync import build, importer, keys  # noqa: E402

NOW = 1700000000
YEAR = 365 * 86400

HIST = "placeholder-history-en"
HIST_ES = "placeholder-history-es"
ATLAS = "placeholder-atlas"
AUDIO = "placeholder-audio"
VIDEO = "placeholder-video-480p"

ROME = "Books/History/ancient/rome.txt"
GREECE = "Books/History/ancient/greece.txt"
WW2 = "Books/History/modern/ww2.txt"
ROMA = "Libros/Historia/antigua/roma.txt"
ATLAS1 = "Data/Atlas/atlas-part1.bin"
ATLAS2 = "Data/Atlas/atlas-part2.bin"
TALK = "Audio/Talks/talk.mp3"
INTRO = "Video/480p/intro.mp4"
LESSON = "Video/480p/lesson.mp4"
SYSTEM = "placeholder-system"
BRIDGES_FILE = "System/bridges.json"
ALL_PATHS = [ROME, GREECE, WW2, ROMA, ATLAS1, ATLAS2, TALK, INTRO, LESSON, BRIDGES_FILE]
BRIDGES_SIZE = os.path.getsize(os.path.join(SAMPLES, "source", SYSTEM, "bridges.json"))
# the sample has 10 managed files (9 until the System collection was added); _priority.json is build metadata, not content


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write(path, data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def read(path):
    with open(path, "rb") as f:
        return f.read()


def snapshot(root):
    """{relpath: sha256 | None for directories}, covering everything including .library. The update report
    (_Removed/WHAT CHANGED.txt) is left out: an import that was interrupted and recovered does not write one."""
    out = {}
    for dp, dns, fns in os.walk(root):
        for n in dns:
            full = os.path.join(dp, n)
            out[os.path.relpath(full, root).replace(os.sep, "/") + "/"] = None
        for n in fns:
            full = os.path.join(dp, n)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if rel == "_Removed/WHAT CHANGED.txt":
                continue
            out[rel] = sha(read(full))
    if "_Removed/" in out and not any(k.startswith("_Removed/") and k != "_Removed/" for k in out):
        del out["_Removed/"]            # only the report was in it
    return out


def nothing_retired(lib):
    """True when _Removed/ is absent or holds only the update report."""
    d = os.path.join(lib, "_Removed")
    return not os.path.isdir(d) or os.listdir(d) == ["WHAT CHANGED.txt"] or not os.listdir(d)


def content_files(root):
    """Snapshot without .library bookkeeping."""
    return {k: v for k, v in snapshot(root).items() if not k.startswith(".library")}


def can_symlink(tmp):
    try:
        os.symlink(tmp, os.path.join(tmp, "probe-link"))
        os.remove(os.path.join(tmp, "probe-link"))
        return True
    except (OSError, NotImplementedError, AttributeError):
        return False


class Env(object):
    """One test's world: keys, trust anchors, a source tree, and publisher shortcuts."""

    def __init__(self, test):
        self.test = test
        self.tmp = tempfile.mkdtemp(prefix="libsync-")
        test.addCleanup(shutil.rmtree, self.tmp, True)
        self.n = 0
        self.key = {}
        self.pub = {}
        for name in ("root", "backup", "signing", "rogue", "rogue_root"):
            self.key[name] = self.path("keys", name + ".key")
            self.pub[name] = keys.generate_key(self.key[name])
        self.anchors = keys.TrustAnchors(self.pub["root"], self.pub["backup"])
        self.deleg = self.issue(name="default")

    def path(self, *parts):
        return os.path.join(self.tmp, *parts)

    def uniq(self, prefix):
        self.n += 1
        return self.path("%s%d" % (prefix, self.n))

    def issue(self, signer="root", signing="signing", serial=1, expires=None, name=None):
        out = os.path.join(self.uniq("deleg-") if name is None else self.path("deleg-" + name),
                           "delegation.json")
        keys.issue_delegation(self.key[signer], self.pub[signing], serial,
                              NOW + YEAR if expires is None else expires, out)
        return out

    def source(self):
        dst = self.uniq("src")
        shutil.copytree(os.path.join(SAMPLES, "source"), dst)
        return dst

    def spec(self, version=1):
        with open(os.path.join(SAMPLES, "spec.json")) as f:
            spec = json.load(f)
        spec["version"] = version
        return spec

    def build(self, source=None, spec=None, version=1, signing="signing", deleg=None, out=None):
        spec = spec or self.spec(version)
        spec["version"] = version
        out = out or self.uniq("pack")
        build.build_pack(spec, source or self.source(), self.key[signing], deleg or self.deleg, out)
        return out

    def lib(self):
        d = self.uniq("lib")
        os.makedirs(d)
        return d

    def do_import(self, lib, pack, **kw):
        kw.setdefault("now", NOW)
        return importer.import_pack(lib, pack, self.anchors, **kw)

    def installed(self, version=1, source=None):
        """A library with the sample imported; returns (lib, pack)."""
        pack = self.build(source=source, version=version)
        lib = self.lib()
        self.do_import(lib, pack)
        return lib, pack

    def manifest(self, pack):
        return json.loads(read(os.path.join(pack, "manifest.json")).decode("utf-8"))

    def entry(self, pack, path):
        for e in self.manifest(pack)["files"]:
            if e["path"] == path:
                return e
        raise KeyError(path)

    def rewrite_manifest(self, pack, fn, signer="signing"):
        """Edit a built pack's manifest with fn(dict) and re-sign it with a trusted-chain key."""
        man = self.manifest(pack)
        fn(man)
        data = json.dumps(man, sort_keys=True, separators=(",", ":")).encode("utf-8")
        write(os.path.join(pack, "manifest.json"), data)
        sig = SigningKey(read(self.key[signer])).sign(data).signature
        write(os.path.join(pack, "manifest.json.sig"), sig)
        return pack

    def clone(self, d):
        dst = self.uniq("copy")
        shutil.copytree(d, dst, symlinks=True)
        return dst


def tamper(path):
    data = bytearray(read(path))
    data[len(data) // 2] ^= 0x01
    write(path, bytes(data))
