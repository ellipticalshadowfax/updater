"""Thin Tk shell. No decisions here: every message, size, plan and error comes from the model.
Long operations run on a worker thread; the UI polls a queue (Tk is never touched off-thread)."""
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import icons, tree as treemod
from .model import CancelToken, find_packs

BIG = ("Segoe UI", 16, "bold")
MID = ("Segoe UI", 12)
SMALL = ("Segoe UI", 10)


class App(object):
    def __init__(self, model, root=None):
        self.m = model
        self.root = root or tk.Tk()
        self.root.minsize(520, 560)
        self._busy = None
        self.home = ttk.Frame(self.root, padding=16)
        self.home.pack(fill="both", expand=True)
        self.build_home()
        out = getattr(self.m, "self_update_outcome", None)
        if out is not None and out.kind is not None:      # a program update was rolled back or not applied: say so
            self.root.after(300, self.show_startup_note)  # once the window is up, so the start is already confirmed

    # ---- helpers ------------------------------------------------------------------------------------
    @property
    def t(self):
        return self.m.t

    def icon_canvas(self, parent, name, size=64, bg=None):
        c = tk.Canvas(parent, width=size, height=size, highlightthickness=0, bg=bg or self.root.cget("bg"))
        icons.draw(c, name, size)
        return c

    def run_task(self, fn, done, message=None, parent=None, progress=False, cancel_body=None):
        """Run fn() (a model call returning Result) on a worker thread; done(result) on the Tk thread.
        progress=True: fn is called as fn(report) and report(fraction|None, text) drives the bar.
        cancel_body (a strings key): the task can be stopped. A Cancel button appears; it asks first (a stray
        click must not throw away hours of work), then sets a CancelToken. fn is then called with the token
        as its last argument: fn(cancel) or fn(report, cancel). The window stays until the worker returns."""
        win = tk.Toplevel(parent or self.root)
        win.title(self.t("app.title"))
        win.transient(parent or self.root)
        win.protocol("WM_DELETE_WINDOW", lambda: None)          # no closing mid-write
        label = ttk.Label(win, text=message or self.t("common.working"), font=MID, padding=20, wraplength=360)
        label.pack()
        bar = ttk.Progressbar(win, mode="indeterminate", length=320, maximum=1000)
        bar.pack(padx=20, pady=(0, 20))
        bar.start(12)
        token = CancelToken() if cancel_body else None
        if token:
            btn = ttk.Button(win, text=self.t("common.cancel"))
            btn.pack(pady=(0, 16))

            def stop():
                if not messagebox.askyesno(self.t("cancel.title"), self.t(cancel_body), parent=win):
                    return
                token.set()
                btn.config(state="disabled")
                state["stopping"] = True
                label.config(text=self.t("cancel.stopping"))
            btn.config(command=stop)
        win.grab_set()
        q = queue.Queue()
        latest = {"v": None}                                    # worker writes, Tk thread reads
        state = {"det": False, "stopping": False}

        def report(frac, text):
            latest["v"] = (frac, text)
        extra = (token,) if token else ()
        threading.Thread(target=lambda: q.put(fn(*((report,) if progress else ()) + extra)), daemon=True).start()

        def poll():
            ask = self.m.broker.take()
            if ask is not None and ask.kind == "selfupdate":    # a newer program: ask before downloading
                ask.answer(self.ask_selfupdate(ask.host, win))
            elif ask is not None:                               # the fetcher wants to use a backup server on the internet
                ask.answer(self.ask_clearnet(ask.kind, ask.host, win))
            try:
                res = q.get_nowait()
            except queue.Empty:
                v = latest["v"]
                if v is not None and not state["stopping"]:
                    frac, text = v
                    label.config(text=text)
                    if frac is None and state["det"]:
                        bar.config(mode="indeterminate")
                        bar.start(12)
                        state["det"] = False
                    elif frac is not None:
                        if not state["det"]:
                            bar.stop()
                            bar.config(mode="determinate")
                            state["det"] = True
                        bar["value"] = int(frac * 1000)
                self.root.after(100, poll)
                return
            bar.stop()
            win.grab_release()
            win.destroy()
            done(res)
        self.root.after(100, poll)

    def ask_clearnet(self, kind, host, parent=None):
        """The warning before a clearnet backup server is used, asked every time. Anything but the Connect button
        (including closing the window) means No."""
        title, lines, yes, no = self.m.clearnet_text(kind, host)
        return self.message([title] + lines, "warn", parent=parent, buttons=[(no, False), (yes, True)]) is True

    def ask_selfupdate(self, text, parent=None):
        """The question before a newer program is downloaded. text = (title, body) from selfupdate.offer_text. Anything
        but the Download button (including closing the window) means No."""
        yes, no = self.m.self_update_labels()
        return self.message(list(text), "newer", parent=parent, buttons=[(no, False), (yes, True)]) is True

    def show_startup_note(self):
        """Once at start-up: a program update was rolled back or could not be put in place (and nothing else)."""
        note = self.m.startup_note()
        if note is None:
            return
        title, text, detail = note
        buttons = [(self.t("common.ok"), "ok")]
        if detail and detail not in text:
            buttons.append((self.t("common.details"), "detail"))
        if self.message([title, text], "warn", buttons=buttons) == "detail":
            self.message([self.t("common.details"), detail], "warn")

    def ask_restart(self, plan, again=False):
        """After a program update was downloaded: say it needs a restart and offer one. True when the program is
        closing for it (the online update in progress is dropped; nothing was changed by it)."""
        title, body, now, later = self.m.restart_text(again)
        if self.message([title, body], "ok", buttons=[(later, "later"), (now, "now")]) != "now":
            return False
        self.m.online_cancel(plan)
        self.m.restart_requested = True                      # __main__ starts the program again after the window closes
        self.root.destroy()
        return True

    def message(self, lines, icon="ok", title=None, parent=None, buttons=None, choice=None):
        """Modal picture + text box. buttons: [(label, value)]; returns the clicked value.
        choice: (tk.StringVar, [(label, value)]) adds radio buttons above the buttons; read the variable afterwards."""
        win = tk.Toplevel(parent or self.root)
        win.title(title or self.t("app.title"))
        win.transient(parent or self.root)
        out = {"v": None}
        body = ttk.Frame(win, padding=16)
        body.pack(fill="both", expand=True)
        self.icon_canvas(body, icon, 64).grid(row=0, column=0, rowspan=2, padx=(0, 16), sticky="n")
        if isinstance(lines, str):
            lines = [lines]
        ttk.Label(body, text=lines[0], font=BIG, wraplength=380, justify="left").grid(row=0, column=1, sticky="w")
        ttk.Label(body, text="\n".join(lines[1:]), font=MID, wraplength=380, justify="left").grid(
            row=1, column=1, sticky="nw", pady=(8, 0))
        row = 2
        if choice:
            var, options = choice
            box = ttk.Frame(body)
            box.grid(row=row, column=0, columnspan=2, pady=(12, 0), sticky="w")
            for label, v in options:
                ttk.Radiobutton(box, text=label, variable=var, value=v).pack(side="left", padx=(0, 16))
            row += 1
        bar = ttk.Frame(body)
        bar.grid(row=row, column=0, columnspan=2, pady=(16, 0), sticky="e")

        def pick(v):
            out["v"] = v
            win.destroy()
        for label, v in (buttons or [(self.t("common.ok"), True)]):
            ttk.Button(bar, text=label, command=lambda v=v: pick(v)).pack(side="left", padx=4)
        win.grab_set()
        self.root.wait_window(win)
        return out["v"]

    def show_error(self, ev, parent=None):
        lines = [ev.title, ev.body] + ([ev.hint] if ev.hint else [])
        buttons = [(self.t("common.ok"), "ok")]
        if ev.free_up:
            buttons.insert(0, (self.t("import.free_up"), "free"))
        if ev.detail:
            buttons.append((self.t("common.details"), "detail"))
        v = self.message(lines, ev.icon, parent=parent, buttons=buttons)
        if v == "detail":
            self.message([self.t("common.details"), ev.detail], "warn", parent=parent)
        return v == "free"

    # ---- home ---------------------------------------------------------------------------------------
    def build_home(self):
        for w in self.home.winfo_children():
            w.destroy()
        self.root.title(self.t("app.title"))
        top = ttk.Frame(self.home)
        top.pack(fill="x")
        ttk.Button(top, text=self.t("btn.lang"), command=self.toggle_lang).pack(side="right")
        for icon, key, cmd in (("download", "btn.update", self.on_update), ("usb", "btn.import", self.on_import),
                               ("share", "btn.share", self.on_share)):
            self.card(icon, self.t(key), self.t(key + ".sub"), cmd)
        row = ttk.Frame(self.home)
        row.pack(fill="x", pady=(12, 0))
        ttk.Button(row, text=self.t("btn.library"), command=self.on_library).pack(side="left")
        ttk.Button(row, text=self.t("check.btn"), command=self.on_check).pack(side="left", padx=(8, 0))
        ttk.Button(row, text=self.t("help.btn"), command=lambda: HelpWindow(self)).pack(side="left", padx=(8, 0))
        self.free_lbl = ttk.Label(row, text="", font=SMALL)
        self.free_lbl.pack(side="right")
        r = self.m.home_info()
        if r.ok:
            self.free_lbl.config(text=r.value["free_text"])

    def card(self, icon, title, sub, cmd):
        f = tk.Frame(self.home, bd=2, relief="groove", cursor="hand2", bg="#f7fafc")
        f.pack(fill="x", pady=8, ipady=8)
        c = self.icon_canvas(f, icon, 72, "#f7fafc")
        c.pack(side="left", padx=16)
        txt = tk.Frame(f, bg="#f7fafc")
        txt.pack(side="left", fill="x", expand=True)
        tk.Label(txt, text=title, font=BIG, bg="#f7fafc", anchor="w").pack(fill="x")
        tk.Label(txt, text=sub, font=SMALL, bg="#f7fafc", anchor="w", wraplength=330, justify="left").pack(fill="x")
        for w in (f, c, txt) + tuple(txt.winfo_children()):
            w.bind("<Button-1>", lambda e, cmd=cmd: cmd())
        f.bind("<Return>", lambda e, cmd=cmd: cmd())
        f.configure(takefocus=True)

    def toggle_lang(self):
        self.m.set_language("es" if self.m.lang == "en" else "en")
        self.build_home()

    # ---- button 2: import -----------------------------------------------------------------------------
    def on_import(self):
        folder = filedialog.askdirectory(title=self.t("import.choose"), mustexist=True)
        if not folder:
            return
        packs = find_packs(folder)
        if not packs:
            self.message([self.t("import.none_found")], "pack_broken")
            return
        pack = packs[0] if len(packs) == 1 else self.choose(self.t("import.which"), packs)
        if pack:
            self.import_from(pack)

    def choose(self, prompt, options):
        win = tk.Toplevel(self.root)
        win.transient(self.root)
        win.title(self.t("app.title"))
        ttk.Label(win, text=prompt, font=MID, padding=12).pack()
        lb = tk.Listbox(win, width=60, height=min(8, len(options)), font=SMALL)
        for o in options:
            lb.insert("end", o)
        lb.selection_set(0)
        lb.pack(padx=12)
        out = {"v": None}

        def ok():
            sel = lb.curselection()
            out["v"] = options[sel[0]] if sel else None
            win.destroy()
        ttk.Button(win, text=self.t("common.ok"), command=ok).pack(pady=12)
        win.grab_set()
        self.root.wait_window(win)
        return out["v"]

    def import_from(self, pack):
        self.run_task(lambda: self.m.preview_import(pack), lambda r: self.after_preview(r, pack))

    def after_preview(self, r, pack):
        if not r.ok:
            if self.show_error(r.error):
                self.free_up_flow(r.error.shortfall)
            return
        pv = r.value
        buttons = [(self.t("common.cancel"), "cancel")]
        if pv.can_import:
            buttons.insert(0, (self.t("import.go"), "go"))
        if pv.offer_free_up:
            buttons.insert(0, (self.t("import.free_up"), "free"))
        v = self.message(pv.lines, "ok" if pv.can_import or pv.nothing_to_do else "nospace", buttons=buttons)
        if v == "go":
            self.run_task(lambda: self.m.review_changes(pack), lambda rr: self.after_review_import(rr, pack))
        elif v == "free":
            self.free_up_flow(pv.shortfall, then=lambda: self.import_from(pack))

    def after_review_import(self, r, pack):
        """The change screens for a USB or friend's pack (Updates, Removed), then the import with the choices."""
        if not r.ok:
            self.show_error(r.error)
            return
        accept = delete = None
        if r.value.needs_review:
            choices = self.ask_changes(r.value, pack, None, online=False,
                                       free_then=lambda: self.import_from(pack))
            if choices is None:
                return
            accept, delete = choices
        self.run_task(lambda rep: self.m.run_import(pack, progress=rep, accept_updates=accept, delete_removed=delete),
                      self.after_import, progress=True)

    def after_import(self, r):
        if not r.ok:
            if self.show_error(r.error):
                self.free_up_flow(r.error.shortfall)
            return
        view = r.value
        buttons = [(self.t("common.ok"), "ok")]
        if view.moved:                                         # moves were applied by themselves; show them after
            buttons.insert(0, (self.t("changes.moved.show"), "moved"))
        if view.report_path:                                   # the change report this update wrote, in _Removed/
            buttons.insert(0, (self.t("report.show"), "report"))
        while True:
            choice = self.message(view.lines, "warn" if view.partial else "ok", buttons=buttons)
            if choice == "moved":
                ChangeWindow(self, self.m.moved_list(view)).run()
            elif choice == "report":
                self.show_report(view.report_path)
            else:
                break
        self.build_home()
        self.show_notice(self.m.pending_notice())

    def show_report(self, path):
        """The change report (_Removed/WHAT CHANGED.txt) in a read-only window; waits until it is closed. Text only:
        nothing is opened outside the program."""
        win = tk.Toplevel(self.root)
        win.title(self.t("report.show"))
        win.geometry("760x560")
        win.minsize(520, 360)
        win.transient(self.root)
        win.bind("<Escape>", lambda e: win.destroy())
        body = ttk.Frame(win, padding=12)
        body.pack(fill="both", expand=True)
        text = tk.Text(body, wrap="word", font=SMALL, padx=10, pady=6, borderwidth=0)
        sb = ttk.Scrollbar(body, command=text.yview)
        text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        text.insert("1.0", self.m.report_text(path))
        text.config(state="disabled")
        ttk.Button(win, text=self.t("common.close"), command=win.destroy).pack(pady=(0, 10))
        self.root.wait_window(win)

    # ---- the change screens: Updates, Removed; the Moved list comes after the apply --------------
    def ask_changes(self, cs, pack, selection, online, free_then=None):
        """Show the Updates screen and then the Removed screen when they have lines. Returns (accept_updates,
        delete_removed) for the apply, or None when the user cancelled (nothing was changed). Unticking updates can
        make a download fit; deleting always asks first."""
        if cs.updates.items:
            while True:
                if ChangeWindow(self, cs.updates).run() != "go":
                    return None
                fit = self.m.check_choices(pack, selection, cs, online)
                if not fit.ok:
                    self.show_error(fit.error)
                    return None
                pv = fit.value
                if pv.fits:
                    break
                v = self.message([self.t("err.space.title"), self.t("changes.updates.nofit", short=self.t.size(pv.shortfall))],
                                 "nospace", buttons=[(self.t("import.free_up"), "free"), (self.t("common.back"), "back")])
                if v == "free":
                    self.free_up_flow(pv.shortfall, then=free_then or self.on_update)
                    return None
        if cs.removed.items:
            while True:
                if ChangeWindow(self, cs.removed).run() != "go":
                    return None
                ask = self.m.delete_removed_text(cs)
                if ask is None:
                    break
                title, body, yes = ask
                if self.message([title, body], "warn", buttons=[(yes, "yes"), (self.t("common.back"), "back")]) == "yes":
                    break
        return cs.accept_updates(), cs.delete_removed()

    def show_notice(self, notice, parent=None):
        """A notice from the publisher: plain text in a window of its own. Got it records it as seen on the drive;
        Remind me later (or closing the window) does not. Nothing in it is a link or a button that does anything."""
        if notice is None:
            return
        v = self.message(notice.lines, "ok", title=self.t("notice.heading"), parent=parent,
                         buttons=[(self.t("notice.later"), "later"), (self.t("notice.gotit"), "got")])
        if v == "got":
            self.m.notice_seen(notice)

    # ---- button 1: online -------------------------------------------------------------------------------
    def on_update(self):
        self.run_task(lambda rep, cancel: self.m.online_preview(progress=rep, cancel=cancel),
                      self.after_online_preview, self.t("online.checking"), progress=True,
                      cancel_body="cancel.online.body")

    def after_online_preview(self, r):
        if not r.ok:
            self.show_error(r.error)
            if r.error.key != "stopped":
                self.show_notice(self.m.pending_notice())      # no network: the notice stored on the drive
            return
        plan, pv = r.value, r.value.view
        self.show_notice(plan.notice)                          # before any download is offered
        if not self.m.self_update_possible():
            self.show_online_plan(plan)
            return
        self.run_task(lambda rep, cancel: self.m.self_update(progress=rep, cancel=cancel),
                      lambda r2: self.after_self_update(r2, plan), self.t("selfupdate.checking"), progress=True,
                      cancel_body="cancel.online.body")

    def after_self_update(self, r, plan):
        """A newer program was found and downloaded, declined, refused or absent; the library update goes on in every
        case but Cancel and a restart."""
        if not r.ok:
            self.show_error(r.error)
            if r.error.key == "stopped":
                self.m.online_cancel(plan)
                return
        elif r.value.staged or r.value.waiting:
            if self.ask_restart(plan, again=not r.value.staged):
                return
        self.show_online_plan(plan)

    def show_online_plan(self, plan):
        pv = plan.view
        cat = self.m.catalogue_view(plan)
        if cat is not None:                                    # the chooser replaces the one-line preview
            ChooserWindow(self, cat, plan)
            return
        buttons = [(self.t("common.cancel"), "cancel")]
        if pv.can_import:
            buttons.insert(0, (self.t("online.go"), "go"))
        if pv.offer_free_up:
            buttons.insert(0, (self.t("import.free_up"), "free"))
        var, choice = tk.StringVar(value=plan.mode), None            # per update; nothing is saved anywhere
        if plan.can_choose_mode and pv.can_import:
            choice = (var, [(self.t("online.mode.normal"), "fast"), (self.t("online.mode.slow"), "slow")])
        v = self.message(pv.lines, "ok" if pv.can_import or pv.nothing_to_do else "nospace", buttons=buttons,
                         choice=choice)
        if v == "go":
            mode = var.get() if choice else None
            self.run_task(lambda rep, cancel: self.m.online_apply(plan, progress=rep, cancel=cancel, mode=mode),
                          self.after_import, self.t("online.downloading"), progress=True,
                          cancel_body="cancel.online.body")
            return
        self.m.online_cancel(plan)
        if v == "free":
            self.free_up_flow(pv.shortfall, then=self.on_update)

    def start_download(self, plan, selection, mode):
        """After the chooser: look at what the update would change (Updates, Removed), then download and apply."""
        self.run_task(lambda: self.m.review_changes(plan.pack_dir, selection),
                      lambda r: self.after_review(r, plan, selection, mode), self.t("online.checking"))

    def after_review(self, r, plan, selection, mode):
        if not r.ok:
            self.show_error(r.error)
            self.m.online_cancel(plan)
            return
        accept = delete = None
        if r.value.needs_review:
            choices = self.ask_changes(r.value, plan.pack_dir, selection, online=True)
            if choices is None:
                self.m.online_cancel(plan)                      # nothing was saved or changed
                return
            accept, delete = choices
        self.run_task(lambda rep, cancel: self.m.online_apply(plan, progress=rep, cancel=cancel, mode=mode,
                                                               selection=selection, accept_updates=accept,
                                                               delete_removed=delete),
                      self.after_import, self.t("online.downloading"), progress=True,
                      cancel_body="cancel.online.body")

    # ---- button 3: pack for a friend ----------------------------------------------------------------------
    def on_share(self):
        v = self.message(self.t("share.title"), "share", buttons=[
            (self.t("share.have_request"), "fill"), (self.t("share.need_request"), "req"),
            (self.t("common.cancel"), None)])
        if v == "fill":
            req = filedialog.askopenfilename(title=self.t("share.choose_request"),
                                             filetypes=[("Request", "*.json"), ("*", "*.*")])
            out = req and filedialog.askdirectory(title=self.t("share.choose_out"), mustexist=True)
            if req and out:
                self.run_task(lambda: self.m.preview_fill(req, out), lambda r: self.after_fill_preview(r, req, out),
                              self.t("share.working"))
        elif v == "req":
            out = filedialog.asksaveasfilename(title=self.t("share.choose_out_req"), defaultextension=".json",
                                               initialfile="request.json")
            if out:
                from tkinter import simpledialog
                gb = simpledialog.askfloat(self.t("app.title"), self.t("share.req_gb"), minvalue=0, parent=self.root)
                if gb is not None:
                    r = self.m.make_request(out, max_gb=gb)
                    if r.ok:
                        self.message(self.t("share.req_done"), "ok")
                    else:
                        self.show_error(r.error)

    def after_fill_preview(self, r, req, out):
        if not r.ok:
            self.show_error(r.error)
            return
        pv = r.value
        buttons = [(self.t("common.cancel"), "cancel")]
        if pv.can_make:
            buttons.insert(0, (self.t("share.go"), "go"))
        v = self.message(pv.lines, "ok" if pv.can_make else ("warn" if not pv.shortfall else "nospace"),
                         buttons=buttons)
        if v == "go":
            self.run_task(lambda rep: self.m.make_pack(req, out, progress=rep), self.after_fill,
                          self.t("share.working"), progress=True)

    def after_fill(self, r):
        if not r.ok:
            self.show_error(r.error)
            return
        self.message(r.value.lines, "ok" if r.value.sent_any else "warn")

    # ---- free up space ---------------------------------------------------------------------------------
    def free_up_flow(self, shortfall=0, then=None):
        r = self.m.free_up_suggestions(shortfall)
        if not r.ok:
            self.show_error(r.error)
            return
        items = r.value
        if not items:
            self.message(self.t("free.nothing"), "warn")
            return
        win = tk.Toplevel(self.root)
        win.title(self.t("free.title"))
        win.transient(self.root)
        ttk.Label(win, text=self.t("free.intro"), font=MID, wraplength=460, padding=12).pack()
        if shortfall:
            ttk.Label(win, text=self.t("free.need", short=self.t.size(shortfall)), font=BIG).pack()
        vars_ = []
        box = ttk.Frame(win, padding=12)
        box.pack(fill="both", expand=True)
        total = ttk.Label(win, text="", font=MID, padding=8)
        total.pack()

        def refresh(*_a):
            n = sum(i.bytes for i, v in zip(items, vars_) if v.get())
            msg = self.t("free.selected", size=self.t.size(n))
            if shortfall and n >= shortfall:
                msg += "  " + self.t("free.enough")
            total.config(text=msg)
        for it in items:
            v = tk.BooleanVar(value=False)            # never pre-ticked: the user decides
            v.trace_add("write", refresh)
            vars_.append(v)
            label = "%s  -  %s  -  %s%s" % (self.m.type_label(it.ctype), it.title, self.t.size(it.bytes),
                                            "  " + self.t("free.whole") if it.atomic else "")
            ttk.Checkbutton(box, text=label, variable=v).pack(anchor="w", pady=2)
        refresh()
        bar = ttk.Frame(win, padding=12)
        bar.pack()

        def go():
            chosen = [i for i, v in zip(items, vars_) if v.get()]
            if not chosen:
                return
            title, body = self.m.confirm_free_up_text(chosen)
            if not messagebox.askyesno(title, body, parent=win):
                return
            res = self.m.apply_free_up(chosen)
            win.destroy()
            if res.ok:
                self.message(self.t("free.done", size=self.t.size(res.value)), "ok")
                self.build_home()
                if then:
                    then()
            else:
                self.show_error(res.error)
        ttk.Button(bar, text=self.t("lib.remove"), command=go).pack(side="left", padx=6)
        ttk.Button(bar, text=self.t("common.cancel"), command=win.destroy).pack(side="left", padx=6)
        win.grab_set()

    # ---- library browser ---------------------------------------------------------------------------------
    def on_library(self):
        LibraryWindow(self)

    # ---- check my drive (only ever started by the user) --------------------------------------------------
    def on_check(self):
        r = self.m.check_options()
        if not r.ok:
            self.show_error(r.error)
            return
        opt = self.pick_check(r.value)
        if opt is not None:
            self.run_task(lambda rep, cancel: self.m.check_drive(progress=rep, cancel=cancel, mode=opt.mode,
                                                                   resume=opt.resume, fresh=opt.fresh),
                          self.after_check, self.t("check.title"), progress=True, cancel_body="cancel.check.body")

    def pick_check(self, options):
        """The mode picker: one radio button per way to check, each with the plain sentence on what it proves and
        does not prove. Quick is preselected. Returns the CheckOption, or None."""
        win = tk.Toplevel(self.root)
        win.title(self.t("check.title"))
        win.transient(self.root)
        out = {"v": None}
        body = ttk.Frame(win, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=self.t("check.intro"), font=MID, wraplength=520, justify="left").pack(anchor="w")
        var = tk.StringVar(value=options.default)
        for o in options.options:
            ttk.Radiobutton(body, text=o.label, variable=var, value=o.key).pack(anchor="w", pady=(10, 0))
            ttk.Label(body, text=o.says, font=SMALL, wraplength=500, justify="left").pack(anchor="w", padx=(24, 0))
        bar = ttk.Frame(body)
        bar.pack(fill="x", pady=(16, 0))

        def go():
            out["v"] = options.get(var.get())
            win.destroy()
        ttk.Button(bar, text=self.t("common.cancel"), command=win.destroy).pack(side="right", padx=4)
        ttk.Button(bar, text=self.t("check.go"), command=go).pack(side="right", padx=4)
        win.bind("<Escape>", lambda e: win.destroy())
        win.grab_set()
        self.root.wait_window(win)
        return out["v"]

    def after_check(self, r):
        if not r.ok:
            self.show_error(r.error)
            return
        view = r.value
        buttons = [(self.t("common.cancel"), "close")]
        if view.can_repair:
            buttons.insert(0, (self.t("check.fix"), "fix"))
        v = self.message(view.lines, "ok" if view.report is None or view.report.clean else "warn",
                         title=self.t("check.title"), buttons=buttons)
        if v != "fix":
            return
        title, body = self.m.confirm_repair_text(view)
        if self.message(body, "warn", title=title,
                        buttons=[(self.t("check.fix"), "yes"), (self.t("common.cancel"), None)]) == "yes":
            self.run_task(lambda: self.m.repair_drive(view), self.after_repair, self.t("common.working"))

    def after_repair(self, r):
        if not r.ok:
            self.show_error(r.error)
            return
        self.message(r.value, "ok")


