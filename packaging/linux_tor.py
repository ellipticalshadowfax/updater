"""Put the Linux Tor Expert Bundle into a kit folder, for running the launcher on Linux.

    python packaging/linux_tor.py <KIT_FOLDER>

Downloads the bundle, checks it against the pinned SHA-256 (from Tor's sha256sums-signed-build.txt), and copies it to
<KIT_FOLDER>/Tor/ (tor, its libraries, pluggable_transports/lyrebird and conjure-client). Standard library only. Bump TOR_VERSION and
TOR_BUNDLE_SHA256 together, with the Windows pins in .github/workflows/build-windows.yml.
"""
import hashlib
import os
import shutil
import sys
import tarfile
import tempfile
import urllib.request

TOR_VERSION = "16.0.3"
TOR_BUNDLE_SHA256 = "a3fae0d3c263b81ba09e3446bd2af92bc9f8f6edf5bd8f16ab666c6140dc29f7"
_NAME = "tor-expert-bundle-linux-x86_64-%s.tar.gz" % TOR_VERSION
# the current release lives on dist.; once a newer one is out, this one moves to the archive
URLS = ("https://dist.torproject.org/torbrowser/%s/%s" % (TOR_VERSION, _NAME),
        "https://archive.torproject.org/tor-package-archive/torbrowser/%s/%s" % (TOR_VERSION, _NAME))


def main(argv):
    if len(argv) != 2:
        print("Usage: linux_tor.py <KIT_FOLDER>")
        return 2
    dest = os.path.join(os.path.abspath(argv[1]), "Tor")
    with tempfile.TemporaryDirectory() as tmp:
        tgz = os.path.join(tmp, "bundle.tar.gz")
        for url in URLS:
            print("Downloading", url)
            try:
                urllib.request.urlretrieve(url, tgz)
                break
            except OSError as e:
                print("  failed:", e)
        else:
            print("FAILED: could not download the bundle")
            return 1
        with open(tgz, "rb") as f:
            got = hashlib.sha256(f.read()).hexdigest()
        if got != TOR_BUNDLE_SHA256:
            print("FAILED: checksum %s is not the pinned one" % got)
            return 1
        with tarfile.open(tgz) as t:
            for m in t.getmembers():
                if m.name.startswith(("/", "..")) or ".." in m.name.split("/"):
                    print("FAILED: unsafe path in the bundle:", m.name)
                    return 1
            t.extractall(tmp)
        src = os.path.join(tmp, "tor")
        if not os.path.isfile(os.path.join(src, "tor")):
            print("FAILED: the bundle has no tor/tor")
            return 1
        shutil.rmtree(dest, ignore_errors=True)
        os.makedirs(os.path.join(dest, "pluggable_transports"))
        for n in os.listdir(src):                     # tor and its libraries; no docs (check_build.py refuses them)
            if n == "tor" or n.endswith(".so") or ".so." in n:
                shutil.copy2(os.path.join(src, n), os.path.join(dest, n))
        for n in ("lyrebird", "conjure-client"):
            shutil.copy2(os.path.join(src, "pluggable_transports", n), os.path.join(dest, "pluggable_transports", n))
    for root, _dirs, files in os.walk(dest):
        for n in files:
            if n in ("tor", "lyrebird", "conjure-client", "snowflake-client"):
                os.chmod(os.path.join(root, n), 0o755)
    print("OK: Tor %s installed in %s" % (TOR_VERSION, dest))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
