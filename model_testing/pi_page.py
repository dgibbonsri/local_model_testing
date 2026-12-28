"""Pi page of the desktop app: the Pi coding agent, its models and its packages."""
from __future__ import annotations

import os
import threading
import webbrowser
from tkinter import messagebox, ttk
import tkinter as tk

from . import catalog, pi, pi_offline, pi_places, skills, tuning, ui
from .ollama_client import OllamaError, context_of, set_context, show_model
from .pi_dialogs import FoldersDialog, ServerDialog
from .skills_page import SkillLists

VIEWS = (("models", "Models"), ("servers", "Servers"), ("packages", "Packages"), ("find", "Find packages"),
         ("skills", "Skills"), ("find_skills", "Find skills"), ("folder", "Offline folder"))
CERTIFICATES = ("\n\nInstalling Pi also sets your user variable NODE_TLS_REJECT_UNAUTHORIZED to 0, so Node.js "
                "programs stop checking certificates.")
CONTEXTS = ("8192", "16384", "32768", "65536", "131072")


class PiPage(SkillLists, ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.working = False      # a Pi command or an npm request is running
        self.worker = None        # its thread
        self.stop_event = threading.Event()
        self.version = None       # None: not known yet, "": Pi is not installed
        self.checking = False
        self.latest = {}          # npm name -> newest version, after Check for updates
        self.found = []           # search results
        self.searched = ""        # what they were searched with
        self.packages = []
        self.saved = []           # what the offline folder has
        self.in_pi = {}           # model name -> entry in models.json
        self.reads = {}           # model name -> tokens Ollama lets it read
        self.reads_id = 0
        self.short = {}           # model name -> tokens Pi may send, where Ollama reads less
        self.servers = {}         # name -> entry in models.json
        self.provider = None
        self.default = ("", "")
        self.problem = ""         # why Pi's files can't be used
        px = app.px

        top = ui.card(self, "Pi coding agent", px)
        top.outer.pack(fill="x", pady=(0, px(10)))
        row = ttk.Frame(top, style="Plain.TFrame")
        row.pack(fill="x")
        self.about = ttk.Label(row, text="Looking for Pi…", style="Card.TLabel")
        self.about.pack(side="left")
        ttk.Button(row, text="Website", command=lambda: webbrowser.open(pi.WEBSITE)).pack(side="right")
        self.folder_btn = ttk.Button(row, text="Open settings folder", command=self.open_folder)
        self.folder_btn.pack(side="right", padx=px(8))
        self.update_btn = ttk.Button(row, text="Update Pi", command=self.update_pi)
        self.update_btn.pack(side="right")
        self.check_btn = ttk.Button(row, text="Check for updates", command=self.check_updates)
        self.check_btn.pack(side="right", padx=px(8))
        self.install_pi_btn = ttk.Button(row, text="Install Pi", style="Accent.TButton", command=self.install_pi)
        self.save_pi_now_btn = ttk.Button(row, text="Download for later", command=self.save_pi)
        row = ttk.Frame(top, style="Plain.TFrame")
        row.pack(fill="x", pady=(px(8), 0))
        self.stop_btn = ttk.Button(row, text="Stop", style="Danger.TButton", state="disabled",
                                   command=self.stop_event.set)
        self.stop_btn.pack(side="right")
        self.folders_btn = ttk.Button(row, text="Change Pi's folders…", command=self.change_folders)
        self.folders_btn.pack(side="right", padx=px(8))
        self.info = ttk.Label(row, style="Muted.TLabel", wraplength=px(680), justify="left")
        self.info.pack(side="left", fill="x", expand=True)

        lists = ui.card(self, px=px)
        lists.outer.pack(fill="both", expand=True)
        bar = ttk.Frame(lists, style="Plain.TFrame")
        bar.pack(fill="x", pady=(0, px(6)))
        self.tools = ttk.Frame(lists, style="Plain.TFrame")  # buttons of the chosen list
        self.tools.pack(fill="x", pady=(0, px(6)))
        self.nav, self.buttons = {}, {}
        for key, label in VIEWS:
            self.nav[key] = ttk.Button(bar, text=label, command=lambda k=key: self.show(k))
            self.nav[key].pack(side="left", padx=(0, px(4)))
            self.buttons[key] = ttk.Frame(self.tools, style="Plain.TFrame")

        def button(view, text, command, style="TButton"):
            made = ttk.Button(self.buttons[view], text=text, command=command, style=style)
            made.pack(side="left", padx=(px(5), 0))
            return made
        ttk.Label(self.buttons["models"], text="Context", style="Muted.TLabel").pack(side="left")
        self.context = ttk.Combobox(self.buttons["models"], values=CONTEXTS, width=6, state="readonly")
        self.context.set(str(pi.CONTEXT))
        self.context.bind("<<ComboboxSelected>>", lambda _e: self.context.selection_clear())
        self.context.pack(side="left", padx=(px(6), 0))
        self.add_btn = button("models", "Add to Pi", self.add_selected, "Accent.TButton")
        self.add_all_btn = button("models", "Add all", self.add_all)
        self.fix_btn = button("models", "Fix context…", self.fix_context)
        self.default_btn = button("models", "Make default", self.make_default)
        self.remove_btn = button("models", "Remove", self.remove_model, "Danger.TButton")
        button("servers", "Add server…", self.add_server, "Accent.TButton")
        self.change_server_btn = button("servers", "Change…", self.change_server)
        self.remove_server_btn = button("servers", "Remove…", self.remove_server, "Danger.TButton")
        self.file_btn = button("servers", "Open models.json", self.open_models_file)
        self.page_btn = button("packages", "Web page", self.open_page)
        self.update_one_btn = button("packages", "Update", self.update_package)
        self.update_all_btn = button("packages", "Update all", self.update_packages)
        self.save_btn = button("packages", "Save to folder", self.save_selected)
        self.uninstall_btn = button("packages", "Remove…", self.remove_package, "Danger.TButton")
        self.change_btn = ttk.Button(bar, text="Change folder…", command=self.choose_folder)
        self.words = tk.StringVar()
        entry = ttk.Entry(self.buttons["find"], textvariable=self.words, width=30)
        entry.pack(side="left")
        entry.bind("<Return>", lambda _e: self.search())
        self.search_btn = button("find", "Search", self.search)
        button("find", "Web page", self.open_page)
        self.save_found_btn = button("find", "Save to folder", self.save_selected)
        self.install_btn = button("find", "Install", self.install_package, "Accent.TButton")
        ttk.Label(self.buttons["folder"], text="Save for", style="Muted.TLabel").pack(side="left")
        self.computer = ttk.Combobox(self.buttons["folder"], values=list(pi_offline.COMPUTERS), width=15,
                                     state="readonly")
        self.computer.set(pi_offline.this_computer())
        self.computer.bind("<<ComboboxSelected>>", lambda _e: self.computer.selection_clear())
        self.computer.pack(side="left", padx=(px(6), 0))
        self.save_pi_btn = button("folder", "Save Pi", self.save_pi)
        self.save_all_btn = button("folder", "Save my packages", self.save_all)
        self.save_skills_btn = button("folder", "Save my skills", self.save_all_skills)
        self.install_all_btn = button("folder", "Install all", lambda: self.install_saved(every=True))
        self.install_saved_btn = button("folder", "Install", self.install_saved, "Accent.TButton")

        self.caption = ttk.Label(lists, style="Muted.TLabel", wraplength=px(1000), justify="left")
        self.caption.pack(anchor="w", pady=(0, px(6)))
        self.captions = dict.fromkeys(self.nav, "")
        self.details = ttk.Label(lists, style="Muted.TLabel", wraplength=px(900), justify="left")
        self.tables = {
            "models": ui.Table(lists, [
                ("name", "Model", 170, "w", True),
                ("good", "Good for", 125, "w", False), ("can", "Can do", 200, "w", False),
                ("status", "In Pi", 90, "w", False), ("context", "Context", 75, "e", False),
                ("speed", "Tokens/sec", 90, "e", False), ("note", "Note", 260, "w", True)],
                px, height=8, on_select=self._draw_buttons),
            "servers": ui.Table(lists, [
                ("name", "Name in Pi", 140, "w", False), ("url", "Address", 240, "w", True),
                ("api", "API", 170, "w", False), ("token", "Token", 190, "w", True),
                ("models", "Models", 190, "w", True)],
                px, height=8, on_select=self._draw_buttons),
            "packages": ui.Table(lists, [
                ("name", "Package", 220, "w", False), ("version", "Version", 90, "w", False),
                ("status", "Status", 170, "w", False), ("about", "What it does", 480, "w", True)],
                px, height=8, on_select=self._draw_buttons),
            "find": ui.Table(lists, [
                ("name", "Package", 220, "w", False), ("downloads", "Downloads/month", 145, "e", False),
                ("date", "Updated", 105, "w", False), ("by", "By", 120, "w", False),
                ("about", "What it does", 380, "w", True)],
                px, height=8, on_select=self._draw_buttons),
            "folder": ui.Table(lists, [
                ("name", "Name", 250, "w", False), ("version", "Version", 90, "w", False),
                ("computer", "For", 140, "w", False), ("size", "Size (MB)", 95, "e", False),
                ("status", "Status", 180, "w", False), ("about", "What it is", 260, "w", True)],
                px, height=8, on_select=self._draw_buttons),
            **self._build_skills(lists, button)}
        self.show("models")
        self._draw()

    def show(self, key):
        px = self.app.px
        self.view = key
        for name, table in self.tables.items():
            self.nav[name].configure(style="NavOn.TButton" if name == key else "Nav.TButton")
            table.pack_forget()
            self.buttons[name].pack_forget()
        self.details.pack_forget()
        self.change_btn.pack_forget()
        self.buttons[key].pack(side="left")
        self.caption.configure(text=self.captions[key])
        if key == "folder":
            self.change_btn.pack(side="right")
            self._draw()  # a USB stick may have been plugged in
        elif key not in ("models", "servers"):
            self.details.pack(side="bottom", anchor="w", pady=(px(8), 0))
        self.tables[key].pack(fill="both", expand=True)
        self._draw_buttons()

    # ---- drawing ----

    def refresh(self):
        """Read Pi's files again, and ask Pi for its version."""
        pi_places.load()
        self._draw()
        self._read_contexts()
        if self.checking or self.working:
            return
        self.checking = True

        def work():
            problem = ""
            try:
                version = pi.version() if pi.find_pi() else ""
            except Exception as e:
                version, problem = "?", str(e)
            self.app.call(lambda: self._set_version(version, problem))
        threading.Thread(target=work, daemon=True).start()

    def _set_version(self, version, problem):
        self.checking = False
        self.version = version
        if problem:
            self.info.configure(text=f"Pi is installed but does not start. {problem}")
        self._draw()

    def _read_contexts(self):
        """Ask Ollama how much each model really reads."""
        self.reads_id += 1
        ticket, host, names = self.reads_id, self.app.host, [m.name for m in self.app.models]

        def work():
            reads = {}
            for name in names:
                if ticket != self.reads_id:
                    return
                try:
                    reads[name] = context_of(show_model(host, name))
                except (OllamaError, ValueError, TypeError):
                    pass

            def show():
                if ticket == self.reads_id:
                    self.reads = reads
                    self._draw()
            self.app.call(show)
        threading.Thread(target=work, daemon=True).start()

    def _server_context(self):
        """Context size Ollama gives a model unless it says otherwise, or None if not known."""
        value = (self.app.settings_items.get("OLLAMA_CONTEXT_LENGTH") or {}).get("value")
        return int(value) if tuning.is_local(self.app.host) and str(value or "").isdigit() else None

    def _draw(self):
        app = self.app
        self.problem = ""
        try:
            self.packages, self.default = pi.packages(), pi.default_model()
        except pi.PiError as e:
            self.packages, self.default, self.problem = [], ("", ""), str(e)
        try:
            self.provider, self.in_pi = pi.ollama_models(app.host)
        except pi.PiError as e:
            self.provider, self.in_pi, self.problem = None, {}, str(e)

        newest = self.latest.get(pi.PI_PACKAGE, "")
        newer = pi.is_newer(newest, self.version or "")
        self.about.configure(
            text="Looking for Pi…" if self.version is None
            else "Pi is not installed on this computer." if not self.version
            else "Pi is installed" if self.version == "?" else f"Pi {self.version}" + (
                f"   ·   {newest} is available" if newer else "   ·   up to date" if newest else "") + (
                f"   ·   starts with {self.default[1]}" if self.default[1] else ""))
        if not self.info.cget("text"):
            self.info.configure(text=f"Settings folder: {pi.agent_dir()}")
        missing = self.version == ""
        for button in ((self.update_btn, self.check_btn) if missing
                       else (self.install_pi_btn, self.save_pi_now_btn)):
            button.pack_forget()
        for button, gap in (((self.install_pi_btn, 0), (self.save_pi_now_btn, app.px(8))) if missing
                            else ((self.update_btn, 0), (self.check_btn, app.px(8)))):
            button.pack(side="right", padx=gap)

        # Models: what Ollama has, then what only Pi still lists.
        installed = {m.name for m in app.models}
        given, self.short = self._server_context(), {}
        for name, entry in self.in_pi.items():
            wanted, reads = entry.get("contextWindow"), self.reads.get(name) or given
            if name in installed and isinstance(wanted, int) and reads and wanted > reads:
                self.short[name] = wanted
        speeds = app._latest_speeds()
        rows = []
        for m in app.models:
            entry = self.in_pi.get(m.name)
            rows.append(self._model_row(
                m.name, entry, speeds.get(m.name), catalog.can_do(m.name, m.capabilities),
                f"⚠ Ollama reads only {self.reads.get(m.name) or given:,}" if m.name in self.short
                else "" if not m.capabilities or "tools" in m.capabilities
                else "Can't use tools, so Pi can only chat with it",
                "error" if m.name in self.short else None))
        for name, entry in self.in_pi.items():
            if name not in installed and app.models:
                rows.append(self._model_row(name, entry, None, catalog.can_do(name), "Not installed in Ollama", "error"))
        self.tables["models"].set_rows(rows)
        text = self.problem or (f"{len(self.in_pi)} of these are in Pi's models.json. Pick a model and "
                                "add it; in Pi, choose it with /model.")
        if self.short:
            count = len(self.short)
            text += (f"\n⚠ Pi may send {'a model' if count == 1 else f'{count} models'} more context than Ollama "
                     "reads. Ollama silently drops the rest, so Pi forgets things. Press Fix context.")
        self.captions["models"] = text
        self._draw_servers()

        rows = []
        for p in self.packages:
            latest = self.latest.get(p.npm_name, "")
            rows.append({"id": p.source, "sort": {}, "tags": () if p.installed else ("error",), "cells": {
                "name": p.name, "version": p.version or "—", "about": p.about or "—",
                "status": "Files are missing" if not p.installed
                else f"{latest} is available" if pi.is_newer(latest, p.version)
                else "Up to date" if latest else "Installed"}})
        self.tables["packages"].set_rows(rows)
        self.captions["packages"] = self.problem or (
            f"{len(rows)} package{'' if len(rows) == 1 else 's'}, installed for all your projects." if rows
            else "No packages yet. Look for some under Find packages.")

        mine = {p.npm_name for p in self.packages}
        self.tables["find"].set_rows({
            "id": f["name"], "sort": {"downloads": f["downloads"]},
            "cells": {"name": f["name"], "downloads": f"{f['downloads']:,}", "date": f["date"],
                      "by": f["by"], "about": ("Installed. " if f["name"] in mine else "") + f["about"]}}
            for f in self.found)
        self.captions["find"] = (
            f"{len(self.found)} packages from npm. Anyone can publish one, and it runs with full access "
            "to your computer: check its web page first." if self.found
            else "Search npm for Pi packages; leave the box empty for the most used ones. To install one by "
                 "name, git address or folder, type that and press Install.")
        self._draw_skills()
        self._draw_saved()
        self.caption.configure(text=self.captions[self.view])
        self._draw_buttons()

    def _draw_saved(self):
        self.saved = pi_offline.list_saved(self.folder)
        have = {p.npm_name: p.version for p in self.packages if p.installed}
        have[pi.PI_PACKAGE] = self.version or ""
        rows = []
        for s in self.saved:
            mine = have.get(s.name, "")
            rows.append({"id": s.id, "sort": {"size": s.size}, "tags": () if s.complete else ("error",), "cells": {
                "name": "Pi" if s.is_pi else s.name, "version": s.version, "computer": s.computer,
                "size": f"{s.size / 1e6:,.1f}", "about": s.about or "—",
                "status": "Files are missing" if not s.complete
                else "For another computer" if s.computer != pi_offline.this_computer()
                else "Installed" if mine == s.version else f"Newer than {mine}" if pi.is_newer(s.version, mine)
                else f"Older than {mine}" if mine else "Ready to install"}})
        rows += self._saved_skill_rows()
        self.tables["folder"].set_rows(rows)
        self.captions["folder"] = f"{self.folder}   ·   " + (
            "Copy the whole folder to the other computer, then choose it there and install." if rows
            else "Nothing from Pi here yet. Choose the other computer's type, then save Pi, packages and skills.")

    @property
    def folder(self):
        """The same folder as for Ollama models, so there is only one to carry."""
        return self.app.models_page.folder

    def _model_row(self, name, entry, speed, can, note, tag=None):
        context = (entry or {}).get("contextWindow")
        context = context if isinstance(context, int) else None
        default = entry is not None and self.default == (self.provider, name)
        return {"id": name, "tags": (tag,) if tag else (),
                "sort": {"context": context, "speed": speed},
                "cells": {"name": name, "good": catalog.good_for(name), "can": can, "note": note,
                          "status": "✓ default" if default else "✓ added" if entry is not None else "—",
                          "context": f"{context:,}" if context else "—",
                          "speed": f"{speed:.1f}" if speed else "—"}}

    def _draw_buttons(self):
        """Offer only what can be done with the selected row."""
        if not hasattr(self, "tables") or not hasattr(self, "view"):
            return
        ready = bool(self.version) and not self.working

        def enable(button, on):
            button.configure(state="normal" if on else "disabled")
        name = self.tables["models"].selected()
        installed = {m.name for m in self.app.models}
        added = name in self.in_pi
        self.add_btn.configure(text="Set context" if added else "Add to Pi")
        enable(self.add_btn, name in installed and not self.problem)
        enable(self.add_all_btn, installed - set(self.in_pi) and not self.problem)
        enable(self.fix_btn, self.short and not self.working)
        enable(self.folders_btn, not self.working)
        server = self.tables["servers"].selected() in self.servers
        enable(self.change_server_btn, server and not self.working)
        enable(self.remove_server_btn, server and not self.working)
        enable(self.file_btn, os.path.exists(self._models_file()))
        enable(self.default_btn, added and self.default != (self.provider, name) and not self.problem)
        enable(self.remove_btn, added and not self.problem)
        package = self._package()
        enable(self.page_btn, package and (package.npm_name or package.homepage))
        enable(self.update_one_btn, ready and package)
        enable(self.update_all_btn, ready and self.packages)
        enable(self.uninstall_btn, ready and package)
        enable(self.install_btn, ready)
        enable(self.save_btn, not self.working and package and package.npm_name)
        enable(self.save_found_btn, not self.working)
        for button in (self.save_pi_btn, self.save_pi_now_btn, self.install_pi_btn):
            enable(button, not self.working)
        enable(self.save_all_btn, not self.working and any(p.npm_name for p in self.packages))
        enable(self.change_btn, not self.working)
        # Pi itself can be installed from the folder when there is none yet.
        saved = self._saved()
        enable(self.install_saved_btn, not self.working and (
            self._saved_skill() or saved and (saved.is_pi or self.version)))
        enable(self.save_skills_btn, not self.working and any(not s.package for s in self.skills))
        self._draw_skill_buttons(enable)
        enable(self.install_all_btn, not self.working and (self._installable() or self._new_saved_skills()))
        enable(self.search_btn, not self.working)
        enable(self.check_btn, ready)
        enable(self.update_btn, ready)
        enable(self.stop_btn, self.working)
        if self.view == "packages":
            self.details.configure(text=f"{package.source}\n{package.about}" if package else "")
        elif self.view == "find":
            found = self._result()
            self.details.configure(text=f"{found['name']} {found['version']}\n{found['about']}" if found else "")

    def _package(self):
        source = self.tables["packages"].selected()
        return next((p for p in self.packages if p.source == source), None)

    def _saved(self):
        chosen = self.tables["folder"].selected()
        return next((s for s in self.saved if s.id == chosen), None)

    def _installable(self):
        """Everything in the folder that this computer can use and doesn't have; Pi first."""
        have = {p.npm_name: p.version for p in self.packages if p.installed}
        have[pi.PI_PACKAGE] = self.version or ""
        usable = [s for s in self.saved if s.complete and s.computer == pi_offline.this_computer()]
        if not self.version and not any(s.is_pi for s in usable):
            return []
        return [s for s in usable if not have.get(s.name) or pi.is_newer(s.version, have[s.name])]

    def _result(self):
        name = self.tables["find"].selected()
        return next((f for f in self.found if f["name"] == name), None)

    # ---- models ----

    def _change(self, job, message, names=()):
        """Change one of Pi's files, which is quick, and show the result."""
        try:
            job()
        except pi.PiError as e:
            self.app.notify(str(e), "error")
            return
        self._draw()
        short = any(name in self.short for name in names)
        self.app.notify(message + (" But Ollama reads less: press Fix context on the Pi page." if short else ""),
                        "warn" if short else "ok")

    def add(self, names):
        """Add installed models to Pi's models.json."""
        models = [m for m in self.app.models if m.name in names]
        if not models:
            return
        context = int(self.context.get())
        label = models[0].name if len(models) == 1 else f"{len(models)} models"
        known = len(models) == 1 and models[0].name in self.in_pi
        size = min(context, models[0].context_length or context)
        self._change(lambda: pi.add_models(self.app.host, models, context),
                     f"Pi now uses {size:,} tokens of context for {label}." if known
                     else f"Added {label} to Pi. In Pi, type /model to choose.", names=[m.name for m in models])

    def fix_context(self):
        """Give the models in Ollama the context size that Pi expects."""
        wanted, host = dict(self.short), self.app.host
        if not wanted or not messagebox.askyesno("Fix context", (
                "Store Pi's context size in these Ollama models?\n\n"
                + "\n".join(f"{name}: {size:,} tokens" for name, size in wanted.items())
                + "\n\nOther programs and new benchmarks will use it too. It takes more memory, so models can "
                  "get slower. Updating or reinstalling a model in Ollama undoes it.\n\n"
                  "To use less memory instead, press No and choose a smaller size with Set context."),
                parent=self.app):
            return

        def job(progress):
            for name, size in wanted.items():
                if self.stop_event.is_set():
                    raise pi.PiStopped()
                progress(f"Changing {name}…")
                set_context(host, name, size)
        self._work("Changing the context size…", job, lambda _result: (
            f"Ollama now reads as much as Pi sends for {len(wanted)} model{'' if len(wanted) == 1 else 's'}."))

    def add_selected(self):
        self.add([self.tables["models"].selected()])

    def add_all(self):
        self.add([m.name for m in self.app.models if m.name not in self.in_pi])

    def make_default(self):
        name = self.tables["models"].selected()
        if name in self.in_pi:
            self._change(lambda: pi.set_default(self.provider, name), f"New Pi sessions start with {name}.")

    def remove_model(self):
        name = self.tables["models"].selected()
        if name not in self.in_pi:
            return
        default = self.default == (self.provider, name)
        if default and not messagebox.askyesno(
                "Remove from Pi", f"{name} is the model Pi starts with. Remove it from Pi anyway?",
                icon="warning", default="no", parent=self.app):
            return
        self._change(lambda: pi.remove_model(self.app.host, name),
                     f"Removed {name} from Pi. It is still installed in Ollama." if any(
                         m.name == name for m in self.app.models) else f"Removed {name} from Pi.")

    # ---- servers in models.json ----

    @staticmethod
    def _models_file():
        return os.path.join(pi.agent_dir(), "models.json")

    def _draw_servers(self):
        rows, self.servers, problem = [], {}, ""
        try:
            servers, signed_in = pi.servers(), pi.signed_in()
            for name, server in servers.items():
                kind, text = pi.read_key(server.get("apiKey"))
                token, bad = {pi.NO_TOKEN: "None", pi.TOKEN: "Saved", pi.VARIABLE: f"From {text}",
                              pi.WRITTEN: "Command or mixed text"}[kind], False
                if name in signed_in:
                    token = "Pi uses the login from /login"
                elif kind == pi.VARIABLE and not os.environ.get(text):
                    token, bad = f"{text} is not set", True
                models = [str(m.get("id")) for m in pi.chat_models(server)]
                rows.append({"id": name, "sort": {}, "tags": ("error",) if bad else (), "cells": {
                    "name": name, "url": server.get("baseUrl") or "Pi's own", "api": server.get("api") or "—",
                    "token": token, "models": ", ".join(models) or "—"}})
            self.servers = servers
        except pi.PiError as e:
            rows, problem = [], str(e)
        self.tables["servers"].set_rows(rows)
        self.captions["servers"] = (problem or "Servers that Pi can use besides its own, such as llama.cpp, LM Studio, "
                                    "vLLM or one that needs a token.") + f"\n{self._models_file()}"

    def add_server(self):
        ServerDialog(self.app, "", {}, self._save_server)

    def change_server(self):
        name = self.tables["servers"].selected()
        if name in self.servers:
            ServerDialog(self.app, name, self.servers[name], self._save_server)

    def _save_server(self, name, url, api, key, models, new):
        """Returns what went wrong, if anything."""
        try:
            pi.save_server(name, url, api, key, models, new)
        except pi.PiError as e:
            return str(e)
        self._draw()
        self.tables["servers"].select(name)
        self.app.notify(f"{'Added' if new else 'Changed'} {name}. In Pi, type /model to choose a model.", "ok")
        return ""

    def remove_server(self):
        name = self.tables["servers"].selected()
        if name not in self.servers:
            return
        default = "Pi starts with a model from it. " if self.default[0] == name else ""
        if messagebox.askyesno("Remove server", f"Remove {name}, its token and its models from Pi?\n\n{default}"
                               "The previous models.json stays next to it as models.json.bak.",
                               icon="warning", default="no", parent=self.app):
            self._change(lambda: pi.remove_server(name), f"Removed {name} from Pi.")

    def open_models_file(self):
        try:
            self.app.open_path(self._models_file())
        except OSError as e:
            self.app.notify(f"Could not open models.json. {e}", "error")

    # ---- where Pi keeps its files ----

    def change_folders(self):
        FoldersDialog(self.app, self._save_folders)

    def _save_folders(self, values):
        """Returns whether the window can close."""
        old = pi.agent_dir()
        changed = {name: value for name, value in values.items()
                   if value != (pi_places.current(name)[0] or "")}
        if not changed:
            return True
        if self.app.running:
            self.app.notify("Wait for the test to finish before changing Pi's folders.", "warn")
            return False
        new = values[pi_places.AGENT] or pi_places.default(pi_places.AGENT)

        def used(folder):
            return any(os.path.exists(os.path.join(folder, f)) for f in ("settings.json", "models.json"))
        copy = False
        if pi_places.AGENT in changed and used(old) and not used(new):
            copy = messagebox.askyesnocancel(
                "Pi's folders", f"{new} has no Pi settings yet.\n\nCopy your settings, models, packages, skills, "
                f"logins and chats there? The originals stay in {old}.\n\nNo starts with empty settings.",
                parent=self.app)
            if copy is None:
                return False

        def job(progress):
            for folder in filter(None, changed.values()):
                os.makedirs(folder, exist_ok=True)
            if copy:
                progress(f"Copying to {new}…")
                pi_places.copy_settings(old, new)
            for name, value in changed.items():
                pi_places.save(name, value)
        self._work("Changing Pi's folders…", job, lambda _result: (
            f"Pi's settings are in {pi.agent_dir()}. Restart Pi in a new terminal to use the change."))
        return True

    # ---- Pi and its packages ----

    def install_pi(self):
        """Install the copy in the offline folder, after downloading one if there is none."""
        folder, computer = self.folder, pi_offline.this_computer()
        copy = pi_offline.saved_pi(folder, computer)
        there = copy and copy.complete
        note = CERTIFICATES if pi_places.installing_skips_certificates() else ""
        if not messagebox.askyesno("Install Pi", (
                f"Install Pi {copy.version} from {folder}? No internet is needed." if there else
                f"Download the newest Pi to {folder} and install it? The download stays there until you delete it.")
                + "\n\nIt is installed for your account only, without admin rights. Node.js is included, and is "
                f"installed too if this computer has none that works.{note}", parent=self.app):
            return

        def job(progress):
            if not there:
                pi_offline.save_pi(folder, computer, progress, self.stop_event.is_set)
            return pi_offline.install(pi_offline.saved_pi(folder, computer), folder, progress, self.stop_event.is_set)
        self._work("Installing Pi…", job, lambda remark: f"Installed Pi. {remark or 'Open a new terminal and type pi.'}")

    def open_folder(self):
        folder = pi.agent_dir()
        if os.path.isdir(folder):
            self.app.open_path(folder)
        else:
            self.app.notify(f"{folder} does not exist yet. Pi makes it when it first starts.", "warn")

    def open_page(self):
        if self.view == "packages":
            package = self._package()
            url = package and (f"https://www.npmjs.com/package/{package.npm_name}" if package.npm_name
                               else package.homepage)
        else:
            url = (self._result() or {}).get("page")
        if url and url.startswith("https://"):
            webbrowser.open(url)

    def _work(self, doing, job, done):
        """Run job(progress) in the background, then done(result), which returns the message."""
        app = self.app
        if self.working:
            return
        if app.running:
            app.notify("Wait for the test to finish: this would slow it down.", "warn")
            return
        if app.models_page.pulling:
            app.notify("Wait for the Models page to finish.", "warn")
            return
        self.stop_event.clear()
        self.working = True
        self.info.configure(text=doing)
        app.notify(doing)
        self._draw_buttons()

        def progress(line):
            app.call(lambda: self.info.configure(text=line))

        def work():
            try:
                result = job(progress)
                app.call(lambda: self._finished(lambda: done(result), "ok"))
            except pi.PiStopped:
                app.call(lambda: self._finished(lambda: "Stopped.", "warn"))
            except Exception as e:
                error = str(e)
                app.call(lambda: self._finished(lambda: error, "error"))
        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def _finished(self, message, kind):
        self.working, self.worker = False, None
        text = message()
        self.info.configure(text=text)
        self.refresh()
        self.app.notify(text, kind)

    def _command(self, doing, args, success):
        self._work(doing, lambda progress: pi.run(args, progress, self.stop_event.is_set),
                   lambda _printed: success)

    def check_updates(self):
        names = [pi.PI_PACKAGE, *dict.fromkeys(p.npm_name for p in self.packages if p.npm_name)]

        def job(progress):
            latest, failed = {}, None
            for name in names:
                if self.stop_event.is_set():
                    raise pi.PiStopped()
                progress(f"Checking {name}…")
                try:
                    latest[name] = pi.latest_version(name)
                except pi.PiError as e:
                    failed = e
            if not latest:
                raise failed
            return latest

        def done(latest):
            self.latest = latest
            versions = {p.npm_name: p.version for p in self.packages}
            versions[pi.PI_PACKAGE] = self.version or ""
            count = sum(pi.is_newer(new, versions.get(name, "")) for name, new in latest.items())
            missed = len(names) - len(latest)
            return (f"{count} update{'' if count == 1 else 's'} available." if count
                    else "Everything is up to date.") + (f" {missed} could not be checked." if missed else "")
        self._work("Checking for updates…", job, done)

    def update_pi(self):
        if messagebox.askyesno("Update Pi", "Update Pi to the newest version?\n\nClose Pi first if it is open.",
                               parent=self.app):
            self._command("Updating Pi…", ["update", "--self"], "Pi is up to date.")

    def update_package(self):
        package = self._package()
        if package and package.pinned:
            self.app.notify(f"{package.source} is held at that version. To change it, install it again "
                            "without a version.", "warn")
        elif package:
            self._command(f"Updating {package.name}…", ["update", "--extension", package.source],
                          f"{package.name} is up to date.")

    def update_packages(self):
        self._command("Updating all packages…", ["update", "--extensions"], "All packages are up to date.")

    def remove_package(self):
        package = self._package()
        if package and messagebox.askyesno(
                "Remove package", f"Remove {package.name} from Pi?", icon="warning", default="no",
                parent=self.app):
            self._command(f"Removing {package.name}…", ["remove", package.source],
                          f"Removed {package.name}.")

    def search(self):
        words = self.words.get().strip()

        def done(found):
            self.found, self.searched = found, words
            return f"Found {len(found)} packages." if found else f"No Pi packages found for {words}."
        self._work("Searching npm…", lambda _progress: pi.search_packages(words), done)

    def _wanted_source(self):
        """The package picked or typed under Find packages."""
        typed = self.words.get().strip()  # typed after the search: a name to install
        result = self._result() if typed == self.searched else None
        try:
            return pi.clean_source(result["name"] if result else typed)
        except pi.PiError as e:
            self.app.notify(str(e), "warn")
            return None

    # ---- the offline folder ----

    def choose_folder(self):
        if self.app.models_page.pulling:
            self.app.notify("Wait for the model download to finish.", "warn")
            return
        self.app.models_page.choose_folder()
        self._draw()

    def save_pi(self):
        self._save([None])

    def save_all(self):
        self._save([p.source for p in self.packages if p.npm_name])

    def save_selected(self):
        if self.view == "find":
            source = self._wanted_source()
        else:
            package = self._package()
            source = package and package.source
        if source and not source.startswith("npm:"):
            self.app.notify("Only packages from npm can be saved, not ones from git or a folder.", "warn")
        elif source:
            self._save([source])

    def _save(self, sources):
        """Save packages in the offline folder; None stands for Pi itself."""
        folder, computer = self.folder, self.computer.get()
        what = ("Pi" if sources == [None] else sources[0].removeprefix("npm:") if len(sources) == 1
                else f"{len(sources)} packages")
        if not messagebox.askyesno(
                "Save to folder", f"Save {what} for {computer} computers in {folder}?\n\nEverything needed "
                "to install without internet is included. The kind of computer is chosen under "
                "Offline folder.", parent=self.app):
            return

        def job(progress):
            failed = []
            for source in sources:
                label = source.removeprefix("npm:") if source else "Pi"

                def line(text, label=label):
                    progress(f"{label}: {text}")
                try:
                    if source:
                        pi_offline.save_package(source, folder, computer, line, self.stop_event.is_set)
                    else:
                        pi_offline.save_pi(folder, computer, line, self.stop_event.is_set)
                except pi.PiError as e:
                    if len(sources) == 1:
                        raise
                    failed.append(f"{label}: {e}")
            if failed:
                raise pi.PiError(f"Saved {len(sources) - len(failed)} of {len(sources)}. " + " ".join(failed))
        self._work(f"Saving {what}…", job, lambda _r: f"Saved {what} for {computer} in {folder}.")

    def install_saved(self, every=False):
        """Install from the folder, without internet."""
        items = (self._installable() + self._new_saved_skills() if every
                 else [s for s in (self._saved(), self._saved_skill()) if s])
        if not items:
            return
        folder = self.folder
        def is_pi(item):
            return isinstance(item, pi_offline.Saved) and item.is_pi
        names = ", ".join("Pi" if is_pi(s) else s.name for s in items)
        note = CERTIFICATES if any(map(is_pi, items)) and pi_places.installing_skips_certificates() else ""
        if not messagebox.askyesno(
                "Install from folder", f"Install {names} from {folder}?\n\nThis runs programs from that "
                f"folder with full access to your computer. Only use a folder you trust.{note}", icon="warning",
                default="no", parent=self.app):
            return

        def job(progress):
            remarks = []
            for item in items:
                try:
                    if isinstance(item, skills.Skill):
                        skills.install_saved(item)
                        continue
                    remark = pi_offline.install(item, folder, progress, self.stop_event.is_set)
                except pi.PiError as e:
                    if is_pi(item) or len(items) == 1:
                        raise
                    remark = f"Not installed. {e}"
                if remark:
                    remarks.append(f"{item.name}: {remark}")
            return remarks

        def done(remarks):
            return " ".join([f"Installed {names} from the folder." if not remarks
                             else "Finished, with remarks.", *remarks])
        self._work(f"Installing {names}…", job, done)

    def install_package(self):
        source = self._wanted_source()
        if not source:
            return
        if source in {p.source for p in self.packages}:
            self.app.notify(f"{source} is already installed.", "warn")
            return
        if messagebox.askyesno(
                "Install package", f"Install {source} in Pi?\n\nPackages run with full access to your "
                "computer and files. Only install ones you trust.", icon="warning", default="no",
                parent=self.app):
            self._command(f"Installing {source}…", ["install", source],
                          f"Installed {source}. Restart Pi or type /reload in it.")
