#!/usr/bin/env python3
"""Audit files and commit metadata for personal or private details before they are pushed.

    python tools/audit_pii.py --all            scan every tracked file
    python tools/audit_pii.py --staged         scan what is staged
    python tools/audit_pii.py --range A..B     scan files changed in A..B and the authors of those commits

Generic patterns are built in (home-directory paths, LAN addresses, real-looking onion addresses, e-mail addresses,
key blocks, access tokens). Personal terms (your name, host names, domains, catalogue titles) go one per line, as
regular expressions, in an untracked `.pii-terms` file at the repository root; it is git-ignored. A line containing `pii-ok` is skipped (reviewed false
positive). Exit status 1 means something was found. Python 3.8 compatible, standard library only.
"""
import os
import re
import subprocess
import sys

ROOT = subprocess.check_output(["git", "rev-parse", "--show-toplevel"], universal_newlines=True).strip()
ZERO = "0" * 40

PATTERNS = [
    ("home path", re.compile(r"(?:/home/|/Users/)(?!pubuser\b|user\b|you\b|name\b|username\b|example\b)[A-Za-z0-9._-]+|[A-Za-z]:\\Users\\(?!Public\b|user\b|you\b)[A-Za-z0-9._-]+")),
    ("LAN address", re.compile(r"\b(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b")),
    ("onion address", re.compile(r"\b(?!abcdefghijklmnopqrstuvwxyz)[a-z2-7]{56}\.onion\b")),
    ("e-mail", re.compile(r"\b[A-Za-z0-9._%+-]+@(?!users\.noreply\.github\.com\b|example\.(?:com|org|net)\b|openssh\.com\b|libssh\.org\b)[A-Za-z0-9.-]+\.(?!service\b|socket\b|timer\b|d\b)[A-Za-z]{2,}\b")),
    ("private key block", re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----")),
    ("access token", re.compile(r"\b(?:ghp_|github_pat_|gho_|AKIA|xox[bp]-)[A-Za-z0-9_-]{10,}")),
]
BAD_NAMES = re.compile(r"(?:^|/)(?:\.env[^/]*|.*\.key|id_(?:rsa|ed25519)|hs_ed25519_secret_key|.*\.pem)$")
ALLOWED_AUTHOR = re.compile(r"@users\.noreply\.github\.com>?$|^noreply@")


def git(*args):
    return subprocess.check_output(("git",) + args, cwd=ROOT, universal_newlines=True, errors="replace")


def local_terms():
    path = os.path.join(ROOT, ".pii-terms")
    out = []
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#"):
                out.append(("personal term", re.compile(line, re.I)))
    return out


def scan_text(name, text, rules, hits):
    for n, line in enumerate(text.splitlines(), 1):
        if "pii-ok" in line:  # reviewed false positive, e.g. a test input that must be rejected
            continue
        for label, rx in rules:
            m = rx.search(line)
            if m:
                hits.append("%s:%d: %s: %s" % (name, n, label, m.group(0)))


def scan_files(names, show, rules, hits):
    for name in sorted(set(names)):
        if BAD_NAMES.search(name):
            hits.append("%s: file name looks like a secret or key file" % name)
            continue
        raw = show(name)
        if raw is None or b"\0" in raw[:4096]:
            continue
        scan_text(name, raw.decode("utf-8", "replace"), rules, hits)


def blob_at(rev):
    def show(name):
        try:
            return subprocess.check_output(["git", "show", "%s:%s" % (rev, name)], cwd=ROOT, stderr=subprocess.DEVNULL)
        except subprocess.CalledProcessError:
            return None
    return show


def worktree(name):
    p = os.path.join(ROOT, name)
    return open(p, "rb").read() if os.path.isfile(p) else None


def main(argv):
    rules = PATTERNS + local_terms()
    hits = []
    if argv[:1] == ["--all"]:
        scan_files(git("ls-files").splitlines(), worktree, rules, hits)
    elif argv[:1] == ["--staged"]:
        scan_files(git("diff", "--cached", "--name-only", "--diff-filter=ACMR").splitlines(), blob_at(""), rules, hits)
    elif argv[:1] == ["--range"] and len(argv) == 2:
        rng = argv[1]
        end = rng.split("..")[-1]
        if rng.startswith(ZERO + ".."):
            rng = end
        names = git("diff", "--name-only", "--diff-filter=ACMR", rng).splitlines() if ".." in rng else git("ls-tree", "-r", "--name-only", rng).splitlines()
        scan_files(names, blob_at(end), rules, hits)
        for line in git("log", "--format=%H%x09%an <%ae>%x09%cn <%ce>%x09%s", rng).splitlines():
            sha, author, committer, subject = line.split("\t", 3)
            for who in (author, committer):
                if not ALLOWED_AUTHOR.search(who):
                    hits.append("commit %s: identity %s" % (sha[:8], who))
            scan_text("commit %s message" % sha[:8], subject, rules, hits)
    else:
        print(__doc__)
        return 2
    for h in hits:
        print(h)
    print("%d finding(s)" % len(hits))
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
