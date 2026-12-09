"""Library browser view-model: collection > folder > file, built from libsync.library.library_status().
Tk-free. Statuses: 'have' | 'removed' | 'not_downloaded' | 'mixed' (folders/collections only)."""

FREE_UP_ORDER = ("video", "audio", "data", "books")      # lowest priority first; books are last

HAVE, REMOVED, NOT_DL, MIXED = "have", "removed", "not_downloaded", "mixed"
# Files a partial update kept although the new manifest dropped them (they are on the drive and use space).
# The model lists them as one extra collection, KEPT_ID, whose files have status KEPT.
KEPT, KEPT_ID = "kept", "_kept"
HOLDING = (HAVE, KEPT)                                  # statuses that take space and can be removed


class Node(object):
    def __init__(self, nid, kind, label, collection, atomic=False, ctype=None, path=None, size=0, status=None):
        self.id, self.kind, self.label, self.collection = nid, kind, label, collection
        self.atomic, self.ctype, self.path = atomic, ctype, path      # path: library-relative, files only
        self.size, self.status = size, status
        self.children, self.parent = [], None
        self.have_bytes = self.removed_bytes = self.total_bytes = 0

    def walk(self):
        yield self
        for c in self.children:
            for n in c.walk():
                yield n

    def files(self):
        return [n for n in self.walk() if n.kind == "file"]


def pick_title(titles, lang):
    """Collection titles are {lang: text}; prefer the UI language, then English, then anything."""
    if isinstance(titles, dict) and titles:
        return titles.get(lang) or titles.get("en") or titles[sorted(titles)[0]]
    return str(titles)


def build_tree(status, lang="en", hide=()):
    """Status: library_status() result. Returns the list of top-level collection Nodes.
    `hide`: collection ids left out of the list (they still exist; this is display only)."""
    roots = []
    for cid, c in status.items():
        if cid in hide:
            continue
        top = Node("c:" + cid, "collection", pick_title(c["title"], lang), cid, bool(c["atomic"]), c["type"])
        folders = {}
        for f in c["files"]:
            parts = f["path"].split("/")
            parent = top
            for i in range(len(parts) - 1):
                key = "/".join(parts[:i + 1])
                node = folders.get(key)
                if node is None:
                    node = Node("d:%s:%s" % (cid, key), "folder", parts[i], cid, top.atomic, top.ctype)
                    node.parent = parent
                    parent.children.append(node)
                    folders[key] = node
                parent = node
            leaf = Node("f:" + f["path"], "file", parts[-1], cid, top.atomic or bool(f.get("atomic")), top.ctype, f["path"],
                        f["size"], f["status"])
            leaf.parent = parent
            parent.children.append(leaf)
        _aggregate(top)
        roots.append(top)
    return roots


def _aggregate(node):
    if node.kind == "file":
        node.total_bytes = node.size
        node.have_bytes = node.size if node.status in HOLDING else 0
        node.removed_bytes = node.size if node.status == REMOVED else 0
        return
    statuses = set()
    node.total_bytes = node.have_bytes = node.removed_bytes = 0
    for c in node.children:
        _aggregate(c)
        node.total_bytes += c.total_bytes
        node.have_bytes += c.have_bytes
        node.removed_bytes += c.removed_bytes
        statuses.add(c.status)
    node.size = node.total_bytes
    node.status = statuses.pop() if len(statuses) == 1 else (MIXED if statuses else NOT_DL)


def index(roots):
    return dict((n.id, n) for r in roots for n in r.walk())


class RemovePlan(object):
    """What a Remove (or Restore) click would do. `blocked` is a strings key when it cannot proceed."""

    def __init__(self):
        self.collections, self.files, self.bytes, self.blocked = [], [], 0, None
        self.freed = None                             # what it really frees (the model's estimate), once computed

    @property
    def empty(self):
        return not self.collections and not self.files


