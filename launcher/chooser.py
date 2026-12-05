"""The chooser's view-model: what to download, as a lazily built tree. Tk-free.

Rules it follows:
  * The first screen builds one node per collection and no file nodes. A group's children are built only when it is
    opened (`children`), at most PAGE file lines at a time (`more` gives the next page).
  * Ticks are edits of the selection (core libsync.selection): a collection id, a folder prefix or one path. Unticking
    one file inside a ticked group rewrites the group into smaller entries (`_cut`), so the stored selection stays
    small and exact. Nothing here deletes a file from the drive: a ticked-off file that is already there stays.
  * Sidecars (the manifest's `with` link) are not lines: they follow their main file and count for bytes only.
  * An atomic collection is one line, all or nothing.
  * The fit bar counts the whole selection, whatever the file-type filter shows.
"""
from . import _libsync  # noqa: F401
from libsync import manifest, selection as selmod
from libsync.fill import DEFAULT_RESERVE

from .tree import pick_title

PAGE = 500                 # most file lines built when a group is opened (more: on request)
SEARCH_LIMIT = 200         # most search results listed
N, NHAVE, NWANT, NALL, B, BHAVE, BQ = range(7)       # stats fields: files, have, wanted, files ignoring the filter,
#                                                     bytes, bytes on the drive, bytes still to download


class CatNode(object):
    """One line of the chooser. kind: collection | folder | file | more."""
    created = 0            # how many nodes were ever built (tests check that closed groups build none)

    def __init__(self, kind, label, collection, prefix=None, path=None, parent=None, size=0, h=None):
        CatNode.created += 1
        self.kind, self.label, self.collection = kind, label, collection
        self.prefix, self.path, self.parent, self.size, self.h = prefix, path, parent, size, h
        self.kids, self.shown = None, 0

    @property
    def id(self):
        if self.kind == "collection":
            return "c:" + self.collection
        if self.kind == "folder":
            return "d:%s:%s" % (self.collection, self.prefix)
        if self.kind == "file":
            return "f:" + self.path
        return "m:" + self.parent.id


class Row(object):
    """What the screen writes for a node."""

    def __init__(self, label, size, have, state, status, new=False):
        self.label, self.size, self.have, self.state, self.status, self.new = label, size, have, state, status, new


class Fit(object):
    """The bar: what the selection will download against the free space."""

    def __init__(self, t, download, free, reserve):
        self.download, self.free, self.reserve = download, free, reserve
        room = max(0, free - reserve)
        self.fits = download <= room
        self.shortfall = max(0, download - room)
        self.fraction = 1.0 if download and room <= 0 else (min(1.0, download / float(room)) if room else 0.0)
        self.lines = [t("chooser.total", chosen=t.size(download), free=t.size(free)) if download
                      else t("chooser.total.none", free=t.size(free))]
        if download:
            if self.fits:
                self.lines.append(t("chooser.fits"))
            else:
                self.lines += [t("chooser.nofit", short=t.size(self.shortfall)), t("chooser.nofit.hint")]
        self.text = " ".join(self.lines)
        self.offer_free_up = not self.fits


class _Col(object):
    def __init__(self, cid, c, hidden):
        self.id, self.c, self.hidden = cid, c, hidden
        self.entries = []
        self._links = self._trie = self._owned = None
        self.want = self.stats = self.queued = None          # caches, cleared when a tick changes this collection

    @property
    def links(self):
        if self._links is None:
            self._links = manifest.valid_links(self.entries)
        return self._links

    @property
    def owned(self):
        """Every path and folder prefix of this collection (the selection entries that can belong to it)."""
        if self._owned is None:
            s = set()
            for e in self.entries:
                p = e["path"]
                s.add(p)
                for a in _ancestors(p):
                    s.add(a)
            self._owned = s
        return self._owned

    @property
    def trie(self):
        """{folder prefix ('' = top): [sub-folder names, entries directly in it]}, built on first need."""
        if self._trie is None:
            t = {"": [{}, []]}
            for e in self.entries:
                p = e["path"]
                parent, i = "", p.find("/")
                while i != -1:
                    pre = p[:i + 1]
                    t[parent][0][p[len(parent):i]] = None
                    if pre not in t:
                        t[pre] = [{}, []]
                    parent, i = pre, p.find("/", i + 1)
                t[parent][1].append(e)
            self._trie = t
        return self._trie

    def root(self):
        """The first folder with something to choose between (the single-folder chain below the top is skipped)."""
        pre, trie = "", self.trie
        while len(trie[pre][0]) == 1 and not trie[pre][1]:
            pre += next(iter(trie[pre][0])) + "/"
        return pre

    def invalidate(self):
        self.want = self.stats = self.queued = None


