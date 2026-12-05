"""Publisher helper `pairs` (spec 7.2): suggest old-to-new pairs for a reorganisation, for a person to check.

No network and no AI. It compares two manifests (either pack may be manifest-only) and proposes the pairs that
--supersedes needs. Nothing is applied here: a person edits the CSV and passes it to build or release.
"""
import csv
import difflib
import io
import os
import re

from .errors import InvalidSpec
from .util import atomic_write

MIN_SIMILARITY = 0.85
SIZE_RATIO = (0.5, 2.0)
CSV_HEADER = ["old", "new", "confidence", "reason"]
UNMATCHED_NAME = "pairs-unmatched.txt"
_SPLIT = re.compile(r"\s+[-–—]\s+")
_NON_WORD = re.compile(r"[\W_]+")


def normalise_stem(path):
    """The file name without folder or extension, in lower case, punctuation removed, and the parts around " - "
    in sorted order, so that "Title - Author" and "Author - Title" give the same text."""
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    stem = os.path.splitext(name)[0]
    parts = [" ".join(_NON_WORD.sub(" ", p.lower()).split()) for p in _SPLIT.split(stem)]
    return " ".join(sorted(p for p in parts if p))


def _files(man):
    """path -> manifest entry, for the entries that have a path and a hash."""
    out = {}
    for e in man.get("files", []):
        if isinstance(e, dict) and isinstance(e.get("path"), str) and isinstance(e.get("h"), str):
            out[e["path"]] = e
    return out


def _size(e):
    s = e.get("size")
    return s if isinstance(s, int) and not isinstance(s, bool) and s >= 0 else 0


def _size_ok(old_size, new_size):
    if old_size == 0 or new_size == 0:
        return old_size == new_size
    ratio = new_size / float(old_size)
    return SIZE_RATIO[0] <= ratio <= SIZE_RATIO[1]


def _best_name_match(old, candidates, prev, nxt, stems, used):
    """The unused candidate new path whose normalised name is most similar to old's, if it clears the thresholds."""
    best = None
    for new in candidates:
        if new in used or not _size_ok(_size(prev[old]), _size(nxt[new])):
            continue
        ratio = difflib.SequenceMatcher(None, stems[old], stems[new]).ratio()
        if ratio >= MIN_SIMILARITY and (best is None or ratio > best[0]):
            best = (ratio, new)
    return best


def suggest(prev_man, next_man, moves=None):
    """Propose pairs for the old paths missing from the next manifest and the new paths missing from the previous one.

    moves: optional [(old, new)] rows the publisher already knows; they win over the name guess. Exact-hash moves
    (the same bytes at another path) are already free and are skipped. Returns (rows, unmatched_old, unmatched_new)
    where rows are dicts {old, new, confidence, reason}, sorted by old, and the unmatched lists are sorted.
    Raises InvalidSpec naming the path when a moves row does not fit the two packs."""
    prev, nxt = _files(prev_man), _files(next_man)
    gone = sorted(p for p in prev if p not in nxt)
    fresh = sorted(p for p in nxt if p not in prev)
    gone_hashes = set(prev[p]["h"] for p in gone)
    fresh_hashes = set(nxt[p]["h"] for p in fresh)
    move_src = set(p for p in gone if prev[p]["h"] in fresh_hashes)
    move_dst = set(p for p in fresh if nxt[p]["h"] in gone_hashes)

    pair = {}                       # old -> (new, confidence, reason)
    used = set()                    # new paths already proposed
    for old, new in moves or []:
        if old not in prev or old in nxt:
            raise InvalidSpec("The moves file names an old path that is not in the previous pack, or is still in "
                              "the new pack: %s" % old)
        if new not in nxt:
            raise InvalidSpec("The moves file names a new path that is not in the new pack: %s" % new)
        if old in pair:
            raise InvalidSpec("The moves file lists this old path twice: %s" % old)
        pair[old] = (new, 1.0, "listed in the moves file")
        used.add(new)

    stems = dict((p, normalise_stem(p)) for p in gone + fresh)
    candidates = [p for p in fresh if p not in move_dst]
    groups = {}
    for old in gone:
        if old not in move_src:
            groups.setdefault(prev[old]["h"], []).append(old)
    for h in sorted(groups, key=lambda k: groups[k][0]):
        members = groups[h]
        twin = next((m for m in members if m in pair), None)
        if twin is None:
            for m in members:       # the first member with a name match becomes the kept twin
                best = _best_name_match(m, candidates, prev, nxt, stems, used)
                if best is not None:
                    ratio, new = best
                    pair[m] = (new, round(ratio, 2), "name matches once case, punctuation and word order are "
                                                     "ignored (similarity %.2f)" % ratio)
                    used.add(new)
                    twin = m
                    break
        if twin is None:
            continue
        new, conf = pair[twin][0], pair[twin][1]
        for m in members:
            if m not in pair:
                pair[m] = (new, conf, "same content as %s" % twin)

    rows = [{"old": o, "new": pair[o][0], "confidence": pair[o][1], "reason": pair[o][2]} for o in sorted(pair)]
    unmatched_old = [p for p in gone if p not in pair and p not in move_src]
    unmatched_new = [p for p in candidates if p not in used]
    return rows, unmatched_old, unmatched_new


def write_outputs(rows, unmatched_old, unmatched_new, out_csv):
    """Write out_csv (header old,new,confidence,reason) and pairs-unmatched.txt beside it."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_HEADER)
    for r in rows:
        w.writerow([r["old"], r["new"], "%.2f" % r["confidence"], r["reason"]])
    atomic_write(out_csv, buf.getvalue().encode("utf-8"))

    lines = ["OLD FILES WITH NO PAIR (in the previous pack, not in the new one):"]
    lines += unmatched_old or ["(none)"]
    lines += ["", "NEW FILES WITH NO PAIR (in the new pack, not in the previous one):"]
    lines += unmatched_new or ["(none)"]
    unmatched = os.path.join(os.path.dirname(out_csv) or ".", UNMATCHED_NAME)
    atomic_write(unmatched, ("\n".join(lines) + "\n").encode("utf-8"))
