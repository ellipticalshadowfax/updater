"""The report an update leaves on the drive: _Removed/WHAT CHANGED.txt, newest section on top.

It answers "what changed, and may I delete the old copies". _Removed/ is a reserved folder that check skips and that
managed files never use, so the report cannot collide with a collection. Writing it is best effort: it runs after the
import has committed and must never fail it."""
import os
import time

from . import manifest, paths, state, util

REPORT_NAME = "WHAT CHANGED.txt"
MAX_BYTES = 200 * 1024
SECTION_MARK = "=== "

TEXTS = {
    "en": {
        "title": "Update of {when}",
        "replaced": "Replaced (the old copy is now in the _Removed folder):",
        "moved": "Moved:",
        "kept": "No longer offered, but kept (nothing was deleted):",
        "closing": "You may delete the _Removed folder by hand to free space. Nothing else needs it.",
    },
    "es": {
        "title": "Actualización del {when}",
        "replaced": "Reemplazados (la copia antigua está ahora en la carpeta _Removed):",
        "moved": "Movidos:",
        "kept": "Ya no se ofrecen, pero se conservan (no se borró nada):",
        "closing": "Puede borrar la carpeta _Removed a mano para liberar espacio. Nada más la necesita.",
    },
}


def listed_paths(lib):
    """The paths the manifest in force lists (before an import replaces it), or None when that cannot be read."""
    try:
        with open(state.meta_path(lib, "manifest.json"), "rb") as f:
            return set(e["path"] for e in manifest.parse_manifest(f.read())["files"])
    except Exception:
        return None


class News(object):
    """The part of a changes.Summary that is news: a kept file is reported only when the manifest in force until now
    still listed it, so a file kept by an earlier update is not announced again by every later one."""

    def __init__(self, summary, listed):
        self.replaced, self.moved = summary.replaced, summary.moved
        self.kept = [k for k in summary.kept if listed is not None and k["path"] in listed]


def _notes_text(man, lang):
    try:
        notes = manifest.valid_notes(man or {})
    except Exception:
        return ""
    return notes.get(lang) or notes.get("en") or ""


def render_section(summary, man, lang, now):
    """One dated section (text ending in a newline). Empty groups are left out; the notes come first."""
    t = TEXTS.get(lang) or TEXTS["en"]
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(now if now is not None else time.time()))
    out = [SECTION_MARK + t["title"].format(when=when) + " ===", ""]
    note = _notes_text(man, lang)
    if note:
        out += [note.strip(), ""]
    groups = (
        ("replaced", ["%s  ->  %s" % (r["old"], r["new"]) for r in summary.replaced]),
        ("moved", ["%s  ->  %s" % (m["src"], m["dst"]) for m in summary.moved]),
        ("kept", [k["path"] for k in summary.kept]),
    )
    for key, lines in groups:
        if lines:
            out += [t[key]] + ["  " + ln for ln in lines] + [""]
    out += [t["closing"], ""]
    return "\n".join(out)


def _cap(text):
    """Cut the oldest sections (at a section boundary) until the text fits; the newest section always stays."""
    if len(text.encode("utf-8")) <= MAX_BYTES:
        return text
    parts = text.split("\n" + SECTION_MARK)
    sections = [parts[0]] + [SECTION_MARK + p for p in parts[1:]]
    while len(sections) > 1 and len("\n".join(sections).encode("utf-8")) > MAX_BYTES:
        sections.pop()
    return "\n".join(sections)


def write_report(lib, summary, man, lang, now):
    """Put a new section on top of <lib>/_Removed/WHAT CHANGED.txt. True when a file was written. Nothing is written
    when the update replaced, moved and kept nothing. Never raises."""
    try:
        if not (summary.replaced or summary.moved or summary.kept):
            return False
        path = os.path.join(lib, paths.REMOVED, REPORT_NAME)
        try:
            with open(path, "rb") as f:
                old = f.read().decode("utf-8", "replace").replace("\r\n", "\n")
        except FileNotFoundError:
            old = ""
        new = render_section(summary, man, lang, now)
        text = _cap(new + ("\n" + old if old else ""))
        util.atomic_write(path, text.encode("utf-8"))
        return True
    except Exception:
        return False
