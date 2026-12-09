import hashlib
import json
import os
import re

from .errors import InvalidPack

HEX64 = re.compile(r"^[0-9a-f]{64}$")
HEX16 = re.compile(r"^[0-9a-f]{16}$")
JSON_LIMIT = 64 << 20


def sha256_file(path, on_chunk=None):
    """on_chunk(n) is called after each 1 MiB chunk (n = bytes just read); raising from it cancels."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            if on_chunk:
                on_chunk(len(chunk))
    return h.hexdigest()


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def read_bytes(path, limit=JSON_LIMIT):
    try:
        if os.path.getsize(path) > limit:
            raise InvalidPack("A file is unexpectedly large: " + os.path.basename(path))
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        raise InvalidPack("A required file is missing or unreadable: " + os.path.basename(path))


def _fsync_dir(path):
    try:
        fd = os.open(path or ".", os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write(path, data):
    """Write bytes so that readers see either the old file or the complete new one."""
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _fsync_dir(d)


def copy_file(src, dst, atomic=False, sync=True, digest=None, on_chunk=None):
    """sync=False skips the fsync: the caller makes the data durable itself (one os.sync() for a whole batch).
    digest: a hashlib object fed with every chunk as it streams (hash while copy, one read of the source).
    on_chunk(n): called after each 1 MiB chunk; raising from it cancels (the partial dst is left for the caller)."""
    d = os.path.dirname(dst)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = dst + ".tmp" if atomic else dst
    with open(src, "rb") as fin, open(tmp, "wb") as fout:
        for chunk in iter(lambda: fin.read(1 << 20), b""):
            fout.write(chunk)
            if digest is not None:
                digest.update(chunk)
            if on_chunk:
                on_chunk(len(chunk))
        fout.flush()
        if sync:
            os.fsync(fout.fileno())
    if atomic:
        os.replace(tmp, dst)
