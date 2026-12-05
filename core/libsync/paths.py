"""NTFS-safe relative path validation. Library paths are '/'-separated and relative to the library root.

Rejected: traversal, absolute/drive/UNC forms, backslashes, NTFS stream colons, Windows reserved
characters and device names, trailing dots/spaces, control/format characters (incl. bidi overrides),
over-long names, case-insensitive collisions, and names that clash with our own bookkeeping
(.library*, _Removed, *.yours).
"""
import os
import unicodedata

from .errors import ImportConflict, UnsafePath

META = ".library"
REMOVED = "_Removed"
CONFLICT_SUFFIX = ".yours"
MAX_COMPONENT = 255          # UTF-16 units, NTFS limit
MAX_REL_PATH = 200           # leaves room for the library root, "_Removed/" and ".yours" under 260
MAX_TOTAL = 259              # MAX_PATH minus the terminating NUL
OVERHEAD = len(REMOVED + "/") + len(CONFLICT_SUFFIX)

_BAD_CHARS = set('<>:"|?*\\')
_RESERVED = set(["CON", "PRN", "AUX", "NUL"] +
                ["COM%d" % i for i in range(1, 10)] + ["LPT%d" % i for i in range(1, 10)] +
                ["COM\u00b9", "COM\u00b2", "COM\u00b3", "LPT\u00b9", "LPT\u00b2", "LPT\u00b3"])


def _u16(s):
    return len(s.encode("utf-16-le")) // 2


def _check_component(part, top):
    if part in ("", ".", ".."):
        raise UnsafePath("Unsafe file name in update: %r" % part)
    for ch in part:
        if ord(ch) < 32 or ch in _BAD_CHARS or unicodedata.category(ch) in ("Cc", "Cf", "Cs"):
            raise UnsafePath("Unsafe character in file name: %r" % part)
    if part.endswith(".") or part.endswith(" "):
        raise UnsafePath("File name ends with a dot or space: %r" % part)
    if part.split(".", 1)[0].rstrip(" ").upper() in _RESERVED:
        raise UnsafePath("Reserved Windows name: %r" % part)
    if _u16(part) > MAX_COMPONENT:
        raise UnsafePath("File name too long: %r" % part[:40])
    low = part.casefold()
    if low.endswith(CONFLICT_SUFFIX):
        raise UnsafePath("File name ends with a reserved suffix: %r" % part)
    if top and (low.startswith(META) or low == REMOVED.casefold()):
        raise UnsafePath("Reserved folder name: %r" % part)


def validate_rel(path):
    if not isinstance(path, str) or not path:
        raise UnsafePath("Empty or invalid path in update")
    parts = path.split("/")
    for i, part in enumerate(parts):
        _check_component(part, i == 0)
    if _u16(path) > MAX_REL_PATH:
        raise UnsafePath("Path too long: %s..." % path[:40])
    return path


def validate_paths(paths):
    """Validate every path and reject case-insensitive duplicates and file/folder clashes."""
    files, dirs = set(), set()
    for path in paths:
        validate_rel(path)
        parts = [p.casefold() for p in path.split("/")]
        key = "/".join(parts)
        if key in files or key in dirs:
            raise UnsafePath("Two files would collide on Windows: %s" % path)
        for i in range(1, len(parts)):
            d = "/".join(parts[:i])
            if d in files:
                raise UnsafePath("A file and a folder would collide: %s" % path)
            dirs.add(d)
        files.add(key)
    for key in files:
        if key in dirs:
            raise UnsafePath("A file and a folder would collide: %s" % key)


def check_fits(root, rel):
    if len(root) + 1 + len(rel) + OVERHEAD > MAX_TOTAL:
        raise UnsafePath("This library folder is too deep for Windows paths. Move it closer to the "
                         "top of the drive (for example E:\\Library).")


def to_os(lib, rel):
    return os.path.join(lib, *rel.split("/"))


def is_link(path):
    if os.path.islink(path):
        return True
    if os.name == "nt":
        try:
            return bool(os.lstat(path).st_file_attributes & 0x400)   # reparse point / junction
        except (OSError, AttributeError):
            return False
    return False


def check_target(lib, rel, vacated=frozenset()):
    """Refuse to write through links or over a folder, and flag a file standing where a folder is needed."""
    cur, parts = lib, rel.split("/")
    for i, part in enumerate(parts):
        cur = os.path.join(cur, part)
        if not os.path.lexists(cur):
            return
        if is_link(cur):
            raise UnsafePath("The library contains a shortcut/link where files should go: %s" % "/".join(parts[:i + 1]))
        if i == len(parts) - 1:
            if os.path.isdir(cur):
                raise ImportConflict("A folder is where a file should go: %s" % rel)
            return
        if not os.path.isdir(cur):
            if "/".join(parts[:i + 1]) in vacated:
                return
            raise ImportConflict("A file is where a folder should go: %s. Move or rename it and try again."
                                 % "/".join(parts[:i + 1]))


def prune_empty_parents(lib, rel):
    parts = rel.split("/")[:-1]
    while parts:
        d = to_os(lib, "/".join(parts))
        try:
            os.rmdir(d)
        except OSError:
            return
        parts.pop()