def _plan(nodes, want_status, byte_attr):
    plan = RemovePlan()
    chosen_cols = set(n.collection for n in nodes if n.kind == "collection" and n.collection != KEPT_ID)
    seen = set()
    for n in nodes:
        if n.kind == "collection" and n.collection != KEPT_ID:
            if getattr(n, byte_attr) > 0:
                plan.collections.append(n.collection)
                plan.bytes += getattr(n, byte_attr)
            continue
        if n.collection in chosen_cols:
            continue                                  # already covered by the whole collection
        wanted = HOLDING if want_status == HAVE else (want_status,)
        targets = [f for f in n.files() if f.status in wanted and f.path not in seen]
        if n.collection == KEPT_ID:
            kept_group = n.kind == "collection"
            if kept_group:                            # the whole group: everything that can go on its own
                targets = [f for f in targets if not f.atomic]
        if not targets:
            continue
        if n.atomic or any(f.atomic for f in targets):
            plan.blocked = "lib.atomic_note"          # atomic sets only as a whole
            continue
        for f in targets:
            seen.add(f.path)
            plan.files.append(f.path)
            plan.bytes += f.size
    plan.collections = sorted(set(plan.collections))
    if plan.empty and not plan.blocked:
        plan.blocked = "lib.nothing_to_remove" if want_status == HAVE else "lib.nothing_to_restore"
    return plan


def plan_remove(nodes):
    return _plan(nodes, HAVE, "have_bytes")


def plan_restore(nodes):
    return _plan(nodes, REMOVED, "removed_bytes")


class FreeUpItem(object):
    def __init__(self, cid, title, ctype, atomic, bytes_, files=()):
        self.collection, self.title, self.ctype, self.atomic, self.bytes = cid, title, ctype, atomic, bytes_
        self.files = list(files)                      # only the kept group: it is removed file by file
        self.cumulative = 0
        self.enough = False


def free_up_suggestions(status, lang="en", shortfall=0, hide=()):
    """Collections that currently hold data, lowest priority first (video, audio, data, books), biggest
    first within a type. Whole collections only. `cumulative` is the running total if the user ticks
    everything down to that row; `enough` marks the first row at which `shortfall` is covered.
    This only suggests: nothing is ever selected for the user or removed automatically."""
    rank = dict((t, i) for i, t in enumerate(FREE_UP_ORDER))
    rank[KEPT] = -1                                   # already dropped by the publisher: go first
    items = []
    for cid, c in status.items():
        if cid in hide:
            continue
        if cid == KEPT_ID:
            fs = [f for f in c["files"] if f["status"] == KEPT and not f.get("atomic")]
            if fs:
                items.append(FreeUpItem(cid, pick_title(c["title"], lang), c["type"], False,
                                        sum(f["size"] for f in fs), [f["path"] for f in fs]))
        elif c["have_bytes"] > 0:
            items.append(FreeUpItem(cid, pick_title(c["title"], lang), c["type"], bool(c["atomic"]), c["have_bytes"]))
    items.sort(key=lambda i: (rank.get(i.ctype, len(rank)), -i.bytes, i.collection))
    total, marked = 0, False
    for it in items:
        total += it.bytes
        it.cumulative = total
        if shortfall and not marked and total >= shortfall:
            it.enough = marked = True
    return items


