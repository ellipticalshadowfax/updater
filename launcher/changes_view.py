"""The change screens' view-model, Tk-free: a flat list with tick boxes, a name search and
tick-all / untick-all, for the three groups an update can bring.

  updates  new editions of files the drive has. Every line starts ticked: ticked = replace by the new edition, unticked =
           keep the edition on the drive.
  removed  files the publisher stopped listing. Every line starts UNticked: unticked = keep, ticked = delete, which moves
           the file to _Removed/ after a confirmation. Nothing is erased.
  moved    same content, new place. Read only: the move already happened or happens by itself.

At most LIMIT lines are shown at a time; the search narrows them, and tick-all / untick-all act on every line the search
found (all lines when there is no search), not just the lines shown.
"""
import posixpath

LIMIT = 500                  # most lines listed at once; the rest is reached with the search


class ChangeList(object):
    def __init__(self, kind, items, t, ticked=False):
        """Kind: updates | removed | moved. items: dicts as in libsync.changes (path, title, col_title, size, ...;
        moved items also carry src). ticked: every line starts ticked (updates) or not (removed)."""
        self.kind, self.t = kind, t
        self.items = sorted(items, key=lambda i: (i["path"].lower(), i["path"]))
        self.on = set(i["path"] for i in self.items) if ticked and kind != "moved" else set()
        self.query = ""
        self._hits = None
        self._size = dict((i["path"], i.get("size", 0)) for i in self.items)

    # -- search ------------------------------------------------------------------------------------------
    def set_query(self, text):
        self.query = (text or "").strip().lower()
        self._hits = None

    @property
    def searching(self):
        return bool(self.query)

    def _text(self, i):
        return ("%s %s %s" % (i["path"], i.get("src", ""), i.get("col_title", ""))).lower()

    def matches(self):
        """Every line the search finds (all lines when there is no search)."""
        if self._hits is None:
            words = self.query.split()
            self._hits = [i for i in self.items if all(w in self._text(i) for w in words)] if words else list(self.items)
        return self._hits

    def shown(self):
        """(the lines to draw, how many lines the search found)."""
        hits = self.matches()
        return hits[:LIMIT], len(hits)

    def more_line(self):
        """The note under a cut-off list, or ''."""
        shown, total = self.shown()
        return self.t("changes.more", n=total - len(shown)) if total > len(shown) else ""

    # -- ticks -------------------------------------------------------------------------------------------
    @property
    def tickable(self):
        return self.kind != "moved"

    def is_on(self, path):
        return path in self.on

    def set_on(self, path, on):
        if self.tickable and path in self._size:
            (self.on.add if on else self.on.discard)(path)

    def toggle(self, path):
        self.set_on(path, path not in self.on)

    def set_all(self, on):
        """Tick or untick every line the search found (all lines without a search)."""
        if not self.tickable:
            return
        for i in self.matches():
            (self.on.add if on else self.on.discard)(i["path"])

    def ticked(self):
        return set(self.on)

    def ticked_bytes(self):
        return sum(self._size[p] for p in self.on)

    def total_bytes(self):
        return sum(self._size.values())

    # -- text --------------------------------------------------------------------------------------------
    def count_line(self):
        return self.t("changes.count", ticked=len(self.on), total=len(self.items), size=self.t.size(self.ticked_bytes()))

    def scope_line(self):
        """Says what the buttons apply to, only while a search is active."""
        return self.t("changes.scope", n=len(self.matches())) if self.searching else ""

    def row(self, item):
        """(name, folder, size text, note, ticked) for the screen. A moved line is (name, from, to, '', False)."""
        t = self.t
        if self.kind == "moved":
            return (posixpath.basename(item["path"]), posixpath.dirname(item.get("src", "")) or "/",
                    posixpath.dirname(item["path"]) or "/", "", False)
        if self.kind == "updates" and item.get("replaces"):                   # a new file that takes an old one's place
            names = []
            for old in item["replaces"]:
                if posixpath.basename(old) not in names:
                    names.append(posixpath.basename(old))
            note = t("changes.replaces", old=", ".join(names))
        else:
            note = (t("changes.was", old=t.size(item["old_size"]))
                    if self.kind == "updates" and "old_size" in item else "")
        return (item.get("title") or posixpath.basename(item["path"]), posixpath.dirname(item["path"]) or "/",
                t.size(item.get("size", 0)), note, item["path"] in self.on)


class ChangeSet(object):
    """The groups an update would bring, as the screens show them. The publisher's System files are not listed: a new
    edition of one is always accepted (the program needs them), and one that went away is always kept."""

    def __init__(self, changes, t, hide=()):
        self.changes = changes
        hide = set(hide)

        def shown(i):
            return i.get("col") not in hide and i["path"].split("/")[0] != "System"
        self.hidden_updates = set(i["path"] for i in changes.updated if not shown(i))
        self.updates = ChangeList("updates", [i for i in changes.updated if shown(i)], t, ticked=True)
        self.removed = ChangeList("removed", [i for i in changes.removed if shown(i)], t, ticked=False)
        self.moved = ChangeList("moved", [i for i in changes.moved if shown(i)], t)

    @property
    def needs_review(self):
        """True when the Updates or the Removed screen must be shown before anything is applied."""
        return bool(self.updates.items or self.removed.items)

    def accept_updates(self):
        """The set to hand to the importer (a set whenever the Updates screen was shown, so unticked updates are
        refused), or None when there was nothing to choose."""
        if not self.updates.items:
            return None
        return self.updates.ticked() | self.hidden_updates

    def delete_removed(self):
        return self.removed.ticked()
