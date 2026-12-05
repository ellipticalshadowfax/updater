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