class LibraryWindow(object):
    def __init__(self, app):
        self.app, self.m = app, app.m
        self.win = tk.Toplevel(app.root)
        self.win.title(self.m.t("lib.title"))
        self.win.geometry("760x540")
        tv = ttk.Treeview(self.win, columns=("size", "status"), selectmode="extended")
        tv.heading("#0", text=self.m.t("lib.col.name"))
        tv.heading("size", text=self.m.t("lib.col.size"))
        tv.heading("status", text=self.m.t("lib.col.status"))
        tv.column("#0", width=380)
        tv.column("size", width=100, anchor="e")
        tv.column("status", width=140)
        sb = ttk.Scrollbar(self.win, command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        self.tv = tv
        self.info = ttk.Label(self.win, text="", font=SMALL, wraplength=720)
        bar = ttk.Frame(self.win, padding=8)
        bar.pack(side="bottom", fill="x")
        self.info.pack(side="bottom", fill="x", padx=8)
        sb.pack(side="right", fill="y")
        tv.pack(side="left", fill="both", expand=True)
        for key, cmd in (("lib.remove", self.remove), ("lib.restore", self.restore),
                         ("lib.free_up", lambda: app.free_up_flow(0, then=self.reload))):
            ttk.Button(bar, text=self.m.t(key), command=cmd).pack(side="left", padx=4)
        tv.bind("<<TreeviewOpen>>", self.on_open)
        tv.bind("<<TreeviewSelect>>", self.on_select)
        self.reload()

    def reload(self):
        self.tv.delete(*self.tv.get_children())
        r = self.m.browse()
        if not r.ok:
            self.app.show_error(r.error, parent=self.win)
            return
        self.nodes = {}
        if not r.value:
            self.info.config(text=self.m.t("lib.empty"))
        for root in r.value:
            self.insert("", root)

    def insert(self, parent, node):
        self.nodes[node.id] = node
        label = node.label if node.kind != "collection" else "%s  (%s)" % (node.label, self.m.type_label(node.ctype))
        self.tv.insert(parent, "end", iid=node.id, text=label, open=False,
                       values=(self.m.t.size(node.size), self.m.status_label(node.status)))
        if node.children:
            self.tv.insert(node.id, "end", iid=node.id + " //stub")          # lazy: filled on open

    def on_open(self, _e):
        iid = self.tv.focus()
        stub = iid + " //stub"
        if self.tv.exists(stub):
            self.tv.delete(stub)
            for c in self.nodes[iid].children:
                self.insert(iid, c)

    def selected(self):
        return [self.nodes[i] for i in self.tv.selection() if i in self.nodes]

    def on_select(self, _e):
        sel = self.selected()
        if len(sel) == 1 and sel[0].kind == "collection":
            self.info.config(text=self.m.collection_totals(sel[0]) + (
                "  " + self.m.t("lib.atomic_note") if sel[0].atomic else ""))
        elif sel and sel[0].atomic:
            self.info.config(text=self.m.t("lib.atomic_note"))
        elif sel and sel[0].status == treemod.KEPT:
            self.info.config(text=self.m.t("lib.kept.note"))
        else:
            self.info.config(text="")

    def remove(self):
        sel = self.selected()
        if not sel:
            return self.info.config(text=self.m.t("lib.select_first"))
        plan = self.m.plan_remove(sel)
        if plan.empty:
            return self.info.config(text=self.m.t(plan.blocked))
        title, body = self.m.confirm_remove_text(plan)
        if not messagebox.askyesno(title, body, parent=self.win):
            return
        r = self.m.apply_remove(plan)
        if r.ok:
            self.info.config(text=self.m.t("lib.remove.done", size=self.m.t.size(r.value)))
            self.reload()
            self.app.build_home()
        else:
            self.app.show_error(r.error, parent=self.win)

    def restore(self):
        sel = self.selected()
        if not sel:
            return self.info.config(text=self.m.t("lib.select_first"))
        plan = treemod.plan_restore(sel)
        if plan.empty:
            return self.info.config(text=self.m.t(plan.blocked))
        title, body = self.m.confirm_restore_text()
        if not messagebox.askyesno(title, body, parent=self.win):
            return
        r = self.m.apply_restore(plan)
        if r.ok:
            self.info.config(text=self.m.t("lib.restore.done"))
            self.reload()
        else:
            self.app.show_error(r.error, parent=self.win)


class ChooserWindow(object):
    """What to download: a lazy tree with tick boxes, a name search, a file-type list and the fits/does-not-fit bar.
    All decisions are the Chooser's (launcher/chooser.py); this only draws them. Groups start closed and build their
    lines when opened. Tested through the model tests and, where Tk exists, the smoke test; not run on Windows here."""

    TICK = {"on": "[x]", "off": "[ ]", "part": "[-]"}

    def __init__(self, app, chooser, plan):
        self.app, self.ch, self.plan, self.m = app, chooser, plan, app.m
        t = self.t = self.m.t
        self.nodes, self.searching, self._after = {}, False, None
        self.win = win = tk.Toplevel(app.root)
        win.title(t("chooser.title"))
        win.geometry("860x660")
        win.minsize(640, 520)
        win.transient(app.root)
        win.protocol("WM_DELETE_WINDOW", self.cancel)
        win.bind("<Escape>", lambda e: self.cancel())
        top = ttk.Frame(win, padding=(12, 10, 12, 0))
        top.pack(fill="x")
        ttk.Label(top, text="\n".join(chooser.intro_lines() + [t("chooser.keys")] + plan.extra_lines),
                  font=SMALL, wraplength=800, justify="left").pack(fill="x")
        row = ttk.Frame(win, padding=(12, 8, 12, 0))
        row.pack(fill="x")
        ttk.Label(row, text=t("chooser.search"), font=SMALL).pack(side="left")
        self.query = tk.StringVar()
        self.entry = ttk.Entry(row, textvariable=self.query, width=28)
        self.entry.pack(side="left", padx=6)
        self.query.trace_add("write", self.on_query)
        ttk.Button(row, text=t("chooser.search.clear"), command=lambda: self.query.set("")).pack(side="left")
        ttk.Label(row, text=t("chooser.types"), font=SMALL).pack(side="left", padx=(16, 4))
        self.types = [(None, t("chooser.type.all"))] + [(k, chooser.type_label(k, n)) for k, n in chooser.file_types()]
        self.type_box = ttk.Combobox(row, state="readonly", width=18, values=[x[1] for x in self.types])
        self.type_box.current(0)
        self.type_box.pack(side="left")
        self.type_box.bind("<<ComboboxSelected>>", self.on_type)
        self.found = ttk.Label(win, text="", font=SMALL, padding=(12, 2, 12, 0))
        self.found.pack(fill="x")
        mid = ttk.Frame(win, padding=(12, 4, 12, 0))
        mid.pack(fill="both", expand=True)
        tv = ttk.Treeview(mid, columns=("tick", "size", "have", "status"), selectmode="browse")
        for col, key, width, anchor in (("#0", "chooser.col.name", 360, "w"), ("tick", "", 40, "center"),
                                        ("size", "chooser.col.size", 80, "e"), ("have", "chooser.col.have", 110, "e"),
                                        ("status", "chooser.col.status", 120, "w")):
            tv.heading(col, text=t(key) if key else "")
            tv.column(col, width=width, anchor=anchor, stretch=(col == "#0"))
        sb = ttk.Scrollbar(mid, command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tv.pack(side="left", fill="both", expand=True)
        self.tv = tv
        tv.bind("<<TreeviewOpen>>", self.on_open)
        tv.bind("<space>", self.on_space)
        tv.bind("<Button-1>", self.on_click, add="+")
        tv.bind("<Double-1>", self.on_double)
        tv.bind("<Return>", self.on_double)
        foot = ttk.Frame(win, padding=(12, 6, 12, 10))
        foot.pack(fill="x")
        self.found_btns = ttk.Frame(foot)
        ttk.Button(self.found_btns, text=t("chooser.tick_found"), command=lambda: self.tick_found(True)).pack(side="left")
        ttk.Button(self.found_btns, text=t("chooser.untick_found"), command=lambda: self.tick_found(False)).pack(
            side="left", padx=6)
        self.found_btns.pack(fill="x")
        self.found_btns.pack_forget()
        self.fit_text = ttk.Label(foot, text="", font=MID, wraplength=800, justify="left")
        self.fit_text.pack(fill="x")
        self.bar = ttk.Progressbar(foot, mode="determinate", maximum=1000, length=600)
        self.bar.pack(fill="x", pady=4)
        ttk.Label(foot, text=t("chooser.privacy"), font=SMALL, wraplength=800, justify="left").pack(fill="x")
        buttons = ttk.Frame(foot)
        buttons.pack(fill="x", pady=(8, 0))
        self.mode = tk.StringVar(value=plan.mode)
        if plan.can_choose_mode:
            for label, v in ((t("online.mode.normal"), "fast"), (t("online.mode.slow"), "slow")):
                ttk.Radiobutton(buttons, text=label, variable=self.mode, value=v).pack(side="left", padx=(0, 12))
        self.go_btn = ttk.Button(buttons, text=t("online.go"), command=self.go)
        ttk.Button(buttons, text=t("common.cancel"), command=self.cancel).pack(side="right", padx=4)
        self.go_btn.pack(side="right", padx=4)
        self.free_btn = ttk.Button(buttons, text=t("import.free_up"), command=self.free_up)
        self.free_btn.pack(side="right", padx=4)
        self.fill_roots()
        self.update_fit()
        win.grab_set()
        self.entry.focus_set()

    # -- drawing ---------------------------------------------------------------------------------------
    def put(self, parent, node):
        row = self.ch.row(node)
        self.nodes[node.id] = node
        self.tv.insert(parent, "end", iid=node.id, text=row.label, open=False,
                       values=(self.TICK[row.state] if node.kind != "more" else "", row.size, row.have, row.status))
        if self.ch.has_children(node):
            self.tv.insert(node.id, "end", iid=node.id + " //stub")      # lazy: filled when opened

    def fill_roots(self):
        self.tv.delete(*self.tv.get_children())
        self.nodes = {}
        if self.searching:
            found, total = self.ch.search(self.query.get())
            for n in found:
                self.put("", n)
            if not total:
                self.found.config(text=self.t("chooser.found.none"))
            elif total > len(found):
                self.found.config(text=self.t("chooser.found.cap", n=total, shown=len(found)))
            else:
                self.found.config(text=self.t("chooser.found", n=total))
            self.found_btns.pack(fill="x", before=self.fit_text) if total else self.found_btns.pack_forget()
        else:
            self.found.config(text="")
            self.found_btns.pack_forget()
            for n in self.ch.roots():
                self.put("", n)
        kids = self.tv.get_children()
        if kids:
            self.tv.focus(kids[0])
            self.tv.selection_set(kids[0])

    def refresh_rows(self):
        for iid, node in self.nodes.items():
            if self.tv.exists(iid):
                row = self.ch.row(node)
                self.tv.item(iid, text=row.label,
                             values=(self.TICK[row.state] if node.kind != "more" else "", row.size, row.have, row.status))

    def update_fit(self):
        fit = self.ch.fit()
        self.fit_text.config(text=fit.text)
        self.bar["value"] = int(fit.fraction * 1000)
        self.go_btn.config(state="normal" if fit.fits else "disabled")
        if fit.offer_free_up:
            self.free_btn.pack(side="right", padx=4)
        else:
            self.free_btn.pack_forget()

    # -- events ----------------------------------------------------------------------------------------
    def current(self):
        iid = self.tv.focus()
        return self.nodes.get(iid)

    def on_open(self, _e):
        node = self.current()
        if node is None:
            return
        stub = node.id + " //stub"
        if self.tv.exists(stub):
            self.tv.delete(stub)
            for c in self.ch.children(node):
                self.put(node.id, c)

    def on_space(self, _e):
        node = self.current()
        if node is not None and node.kind != "more":
            self.flip(node)
        return "break"

    def on_click(self, e):
        if self.tv.identify_region(e.x, e.y) == "cell" and self.tv.identify_column(e.x) == "#1":
            iid = self.tv.identify_row(e.y)
            node = self.nodes.get(iid)
            if node is not None and node.kind != "more":
                self.tv.focus(iid)
                self.flip(node)
                return "break"

    def on_double(self, _e):
        node = self.current()
        if node is None:
            return
        if node.kind == "more":
            parent = node.parent
            self.tv.delete(node.id)
            self.nodes.pop(node.id, None)
            for c in self.ch.more(parent):
                self.put(parent.id, c)
        elif node.kind == "file":
            self.flip(node)
        elif self.tv.item(node.id, "open") in (True, 1, "1"):
            self.tv.item(node.id, open=False)
        else:
            self.tv.item(node.id, open=True)
            self.on_open(None)

    def flip(self, node):
        self.ch.toggle(node)
        self.refresh_rows()
        self.update_fit()

    def on_query(self, *_a):
        if self._after is not None:
            self.win.after_cancel(self._after)
        self._after = self.win.after(250, self.apply_query)

    def apply_query(self):
        if self._after is not None:
            self.win.after_cancel(self._after)
            self._after = None
        self.searching = bool(self.query.get().strip())
        self.fill_roots()

    def on_type(self, _e):
        self.ch.set_filter(self.types[self.type_box.current()][0])
        self.fill_roots()
        self.update_fit()

    def tick_found(self, on):
        self.ch.set_found(on)
        self.refresh_rows()
        self.update_fit()

    def free_up(self):
        fit = self.ch.fit()
        self.app.free_up_flow(fit.shortfall, then=self.after_free)

    def after_free(self):
        try:
            self.ch.set_free(self.m.free_space())
            self.update_fit()
        except tk.TclError:
            pass

    def close(self):
        if self._after is not None:                    # a search typed a moment ago must not fire on a closed window
            self.win.after_cancel(self._after)
            self._after = None
        self.win.grab_release()
        self.win.destroy()

    def go(self):
        sel, mode = self.ch.selection(), (self.mode.get() if self.plan.can_choose_mode else None)
        self.close()
        self.app.start_download(self.plan, sel, mode)

    def cancel(self):
        self.close()
        self.m.online_cancel(self.plan)


class ChangeWindow(object):
    """One of the change screens: the Updates list, the Removed list, or the read-only Moved list. A flat list
    with tick boxes, a name search, Tick all and Untick all (they act on what the search found). All decisions are the
    ChangeList's (launcher/changes_view.py); this only draws them. Tested through the model tests and, where Tk exists, the
    smoke test; not run on Windows here. run() waits for the window and returns "go" (Continue), "cancel", or "close"
    (the read-only list)."""

    TICK = {True: "[x]", False: "[ ]"}
    TEXT = {"updates": ("changes.updates.title", "changes.updates.intro", "changes.col.replace"),
            "removed": ("changes.removed.title", "changes.removed.intro", "changes.col.delete"),
            "moved": ("changes.moved.title", "changes.moved.intro", None)}

    def __init__(self, app, cl):
        self.app, self.cl, self.m = app, cl, app.m
        t = self.t = self.m.t
        title, intro, tick_head = self.TEXT[cl.kind]
        self.result = "close" if not cl.tickable else "cancel"
        self._after = None
        self.win = win = tk.Toplevel(app.root)
        win.title(t(title))
        win.geometry("860x600")
        win.minsize(640, 460)
        win.transient(app.root)
        win.protocol("WM_DELETE_WINDOW", self.cancel)
        win.bind("<Escape>", lambda e: self.cancel())
        top = ttk.Frame(win, padding=(12, 10, 12, 0))
        top.pack(fill="x")
        ttk.Label(top, text=t(title), font=BIG).pack(anchor="w")
        ttk.Label(top, text=t(intro) + ("\n" + t("changes.keys") if cl.tickable else ""), font=SMALL, wraplength=800,
                  justify="left").pack(fill="x", pady=(4, 0))
        row = ttk.Frame(win, padding=(12, 8, 12, 0))
        row.pack(fill="x")
        ttk.Label(row, text=t("chooser.search"), font=SMALL).pack(side="left")
        self.query = tk.StringVar()
        self.entry = ttk.Entry(row, textvariable=self.query, width=30)
        self.entry.pack(side="left", padx=6)
        self.query.trace_add("write", self.on_query)
        ttk.Button(row, text=t("chooser.search.clear"), command=lambda: self.query.set("")).pack(side="left")
        if cl.tickable:
            ttk.Button(row, text=t("changes.none"), command=lambda: self.tick_all(False)).pack(side="right")
            ttk.Button(row, text=t("changes.all"), command=lambda: self.tick_all(True)).pack(side="right", padx=6)
        self.note = ttk.Label(win, text="", font=SMALL, padding=(12, 2, 12, 0))
        self.note.pack(fill="x")
        mid = ttk.Frame(win, padding=(12, 4, 12, 0))
        mid.pack(fill="both", expand=True)
        if cl.tickable:
            cols = (("#0", "changes.col.name", 300, "w"), ("tick", tick_head, 90, "center"),
                    ("where", "changes.col.where", 220, "w"), ("size", "changes.col.size", 80, "e"),
                    ("note", "changes.col.note", 110, "w"))
        else:
            cols = (("#0", "changes.col.name", 260, "w"), ("where", "changes.col.from", 280, "w"),
                    ("size", "changes.col.to", 280, "w"))
        tv = ttk.Treeview(mid, columns=[c[0] for c in cols[1:]], selectmode="browse")
        for col, key, width, anchor in cols:
            tv.heading(col, text=t(key))
            tv.column(col, width=width, anchor=anchor, stretch=(col == "#0"))
        sb = ttk.Scrollbar(mid, command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tv.pack(side="left", fill="both", expand=True)
        self.tv = tv
        if cl.tickable:
            tv.bind("<space>", self.on_space)
            tv.bind("<Button-1>", self.on_click, add="+")
            tv.bind("<Double-1>", self.on_space)
        foot = ttk.Frame(win, padding=(12, 6, 12, 10))
        foot.pack(fill="x")
        self.count = ttk.Label(foot, text="", font=MID)
        self.count.pack(fill="x")
        self.more = ttk.Label(foot, text="", font=SMALL)
        self.more.pack(fill="x")
        buttons = ttk.Frame(foot)
        buttons.pack(fill="x", pady=(8, 0))
        if cl.tickable:
            ttk.Button(buttons, text=t("common.cancel"), command=self.cancel).pack(side="right", padx=4)
            ttk.Button(buttons, text=t("changes.go"), command=self.go).pack(side="right", padx=4)
        else:
            ttk.Button(buttons, text=t("common.close"), command=self.cancel).pack(side="right", padx=4)
        self.fill()
        win.grab_set()
        self.entry.focus_set()

    # -- drawing -----------------------------------------------------------------------------------------
    def values(self, item):
        name, where, size, note, on = self.cl.row(item)
        if self.cl.tickable:
            return name, (self.TICK[on], where, size, note)
        return name, (where, size)

    def fill(self):
        self.tv.delete(*self.tv.get_children())
        shown, total = self.cl.shown()
        for item in shown:
            name, vals = self.values(item)
            self.tv.insert("", "end", iid=item["path"], text=name, values=vals)
        kids = self.tv.get_children()
        if kids:
            self.tv.focus(kids[0])
            self.tv.selection_set(kids[0])
        self.note.config(text=(self.t("chooser.found", n=total) + "  " + self.cl.scope_line()).strip()
                         if self.cl.searching else "")
        self.more.config(text=self.cl.more_line())
        self.update_count()

    def refresh_rows(self):
        for iid in self.tv.get_children():
            item = self.by_path(iid)
            if item is not None:
                self.tv.item(iid, values=self.values(item)[1])
        self.update_count()

    def by_path(self, path):
        for i in self.cl.items:
            if i["path"] == path:
                return i
        return None

    def update_count(self):
        self.count.config(text=self.cl.count_line() if self.cl.tickable else self.t("changes.moved.done", n=len(self.cl.items)))

    # -- events ------------------------------------------------------------------------------------------
    def flip(self, path):
        self.cl.toggle(path)
        self.refresh_rows()

    def on_space(self, _e):
        iid = self.tv.focus()
        if iid:
            self.flip(iid)
        return "break"

    def on_click(self, e):
        if self.tv.identify_region(e.x, e.y) == "cell" and self.tv.identify_column(e.x) == "#1":
            iid = self.tv.identify_row(e.y)
            if iid:
                self.tv.focus(iid)
                self.flip(iid)
                return "break"

    def on_query(self, *_a):
        if self._after is not None:
            self.win.after_cancel(self._after)
        self._after = self.win.after(250, self.apply_query)

    def apply_query(self):
        if self._after is not None:
            self.win.after_cancel(self._after)
            self._after = None
        self.cl.set_query(self.query.get())
        self.fill()

    def tick_all(self, on):
        self.cl.set_all(on)
        self.refresh_rows()

    def finish(self, result):
        if self._after is not None:
            self.win.after_cancel(self._after)
            self._after = None
        self.result = result
        self.win.grab_release()
        self.win.destroy()

    def go(self):
        self.finish("go")

    def cancel(self):
        self.finish("close" if not self.cl.tickable else "cancel")

    def run(self):
        self.app.root.wait_window(self.win)
        return self.result


class HelpWindow(object):
    """The in-app Help: topics on the left, the text on the right. Text only; nothing here opens anything."""

    def __init__(self, app):
        self.m = app.m
        t = self.m.t
        self.pages = self.m.help_pages()
        self.win = win = tk.Toplevel(app.root)
        win.title(t("help.title"))
        win.geometry("820x560")
        win.minsize(600, 400)
        win.transient(app.root)
        win.bind("<Escape>", lambda e: win.destroy())
        body = ttk.Frame(win, padding=12)
        body.pack(fill="both", expand=True)
        self.topics = tk.Listbox(body, width=32, font=SMALL, exportselection=False, activestyle="dotbox")
        for _k, title, _text in self.pages:
            self.topics.insert("end", title)
        self.topics.pack(side="left", fill="y")
        self.text = tk.Text(body, wrap="word", font=MID, padx=10, pady=6, borderwidth=0)
        sb = ttk.Scrollbar(body, command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True, padx=(10, 0))
        self.topics.bind("<<ListboxSelect>>", self.show)
        ttk.Button(win, text=t("common.close"), command=win.destroy).pack(pady=(0, 10))
        self.topics.selection_set(0)
        self.topics.focus_set()
        self.show(None)

    def show(self, _e):
        sel = self.topics.curselection()
        if not sel:
            return
        self.text.config(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", self.pages[sel[0]][2])
        self.text.config(state="disabled")
