"""Optional block hashes: early detection of bad data while a big file downloads.

A manifest file entry MAY carry `bs` (block size in bytes) and `bh` (hex SHA-256 of that file's block-list
file). The block list lives at /blocks/<file hash> on the server (never in packs for USB or friends): the
first TAG_SIZE bytes of the SHA-256 of each block, in order, the last block short. Only files larger than
`bs` get the fields. The whole-file SHA-256 stays the authority; block checking is best effort.
"""
import hashlib

from .util import HEX64

BLOCK_SIZE = 2 << 20          # 2 MiB
TAG_SIZE = 16


def block_count(size, bs):
    return (size + bs - 1) // bs


def tag(data):
    return hashlib.sha256(data).digest()[:TAG_SIZE]


def hash_and_tags(path, bs, sink=None):
    """(whole-file sha256 hex, block list bytes) in one pass over the file. sink (optional, anything with
    write(bytes)) receives every block as it is read, so a caller can copy the file in that same pass."""
    whole, out = hashlib.sha256(), []
    with open(path, "rb") as f:
        while True:
            data = f.read(bs)
            if not data:
                break
            whole.update(data)
            out.append(tag(data))
            if sink is not None:
                sink.write(data)
    return whole.hexdigest(), b"".join(out)


def fields(entry):
    """(bs, bh) for a manifest file entry whose optional fields are well formed and make sense, else None."""
    bs, bh = entry.get("bs"), entry.get("bh")
    if type(bs) is not int or bs < 1 or not (isinstance(bh, str) and HEX64.match(bh)):
        return None
    if entry["size"] <= bs:
        return None
    return bs, bh


def check_list(data, size, bs, bh):
    """True only if `data` is the right length for the file and hashes to the manifest's `bh`."""
    if not isinstance(data, bytes) or type(bs) is not int or bs < 1:
        return False
    if len(data) != block_count(size, bs) * TAG_SIZE:
        return False
    return hashlib.sha256(data).hexdigest() == bh
