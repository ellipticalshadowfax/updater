"""Publisher-side streaming copy: read a file once, hash it while copying, and keep the durability rule cheap.

Rule: data must be on disk before the manifest that names it is written. Files above FSYNC_ABOVE are fsynced one by
one; for the many small files one os.sync() before the manifest is enough where it exists (POSIX). Where it does
not (Windows) every file is fsynced, as before.
"""
import hashlib
import os

from . import blocks

FSYNC_ABOVE = 1 << 20
CHUNK = 1 << 20
HAS_SYNC = hasattr(os, "sync")


def copy_hashing(src, tmp, sync_each, hash_it=True, bs=None):
    """Copy src to tmp (made if needed, never renamed here) in one read of src. Returns (sha256 hex or None, block
    list bytes or None): the hash only when hash_it, the block list only when bs is given (that implies the hash).
    The file is fsynced when sync_each or when it is larger than FSYNC_ABOVE."""
    whole, lst, size = None, None, 0
    with open(tmp, "wb") as fout:
        if bs:
            whole, lst = blocks.hash_and_tags(src, bs, sink=fout)
        else:
            h = hashlib.sha256() if hash_it else None
            with open(src, "rb") as fin:
                for chunk in iter(lambda: fin.read(CHUNK), b""):
                    if h is not None:
                        h.update(chunk)
                    fout.write(chunk)
            whole = h.hexdigest() if h is not None else None
        fout.flush()
        size = fout.tell()
        if sync_each or size > FSYNC_ABOVE:
            os.fsync(fout.fileno())
    return whole, lst


def sync_all(use_sync):
    """The one flush before the manifest: os.sync() when use_sync (the small files were not fsynced one by one)."""
    if use_sync:
        os.sync()