def _ancestors(p):
    """The folder prefixes strictly above a path or prefix."""
    out, i = [], p.find("/")
    while i != -1 and i + 1 < len(p):
        out.append(p[:i + 1])
        i = p.find("/", i + 1)
    return out


def type_of(path):
    """The file type used by the filter: the extension, lower case, without the dot ('' when there is none)."""
    base = path.rsplit("/", 1)[-1]
    dot = base.rfind(".")
    return base[dot + 1:].lower() if dot > 0 else ""


class Chooser(object):
    def __init__(self, man, sel, have, removed, t, lang="en", free=0, reserve=DEFAULT_RESERVE, hide=(), recorded=None):
        """Man: the manifest to choose from. sel: the starting Selection. have: {path: [hash, size, col]} on the drive.
        removed: hashes the user removed. hide: collection ids not shown (System): always wanted, never listed."""
        self.man, self.t, self.lang, self.free, self.reserve = man, t, lang, free, reserve
        self.have, self.gone, self.hide = have, set(removed), set(hide)
        self.recorded = recorded                      # the selection saved on the drive now (None: none yet)
        self.sel = Selection_with(sel, self.hide)
        self.new_ids = set(selmod.new_collections(man, sel))
        self._filter, self._types, self._lower, self._found = None, None, None, ()
        self._cols = {}
        for cid, c in man["collections"].items():
            self._cols[cid] = _Col(cid, c, cid in self.hide)
        for e in man["files"]:
            self._cols[e["col"]].entries.append(e)

    # -- the selection ---------------------------------------------------------------------------------
    def selection(self):
        """The Selection to save and download for: the ticks, hidden collections included, and every collection of
        this manifest marked as offered (the user has seen the New ones)."""
        return self.sel.with_known(self.man)

    @property
    def changed(self):
        return self.recorded is None or self.selection() != self.recorded

    def set_free(self, free):
        self.free = free

    def _wantset(self, col):
        if col.want is None:
            mini = {"files": col.entries, "collections": {col.id: col.c}}
            col.want = selmod.wanted_files(mini, self.sel)
        return col.want

    # -- lines -----------------------------------------------------------------------------------------
    def roots(self):
        """One node per visible collection. Builds no file nodes."""
        out = []
        for cid, col in self._cols.items():
            if col.hidden or not col.entries:
                continue
            if self._filter is not None and self._stats(col)[""][N] == 0:
                continue
            out.append(CatNode("collection", pick_title(col.c["title"], self.lang), cid, size=0))
        out.sort(key=lambda n: (n.collection not in self.new_ids, n.label.lower(), n.collection))
        return out

    def has_children(self, node):
        if node.kind == "folder":
            return True
        return node.kind == "collection" and not self._cols[node.collection].c["atomic"]

    def children(self, node):
        """The lines under a collection or folder, built now (once). At most PAGE files; a `more` line follows when
        there are others."""
        if node.kids is None:
            col = self._cols[node.collection]
            pre = col.root() if node.kind == "collection" else node.prefix
            stats = self._stats(col)
            dirs = []
            for name in sorted(col.trie[pre][0], key=lambda s: (s.lower(), s)):
                p = pre + name + "/"
                if self._filter is None or stats.get(p, (0,))[N]:
                    dirs.append(CatNode("folder", name, col.id, prefix=p, parent=node))
            links = col.links
            files = [e for e in col.trie[pre][1] if e["path"] not in links
                     and (self._filter is None or type_of(e["path"]) == self._filter)]
            files.sort(key=lambda e: (e["path"].lower(), e["path"]))
            node.kids = dirs
            node._files, node.shown = files, 0
            self._page(node)
        return list(node.kids)

    def _page(self, node):
        if node.kids and node.kids[-1].kind == "more":
            node.kids.pop()
        files = node._files[node.shown:node.shown + PAGE]
        for e in files:
            node.kids.append(CatNode("file", e["path"].rsplit("/", 1)[-1], node.collection, path=e["path"],
                                     parent=node, size=e["size"], h=e["h"]))
        node.shown += len(files)
        if node.shown < len(node._files):
            m = CatNode("more", self.t("chooser.more", n=len(node._files) - node.shown), node.collection, parent=node)
            node.kids.append(m)

    def more(self, node):
        """The next page of a group opened with more files than PAGE. Returns the nodes just added."""
        before = len(node.kids) - (1 if node.kids and node.kids[-1].kind == "more" else 0)
        self._page(node)
        return node.kids[before:]

    # -- counts and rows -------------------------------------------------------------------------------
    def _stats(self, col):
        if col.stats is not None:
            return col.stats
        want, links, flt, have, gone = self._wantset(col), col.links, self._filter, self.have, self.gone
        out = {"": [0] * 7}
        for e in col.entries:
            p, h, size = e["path"], e["h"], e["size"]
            main = links.get(p)
            is_main = main is None
            if is_main:
                out[""][NALL] += 1
                for a in _ancestors(p):
                    out.setdefault(a, [0] * 7)[NALL] += 1
            if flt is not None and type_of(p if is_main else main) != flt:
                continue
            ent = have.get(p)
            hv = ent is not None and ent[0] == h
            w = p in want
            q = w and not hv and h not in gone
            groups = [out[""]] + [out.setdefault(a, [0] * 7) for a in _ancestors(p)]
            for g in groups:
                if is_main:
                    g[N] += 1
                    g[NHAVE] += 1 if hv else 0
                    g[NWANT] += 1 if w else 0
                g[B] += size
                g[BHAVE] += size if hv else 0
                g[BQ] += size if q else 0
        col.stats = out
        return out

    def _group(self, node):
        col = self._cols[node.collection]
        return self._stats(col).get("" if node.kind == "collection" else node.prefix, [0] * 7)

    def state(self, node):
        """'on' | 'off' | 'part': the tick of a line."""
        if node.kind == "file":
            return "on" if node.path in self._wantset(self._cols[node.collection]) else "off"
        g = self._group(node)
        if not g[N] or not g[NWANT]:
            return "off"
        return "on" if g[NWANT] == g[N] else "part"

    def row(self, node):
        t = self.t
        if node.kind == "more":
            return Row(node.label, "", "", "off", "")
        if node.kind == "file":
            e_have, h = self.have.get(node.path), node.h
            on = self.state(node) == "on"
            if e_have is not None and e_have[0] == h:
                status = t("chooser.status.have")
            elif h in self.gone:
                status = t("chooser.status.removed")
            else:
                status = t("chooser.status.queued") if on else ""
            return Row(node.label, t.size(node.size), "", "on" if on else "off", status)
        g = self._group(node)
        label = node.label
        if node.kind == "collection" and node.collection in self.new_ids:
            label += "  (%s)" % t("chooser.new")
        if node.kind == "collection" and self._cols[node.collection].c["atomic"]:
            label += "  (%s)" % t("chooser.whole")
        return Row(label, t.size(g[B]), t("chooser.counts", have=g[NHAVE], total=g[N]), self.state(node), "",
                   node.kind == "collection" and node.collection in self.new_ids)

    # -- ticking -----------------------------------------------------------------------------------------
    def set_ticked(self, node, on):
        """Tick or untick a line. A group is ticked as a whole unless the file-type filter hides some of its files:
        then only the files the filter shows change. Files already on the drive are never deleted."""
        if node.kind == "more":
            return
        col = self._cols[node.collection]
        if node.kind == "file":
            self._set_paths(col, [node.path], on)
            return
        if node.kind == "collection":
            if self._filter is None or col.c["atomic"] or self._stats(col)[""][N] == self._stats(col)[""][NALL]:
                self._set_collection(col, on)
                return
            pre = ""
        else:
            pre = node.prefix
            if self._filter is None or self._stats(col)[pre][N] == self._stats(col)[pre][NALL]:
                self._set_prefix(col, pre, on)
                return
        links = col.links
        paths = [e["path"] for e in col.entries if e["path"].startswith(pre) and e["path"] not in links
                 and type_of(e["path"]) == self._filter]
        self._set_paths(col, paths, on)

    def toggle(self, node):
        self.set_ticked(node, self.state(node) != "on")

    def _write(self, col, wanted):
        self.sel = selmod.Selection(wanted, self.sel.known)
        col.invalidate()

    def _covered(self, col, item):
        w = set(self.sel.wanted)
        return col.id in w or item in w or any(a in w for a in _ancestors(item))

    def _set_collection(self, col, on):
        w = set(self.sel.wanted) - col.owned
        w.discard(col.id)
        if on:
            w.add(col.id)
        self._write(col, w)

    def _set_prefix(self, col, pre, on):
        if not on:
            self._cut(col, [pre], set())
            return
        if self._covered(col, pre):
            return
        w = set(x for x in self.sel.wanted if not (x in col.owned and x.startswith(pre)))
        w.add(pre)
        self._write(col, w)

    def _set_paths(self, col, paths, on):
        if not on:
            self._cut(col, [], set(paths))
            return
        w = set(self.sel.wanted)
        for p in paths:
            if not self._covered(col, p):
                w.add(p)
        self._write(col, w)

    def _cut(self, col, ex_pre, ex_paths):
        """Take the excluded folders and paths out of what is wanted. A wider entry that covers them (the collection,
        a folder) is rewritten into the smaller entries that cover everything else. Sidecars follow their main file
        (they are never entries of their own), so a sidecar of an excluded main is excluded too."""
        links = col.links
        ex_paths = set(ex_paths)
        for side, main in links.items():
            if main in ex_paths or any(main.startswith(q) for q in ex_pre):
                ex_paths.add(side)
        items = list(ex_pre) + sorted(ex_paths)
        w = set(self.sel.wanted)
        mine = w & col.owned
        for x in mine:
            if x in ex_paths or any(x.startswith(q) for q in ex_pre):
                w.discard(x)
        anc = set()
        for q in items:
            anc.update(_ancestors(q))
        roots = []
        if col.id in w:
            w.discard(col.id)
            roots.append("")
        for x in list(w & col.owned):
            if x.endswith("/") and any(q.startswith(x) for q in items):
                w.discard(x)
                roots.append(x)
        for r in roots:
            w.update(self._expand(col, r, ex_pre, ex_paths, anc))
        self._write(col, w)

    def _expand(self, col, pre, ex_pre, ex_paths, anc):
        out, links = [], col.links
        dirs, files = col.trie[pre]
        for name in dirs:
            p = pre + name + "/"
            if any(p.startswith(q) for q in ex_pre):
                continue
            if p in anc:
                out.extend(self._expand(col, p, ex_pre, ex_paths, anc))
            else:
                out.append(p)
        for e in files:
            if e["path"] not in links and e["path"] not in ex_paths:
                out.append(e["path"])
        return out

    # -- file types ----------------------------------------------------------------------------------------
    def file_types(self):
        """[(type, count)] over the files the chooser lists, commonest first. '' = files with no extension."""
        if self._types is None:
            counts = {}
            for col in self._cols.values():
                if col.hidden or col.c["atomic"]:
                    continue
                links = col.links
                for e in col.entries:
                    if e["path"] not in links:
                        k = type_of(e["path"])
                        counts[k] = counts.get(k, 0) + 1
            self._types = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        return self._types

    def type_label(self, ext, n=None):
        name = ext.upper() if ext else self.t("chooser.type.none")
        return "%s (%d)" % (name, n) if n is not None else name

    def set_filter(self, ext):
        """Ext None: All filetypes. The screen then reloads its roots (the old nodes are stale)."""
        self._filter = ext
        for col in self._cols.values():
            col.stats = None

    @property
    def filter(self):
        return self._filter

    # -- search --------------------------------------------------------------------------------------------
    def search(self, text):
        """File lines (at most SEARCH_LIMIT) whose path holds every word typed, honouring the file-type filter.
        Returns (nodes, total_found). Sidecars and whole sets are never listed."""
        words = [w for w in text.lower().split() if w]
        self._found = []
        if not words:
            return [], 0
        if self._lower is None:
            self._lower = [(e["path"].lower(), e) for col in self._cols.values()
                           if not col.hidden and not col.c["atomic"]
                           for e in col.entries if e["path"] not in col.links]
        for low, e in self._lower:
            if all(w in low for w in words) and (self._filter is None or type_of(e["path"]) == self._filter):
                self._found.append(e)
        self._found.sort(key=lambda e: (e["path"].lower(), e["path"]))
        nodes = [CatNode("file", e["path"], e["col"], path=e["path"], size=e["size"], h=e["h"])
                 for e in self._found[:SEARCH_LIMIT]]
        return nodes, len(self._found)

    def set_found(self, on):
        """Tick or untick everything the last search found (not only the lines listed)."""
        by = {}
        for e in self._found:
            by.setdefault(e["col"], []).append(e["path"])
        for cid, paths in by.items():
            self._set_paths(self._cols[cid], paths, on)

    # -- the bar ---------------------------------------------------------------------------------------------
    def fit(self):
        """What the whole selection will download (files on the drive, and files you removed, are not counted; a
        file that several paths share counts once) against the free space minus the safety reserve."""
        need = {}
        for col in self._cols.values():
            if col.queued is None:
                want, have, gone = self._wantset(col), self.have, self.gone
                col.queued = dict((e["h"], e["size"]) for e in col.entries if e["path"] in want
                                  and not (have.get(e["path"]) is not None and have[e["path"]][0] == e["h"])
                                  and e["h"] not in gone)
            need.update(col.queued)
        return Fit(self.t, sum(need.values()), self.free, self.reserve)

    def intro_lines(self):
        t = self.t
        lines = [t("chooser.intro")]
        if self.new_ids - self.hide:
            lines.append(t("chooser.new.note"))
        return lines


def Selection_with(sel, hidden):
    """The starting ticks plus the hidden collections (System), which always ride along."""
    return selmod.Selection(set(sel.wanted) | set(hidden), sel.known)
