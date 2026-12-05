"""Publisher side of the manifest fields `supersedes` and `notes`: read the pair file and the notes file, read the
previous pack's manifest, and turn pairs into manifest entries.

The previous manifest is read WITHOUT verifying its signature: it is the publisher's own earlier output, and a wrong
hash can only make an entry not apply on a drive, never apply wrongly.
"""
import csv
import io
import json
import os

from .errors import InvalidSpec
from .manifest import valid_notes
from .util import JSON_LIMIT, read_bytes

HEADER_FIRST_CELLS = ("old", "old_path")


def _read_text(path, what):
    try:
        return read_bytes(path, JSON_LIMIT).decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise InvalidSpec("Cannot read the %s file %s: %s" % (what, path, e))


def read_pairs(path):
    """A pair file: JSON ([["old","new"], ...]) or CSV (old,new; an optional header row whose first cell is old or
    old_path; extra columns are ignored; blank lines are skipped). Returns a list of (old, new) tuples."""
    text = _read_text(path, "pair")
    out = []
    if text.lstrip().startswith("["):
        try:
            rows = json.loads(text)
        except ValueError:
            raise InvalidSpec("The pair file %s is not valid JSON" % path)
        for n, r in enumerate(rows, 1):
            if not (isinstance(r, list) and len(r) == 2 and all(isinstance(x, str) and x for x in r)):
                raise InvalidSpec("The pair file %s, entry %d, is not a pair of two paths" % (path, n))
            out.append((r[0], r[1]))
        return out
    first = True
    rdr = csv.reader(io.StringIO(text, newline=""))
    try:
        for row in rdr:
            cells = [c.strip() for c in row]
            if not any(cells):
                continue
            if first:
                first = False
                if cells[0].lower() in HEADER_FIRST_CELLS:
                    continue
            if len(cells) < 2 or not cells[0] or not cells[1]:
                raise InvalidSpec("The pair file %s, line %d, needs an old path and a new path" % (path, rdr.line_num))
            out.append((cells[0], cells[1]))
    except csv.Error as e:
        raise InvalidSpec("The pair file %s, line %d, is malformed: %s" % (path, rdr.line_num, e))
    return out


def read_notes(path):
    """A notes file: a JSON object {language: text}. Checked with the manifest's own rule."""
    text = _read_text(path, "notes")
    try:
        notes = json.loads(text)
    except ValueError:
        raise InvalidSpec("The notes file %s is not valid JSON" % path)
    if not isinstance(notes, dict):
        raise InvalidSpec("The notes file %s must be an object like {\"en\": \"text\"}" % path)
    try:
        valid_notes({"notes": notes}, strict=InvalidSpec)
    except InvalidSpec as e:
        raise InvalidSpec("The notes file %s: %s" % (path, e))
    return notes


def read_prev_manifest(prev_pack_dir):
    """The previous pack's manifest.json as a dict (signature not checked, see the module note)."""
    p = os.path.join(prev_pack_dir, "manifest.json")
    try:
        man = json.loads(read_bytes(p, JSON_LIMIT).decode("utf-8"))
    except (OSError, ValueError):
        raise InvalidSpec("Cannot read the previous pack's manifest: %s" % p)
    if not (isinstance(man, dict) and isinstance(man.get("files"), list)):
        raise InvalidSpec("The previous pack's manifest is malformed: %s" % p)
    return man


def build_entries(pairs, prev_man, files):
    """pairs: [(old, new)]; prev_man: the previous manifest dict; files: the new manifest's file entries (dicts with
    "path"). Returns [{old, h, by}] sorted by old, or raises InvalidSpec naming the path."""
    prev = dict((e["path"], e["h"]) for e in prev_man.get("files", [])
                if isinstance(e, dict) and isinstance(e.get("path"), str) and isinstance(e.get("h"), str))
    listed = set(e["path"] for e in files)
    out, seen = [], set()
    for old, new in pairs:
        if old in seen:
            raise InvalidSpec("The old path is listed twice in the pairs: %s" % old)
        seen.add(old)
        if old in listed:
            raise InvalidSpec("The old path is still a file in the new release, so it cannot be replaced: %s" % old)
        if old not in prev:
            raise InvalidSpec("The old path is not in the previous pack: %s" % old)
        if new not in listed:
            raise InvalidSpec("The replacement for %s is not a file in the new release: %s" % (old, new))
        out.append({"old": old, "h": prev[old], "by": new})
    out.sort(key=lambda e: e["old"])
    return out
