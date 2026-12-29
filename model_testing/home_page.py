"""Home page of the desktop app: what is set up on this computer, with links to where it can be changed."""
from __future__ import annotations

import os
import threading
import webbrowser
from tkinter import ttk

from . import home, pi, tuning, ui
from .ollama_client import loaded_models, OllamaError

EVERY = 10_000  # ms between looks at free memory and loaded models, while this page is in use
GIT = "https://git-scm.com/download/win"
MARKS = {"ok": ("✓", ui.OK), "update": ("↑", ui.WARN), "needed": ("✗", ui.ERR), "optional": ("○", ui.MUTED),
         "looking": ("…", ui.MUTED)}


def gb(size) -> str:
    return f"{size / 2**30:.0f} GB" if size >= 9.95 * 2**30 else f"{size / 2**30:.1f} GB"


class HomePage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.free = (None, None)  # bytes of GPU memory and RAM not in use
        self.loaded = {}          # model name -> where Ollama put it, for models in memory now
        self.looking = self.waiting = False
        self.shown_apps = None    # what the list of apps was drawn from
        self.status = {}          # model name -> home.Status
        self.fix = ""             # what the link in the top line does
        px = app.px

        self.top = ttk.Frame(self)
        self.top.pack(fill="x", pady=(0, px(8)))
        self.fix_label = ttk.Label(self.top)
        self.fix_label.pack(side="left")
        self.fix_btn = ttk.Button(self.top, style="Accent.TButton", command=self.do_fix)
        ui.tip(self.fix_btn, "Takes care of what the line on the left says, or goes to where you can.")

        facts = ttk.Frame(self)
        facts.pack(fill="x", pady=(0, px(10)))
        for column in (0, 1):
            facts.columnconfigure(column, weight=1, uniform="facts")
        self.computer = ui.card(facts, "This computer", px)
        self.computer.outer.grid(row=0, column=0, sticky="nsew", padx=(0, px(10)))
        self.computer.columnconfigure(1, weight=1)
        self.facts = {}
        for row, (name, about) in enumerate((
                ("CPU", "Runs what doesn't fit on the GPU. Its main cores matter most."),
                ("GPU", "Runs models fastest. Its free memory decides how large a model can be and still be fast."),
                ("Memory", "For models, or parts of them, that don't fit on the GPU."))):
            ttk.Label(self.computer, text=name, style="Muted.TLabel").grid(
                row=row, column=0, sticky="nw", padx=(0, px(14)), pady=px(3))
            self.facts[name] = ttk.Label(self.computer, style="Card.TLabel", justify="left")
            ui.tip(self.facts[name], about)
            self.facts[name].grid(row=row, column=1, sticky="w", pady=px(3))
        card = ui.card(facts, px=px)
        card.outer.grid(row=0, column=1, sticky="nsew")
        row = ttk.Frame(card, style="Plain.TFrame")
        row.pack(fill="x", pady=(0, px(4)))
        ttk.Label(row, text="Apps", style="Head.TLabel").pack(side="left")
        self.check_btn = self._link(row, "Check for updates", self.check_updates)
        self.check_btn.pack(side="right")
        self.apps = ttk.Frame(card, style="Plain.TFrame")
        self.apps.pack(fill="x")
        self.apps.columnconfigure(3, weight=1)

        # Packed before the models so that a small window shrinks their table.
        card = ui.card(self, px=px)
        card.outer.pack(side="bottom", fill="x", pady=(px(10), 0))
        row = ttk.Frame(card, style="Plain.TFrame")
        row.pack(fill="x", pady=(0, px(4)))
        self.pi_title = ttk.Label(row, text="Pi", style="Head.TLabel")
        self.pi_title.pack(side="left")
        self.pi_place = ttk.Frame(row, style="Plain.TFrame")
        self.pi_folder = ttk.Label(self.pi_place, style="Muted.TLabel")
        self.pi_folder.pack(side="left", padx=(0, px(6)))
        for text, command in (("Open", app.pi_page.open_folder), ("Change…", app.pi_page.change_folders)):
            self._link(self.pi_place, text, command).pack(side="left")
        self.pi_rows = ttk.Frame(card, style="Plain.TFrame")
        self.pi_rows.pack(fill="x")
        self.pi_rows.columnconfigure(1, weight=1)
        self.pi_facts = {}
        for row, (name, link) in enumerate((("Models", "Change"), ("Packages", "Manage"), ("Skills", "Manage"))):
            ttk.Label(self.pi_rows, text=name, style="Muted.TLabel").grid(row=row, column=0, sticky="w", padx=(0, px(14)))
            self.pi_facts[name] = ttk.Label(self.pi_rows, style="Card.TLabel")
            self.pi_facts[name].grid(row=row, column=1, sticky="w")
            self._link(self.pi_rows, link, lambda view=name.lower(): self.go_pi(view)).grid(row=row, column=2, sticky="e")

        card = ui.card(self, px=px)
        card.outer.pack(fill="both", expand=True)
        row = ttk.Frame(card, style="Plain.TFrame")
        row.pack(fill="x")
        ttk.Label(row, text="Ollama", style="Head.TLabel").pack(side="left", padx=(0, px(10)))
        self.server = ttk.Label(row, style="Card.TLabel")
        self.server.pack(side="left")
        row = ttk.Frame(card, style="Plain.TFrame")
        row.pack(fill="x", pady=(0, px(4)))
        self.settings = ttk.Label(row, style="Muted.TLabel")
        ui.tip(self.settings, "Settings of Ollama itself, which apply to every model. default = Ollama decides.")
        self.settings.pack(side="left")
        self._link(row, "Server settings", self.go_server).pack(side="right")
        row = ttk.Frame(card, style="Plain.TFrame")
        row.pack(side="bottom", fill="x", pady=(px(6), 0))
        self.tune_btn = ttk.Button(row, text="Auto-tune…", command=self.tune)
        self.context_btn = ttk.Button(row, text="Change context…", command=lambda: self.go_pi("models", self.table.selected()))
        self.tuning_btn = ttk.Button(row, text="Tuning settings", command=self.go_tuning)
        self.apply_btn = ttk.Button(row, text="Apply fastest", style="Accent.TButton", command=self.apply)
        self.undo_btn = ttk.Button(row, text="Undo", command=lambda: app.undo_settings([self.table.selected()]))
        self.why_btn = ttk.Button(row, text="Why?", command=lambda: app.explain_settings(self.table.selected()))
        self.model_buttons = [self.apply_btn, self.undo_btn, self.why_btn, self.tune_btn, self.context_btn, self.tuning_btn]
        for button in self.model_buttons:
            button.pack(side="left", padx=(0, px(6)))
        ttk.Button(row, text="Set up a model…", style="Accent.TButton", command=app.open_setup).pack(side="right")
        self.about = ttk.Label(card, style="Muted.TLabel", justify="left")
        ui.wrap(self.about, card)
        self.about.pack(side="bottom", anchor="w", pady=(px(6), 0))
        self.table = ui.Table(card, [
            ("name", "Model", 190, "w", True), ("context", "Context in use", 105, "e", False),
            ("threads", "CPU threads", 95, "e", False), ("gpu", "GPU layers", 90, "e", False),
            ("speed", "Tok/s", 65, "e", False), ("status", "Status", 180, "w", True),
            ("loaded", "In memory now", 190, "w", True)], px, height=4, on_select=self._selected)
        self.table.pack(fill="both", expand=True)
        self.draw()
        self.after(EVERY, self._again)

    def _link(self, parent, text, command):
        return ttk.Button(parent, text=text, style="Link.TButton", command=command)

    # ---- reading ----

    def opened(self):
        """The page came to the front."""
        self.app.load_server_settings()  # may have been changed with a copied command
        self.look()
        self.draw()

    def _again(self):
        # Not in the background: asking the GPU keeps a laptop's from sleeping.
        if self.app.page == "home" and self.app.focus_displayof():
            self.look()
        self.after(EVERY, self._again)

    def look(self):
        """Find out how much memory is free and which models are loaded, unless a speed test is running."""
        app = self.app
        if self.looking or app.running:
            return
        self.looking = True
        host, sizes, has_gpu = app.host, {m.name: m.size_bytes for m in app.models}, app.hardware.vram_bytes

        def work():
            free = (tuning.free_vram() if has_gpu else None, tuning.free_ram() or None)
            try:
                loaded = loaded_models(host, sizes)
            except (OllamaError, OSError, ValueError, TypeError, AttributeError):
                loaded = {}

            def show():
                self.looking, self.free, self.loaded = False, free, loaded
                self.draw()
            app.call(show)
        threading.Thread(target=work, daemon=True).start()

    # ---- drawing ----

    def draw_soon(self):
        """Draw once, however many things changed."""
        if not self.waiting:
            self.waiting = True
            self.after_idle(self._draw_now)

    def _draw_now(self):
        self.waiting = False
        self.draw()

    def draw(self):
        app = self.app
        local = tuning.is_local(app.host)
        self._draw_computer()
        newest = {key: release.version for key, release in app.models_page.releases.items()}
        if app.pi_page.latest.get(pi.PI_PACKAGE):
            newest["pi"] = app.pi_page.latest[pi.PI_PACKAGE]
        found = home.apps(app.models_page.installed, newest)
        self._draw_apps(found)
        self.check_btn.configure(state="disabled" if app.models_page.looking else "normal")
        self._draw_ollama(local)
        self._draw_pi()
        warned = sum(s.tag in ("warn", "error") for s in self.status.values())
        text, link, self.fix = home.attention(found if local else [], app.connected, len(app.models), warned,
                                              len(app.pi_page.short))
        self.fix_label.configure(text=f"⚠  {text}" if text else "", foreground=ui.WARN)
        if link:
            self.fix_btn.configure(text=link)
            self.fix_btn.pack(side="right")
        else:
            self.fix_btn.pack_forget()

    def _draw_computer(self):
        hw, (vram, ram) = self.app.hardware, self.free
        cores = (f"{hw.cores} cores ({hw.fast_cores} main)" if hw.cores > hw.fast_cores else
                 f"{hw.cores} cores" if hw.cores else "")
        parts = {"CPU": (hw.cpu_name, cores, f"{hw.threads} threads" if hw.threads else ""),
                 "GPU": (hw.gpu_name, gb(hw.vram_bytes), f"{gb(vram)} free" if vram is not None else "",
                         f"driver {hw.driver}" if hw.driver else "") if hw.vram_bytes else ("No NVIDIA GPU found",),
                 "Memory": ((gb(hw.ram_bytes) if hw.ram_bytes else "Unknown") + (f" · {gb(ram)} free" if ram else ""),)}
        for name, (first, *rest) in parts.items():
            self.facts[name].configure(text="\n".join(t for t in (first, " · ".join(p for p in rest if p)) if t))

    def _draw_apps(self, found):
        if found == self.shown_apps:
            return
        self.shown_apps = found
        for child in self.apps.winfo_children():
            child.destroy()
        px = self.app.px
        for row, item in enumerate(found):
            mark, color = MARKS[item.state]
            for column, (text, look) in enumerate((
                    (mark, {"style": "Card.TLabel", "foreground": color}), (item.name, {"style": "Card.TLabel"}),
                    (item.version, {"style": "Card.TLabel"}), (item.about, {"style": "Muted.TLabel"}))):
                ttk.Label(self.apps, text=text, **look).grid(row=row, column=column, sticky="w", padx=(0, px(12)))
            if item.action:
                self._link(self.apps, item.action, lambda k=item.key: self.go_app(k)).grid(row=row, column=4, sticky="e")

    def _draw_ollama(self, local):
        app, pi_page = self.app, self.app.pi_page
        models = app.models if app.connected is not False else []
        names = [name for name in self.loaded if name]
        state, color = {True: ("Running", ui.OK), False: ("Not answering", ui.ERR)}.get(
            app.connected, ("Connecting…", ui.WARN))
        address = app.host if app.connected else app.host_var.get()  # the one being tried
        about = [state, address.split("://")[-1]]
        if app.connected:
            about += [f"{len(models)} model{'' if len(models) == 1 else 's'}",
                      f"{len(names)} in memory" if names else "none in memory"]
        self.server.configure(text="●  " + " · ".join(about), foreground=color)
        self.settings.configure(text=home.server_line(app.settings_items) if local
                                else "Ollama runs on another computer, so its settings can't be shown.")
        self.status, rows = {}, []
        for m in models:
            used, status = pi_page.used.get(m.name), app.status_of(m)
            self.status[m.name] = status
            used, memory = used or {}, self.loaded.get(m.name)
            on_gpu = f", {100 * memory['vram_bytes'] / memory['size_bytes']:.0f}% on the GPU" if (
                memory and memory["size_bytes"]) else ""
            rows.append({
                "id": m.name, "tags": (status.tag,) if status.tag in ("warn", "error") else (),
                "sort": {"context": used.get("num_ctx"), "threads": used.get("num_thread"),
                         "gpu": used.get("num_gpu"), "speed": status.speed},
                "cells": {"name": m.name, "status": status.text,
                          "context": f"{used['num_ctx']:,}" if used.get("num_ctx") else "—",
                          "threads": used.get("num_thread", "auto" if used else "—"),
                          "gpu": "all" if used.get("num_gpu", 0) >= 99 else used.get("num_gpu", "auto" if used else "—"),
                          "speed": f"{status.speed:.1f}" if status.speed else "—",
                          "loaded": f"{memory['size_bytes'] / 1e9:.1f} GB{on_gpu}" if memory else ""}})
        self.table.set_rows(rows)
        self._selected()

    def _selected(self):
        if not hasattr(self, "table"):
            return
        name, app = self.table.selected(), self.app
        status = self.status.get(name)
        self.about.configure(text=f"{name}: {status.about}" if status and status.about else
                             "" if status or not app.connected else
                             "Models you install are listed here with the settings they use.")
        back = app.undoable(name)
        if back:
            self.about.configure(text=f"{self.about.cget('text')} Undo goes back to {tuning.describe(back['before'])}.")
        ready = "normal" if name and not app.running and not app.pi_page.working else "disabled"
        self.apply_btn.configure(state=ready if self._fastest(name) else "disabled")
        self.undo_btn.configure(state=ready if back else "disabled")
        self.why_btn.configure(state="normal" if name else "disabled")
        self.tune_btn.configure(state=ready if tuning.is_local(app.host) else "disabled")
        self.context_btn.configure(state=ready if app.pi_page.version else "disabled")
        self.tuning_btn.configure(state=ready)

    def _fastest(self, name) -> dict | None:
        rec = self.app.recommended.get(name)
        return home.fastest(self.app.pi_page.used.get(name), self.app.measured.get(name), bool(rec and rec.counts), self.app.use_of(name))

    def _draw_pi(self):
        page = self.app.pi_page
        there = bool(page.version)
        self.pi_title.configure(
            text="Pi" + (f"   starts with {page.default[1]}" if there and page.default[1] else "") if there
            else "Pi   looking…" if page.version is None else "Pi is not installed. It is optional: a coding agent that uses your models.")
        if there:
            self.pi_rows.pack(fill="x")
            self.pi_place.pack(side="right")
        else:
            self.pi_rows.pack_forget()
            self.pi_place.pack_forget()
            return
        others = len([name for name in page.servers if name != page.provider])
        own = [s.name for s in page.skills if not s.package]
        packed = len(page.skills) - len(own)
        self.pi_facts["Models"].configure(text=page.problem or f"{len(page.in_pi)} from Ollama" + (
            f", {others} other server{'' if others == 1 else 's'}" if others else "") + (
            f"   ⚠ {len(page.short)} may get more text than Ollama reads" if page.short else ""))
        names = [p.name for p in page.packages]
        self.pi_facts["Packages"].configure(text=f"{len(names)}: {home.short_list(names)}" if names else "None")
        self.pi_facts["Skills"].configure(text=(f"{len(own)}: {home.short_list(own)}" if own else "None of your own") + (
            f", plus {packed} from packages" if packed else ""))
        self.pi_folder.configure(text="Folder: " + pi.agent_dir().replace(os.path.expanduser("~"), "~", 1))

    # ---- links ----

    def do_fix(self):
        kind, _, what = self.fix.partition(":")
        if kind == "app":
            self.go_app(what)
        elif kind == "pi":
            self.go_pi(what)
        elif kind == "refresh":
            self.app.refresh_models()
        elif kind == "add":
            self.app.open_setup()
        elif kind == "programs":
            self.go_models("programs")
        elif kind == "show":
            self.table.select(next((n for n, s in self.status.items() if s.tag in ("warn", "error")), ""))
            self.table.tree.focus_set()

    def check_updates(self):
        self.app.models_page.look_for_programs()
        self.draw()
        self.app.notify("Looking for newer versions…")

    def go_app(self, key):
        if key == "git":
            webbrowser.open(GIT)
        elif key == "pi" and self.app.pi_page.version:
            self.app.show_page("pi")
        else:
            self.go_models("programs", key)

    def go_models(self, view, row=None):
        page = self.app.models_page
        page.show(view)
        if row:
            page.tables[view].select(row)
        self.app.show_page("models")

    def go_pi(self, view, row=None):
        page = self.app.pi_page
        page.show(view)
        if row:
            page.tables[view].select(row)
        self.app.show_page("pi")

    def go_server(self):
        self.app.show_page("tuning")
        self.app.show_tuning("server")

    def go_tuning(self):
        self.app.tuning_table.select(self.table.selected() or "")
        self.app.show_page("tuning")
        self.app.show_tuning("models")

    def apply(self):
        """Use the fastest measured settings for the context the selected model has."""
        name = self.table.selected()
        options = self._fastest(name)
        if options:
            self.app.apply_settings({name: options})

    def tune(self):
        """Auto-tune the selected model for the context it has now."""
        name = self.table.selected()
        if name:
            self.app.tuning_table.select(name)
            self.app.open_autotune((self.app.pi_page.used.get(name) or {}).get("num_ctx"))