class FreeUpTree(object):
    """The Free up space window's view-model, Tk-free: the collections in free_up_suggestions order (publisher-dropped
    'kept' group first, then video, audio, data, books; biggest first), each opening into folders and files that
    can be removed, with tick boxes and a running total. Nothing starts ticked.

    A tick on a collection or folder covers everything under it; unticking something under a ticked group cuts the
    tick into the smaller pieces that remain (never nested ticks). A folder whose every piece is ticked folds into one
    tick; a collection never does (a whole collection remove also records files not downloaded yet, so it must be
    asked for). Files of an atomic set are only ticked through the set. The removal itself is plan_remove(ticked_nodes()),
    which owns the atomic, kept-group and double-counting rules. Groups hand out at most PAGE lines at a time.
    """
    PAGE = 500

    def __init__(self, roots, items, shortfall=0):
        self.shortfall = shortfall
        self._rem, self._kids = {}, {}
        by_id = {}
        for r in roots:
            self._measure(r)
            by_id[r.id] = r
        self.roots = [by_id["c:" + i.collection] for i in items if "c:" + i.collection in by_id
                      and self._rem["c:" + i.collection] > 0]
        self.items = dict((i.collection, i) for i in items)
        self.total_bytes = sum(self._rem[r.id] for r in self.roots)
        self.ticked, self._below, self._shown, self._index = {}, {}, {}, None

    # -- the lines -----------------------------------------------------------------------------------------
    def _measure(self, node):
        """Bytes this line can free (present files; kept files of an atomic set are not removable alone)."""
        if node.kind == "file":
            ok = node.status in HOLDING and not (node.collection == KEPT_ID and node.atomic)
            self._rem[node.id] = node.size if ok else 0
            return self._rem[node.id]
        total, kids = 0, []
        for c in node.children:
            n = self._measure(c)
            if n > 0:
                kids.append(c)
                total += n
        self._rem[node.id], self._kids[node.id] = total, kids
        return total

    def removable(self, node):
        return self._rem.get(node.id, 0)

    def has_children(self, node):
        return bool(self._kids.get(node.id))

    def children(self, node):
        """The first page of the lines under a collection or folder (only what can be removed)."""
        self._shown[node.id] = min(self.PAGE, len(self._kids[node.id]))
        return self._kids[node.id][:self._shown[node.id]]

    def remaining(self, node):
        return len(self._kids.get(node.id, ())) - self._shown.get(node.id, 0)

    def more(self, node):
        """The next page of a group opened with more lines than PAGE; the lines just added."""
        a = self._shown.get(node.id, 0)
        b = min(len(self._kids[node.id]), a + self.PAGE)
        self._shown[node.id] = b
        return self._kids[node.id][a:b]

    def search(self, text):
        """(lines, how many found): collections whose title and files whose path hold every word. At most PAGE lines."""
        words = (text or "").lower().split()
        if not words:
            return [], 0
        if self._index is None:
            self._index = [(r.label.lower(), r) for r in self.roots]
            for r in self.roots:
                self._index.extend((n.path.lower(), n) for n in r.files() if self._rem[n.id] > 0)
        hits = [n for key, n in self._index if all(w in key for w in words)]
        return hits[:self.PAGE], len(hits)

    # -- ticks ---------------------------------------------------------------------------------------------
    def _chain(self, node):
        while node is not None:
            yield node
            node = node.parent

    def _under(self, n, node):
        p = n.parent
        while p is not None:
            if p is node:
                return True
            p = p.parent
        return False

    def _add(self, node):
        self.ticked[node.id] = node
        for a in self._chain(node.parent):
            self._below[a.id] = self._below.get(a.id, 0) + 1

    def _drop(self, node):
        del self.ticked[node.id]
        for a in self._chain(node.parent):
            n = self._below.get(a.id, 0) - 1
            if n > 0:
                self._below[a.id] = n
            else:
                self._below.pop(a.id, None)

    def covered(self, node):
        return any(n.id in self.ticked for n in self._chain(node))

    def state(self, node):
        """'on' | 'off' | 'part'."""
        if node.kind == "more" or self._rem.get(node.id, 0) <= 0:
            return "off"
        if self.covered(node):
            return "on"
        if not self._below.get(node.id):
            return "off"
        kids = self._kids.get(node.id)
        return "on" if kids and all(self.state(k) == "on" for k in kids) else "part"

    def toggle(self, node):
        """Tick or untick a line. Returns None, or a strings key saying why nothing happened."""
        return self.set_ticked(node, self.state(node) != "on")

    def set_ticked(self, node, on):
        if node.kind == "more" or self._rem.get(node.id, 0) <= 0:
            return None
        if node.kind != "collection" and node.atomic:
            return "lib.atomic_note"                  # atomic sets only as a whole
        if on:
            self._tick(node)
        else:
            self._untick(node)
        return None

    def _under_ticked(self, node):
        return [n for n in list(self.ticked.values()) if self._under(n, node)]

    def _tick(self, node):
        if self.covered(node):
            return
        for n in self._under_ticked(node):
            self._drop(n)
        self._add(node)
        p = node.parent
        while p is not None and p.kind == "folder" and all(k.id in self.ticked for k in self._kids[p.id]):
            for k in self._kids[p.id]:
                self._drop(k)
            self._add(p)
            p = p.parent

    def _untick(self, node):
        top = next((n for n in self._chain(node) if n.id in self.ticked), None)
        if top is not None and top is not node:       # cut the wider tick into the pieces that stay
            path = []
            for n in self._chain(node):
                path.append(n)
                if n is top:
                    break
            path.reverse()
            self._drop(top)
            for cur, nxt in zip(path, path[1:]):
                for c in self._kids[cur.id]:
                    if c is not nxt:
                        self._add(c)
        elif top is node:
            self._drop(node)
        for n in self._under_ticked(node):
            self._drop(n)

    def ticked_nodes(self):
        return sorted(self.ticked.values(), key=lambda n: n.id)

    def ticked_bytes(self):
        return sum(self._rem[i] for i in self.ticked)

    def affected(self, node):
        """The lines a click on `node` can change: itself and the lines above it (below it: the caller's open lines)."""
        return list(self._chain(node))
