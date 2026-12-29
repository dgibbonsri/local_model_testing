"""Pi page of the desktop app: the Pi coding agent, its models and its packages."""
from __future__ import annotations

import os
import threading
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from tkinter import messagebox, ttk
import tkinter as tk

from . import applied, catalog, full_context, pi, pi_context, pi_offline, pi_places, skills, tuning, ui
from .ollama_client import OllamaError, show_model
from .pi_dialogs import ContextDialog, FoldersDialog, ServerDialog
from .skills_page import SkillLists

# tab -> its views: (key, label of the switch)
TABS = {"Models": (("models", "Ollama"), ("servers", "Other servers")),
        "Packages": (("packages", "Installed"), ("find", "Find new")),
        "Skills": (("skills", "Installed"), ("find_skills", "Find new")),
        "Offline folder": (("folder", ""),)}
CERTIFICATES = ("\n\nInstalling Pi also sets your user variable NODE_TLS_REJECT_UNAUTHORIZED to 0, so Node.js "
                "programs stop checking certificates.")


class PiPage(SkillLists, ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.working = False      # a Pi command or an npm request is running
        self.worker = None        # its thread
        self.stop_event = threading.Event()
        self.version = None       # None: not known yet, "": Pi is not installed
        self.checking = False
        self.popular = False      # looking for the most used packages
        self.looked = set()       # what was already asked online without being told to
        self.latest = {}          # npm name -> newest version, after Check for updates
        self.found = []           # search results
        self.searched = ""        # what they were searched with
        self.packages = []
        self.saved = []           # what the offline folder has
        self.in_pi = {}           # model name -> entry in models.json
        self.reads = {}           # model name -> tokens Ollama lets it read
        self.used = {}            # model name -> settings every program gets from it
        self.used_known = False   # was Ollama asked for them?
        self.reads_id = 0
        self.short = {}           # model name -> tokens Pi may send, where Ollama reads less
        self.servers = {}         # name -> entry in models.json
        self.provider = None
        self.default = ("", "")
        self.usage = None         # pi_context.Usage, once measured
        self.usage_problem = ""
        self.measuring, self.measured_for, self.after_measuring = False, None, []
        self.problem = ""         # why Pi's files can't be used
        px = app.px

        top = ui.card(self, px=px)
        top.outer.pack(fill="x", pady=(0, px(10)))
        row = ttk.Frame(top, style="Plain.TFrame")
        row.pack(fill="x")
        self.about = ttk.Label(row, text="Looking for Pi…", style="Card.TLabel")
        self.about.pack(side="left")
        ttk.Button(row, text="Pi's website", style="Link.TButton",
                   command=lambda: webbrowser.open(pi.WEBSITE)).pack(side="left", padx=px(8))
        self.check_btn = ttk.Button(row, text="Check for updates", command=self.check_updates)
        self.check_btn.pack(side="right")
        place = ttk.Frame(top, style="Plain.TFrame")
        place.pack(fill="x", pady=(px(4), 0))
        self.place = ttk.Label(place, style="Muted.TLabel")
        self.place.pack(side="left")
        ttk.Button(place, text="Open settings folder", style="Link.TButton", command=self.open_folder).pack(
            side="left", padx=(px(8), 0))
        self.folders_btn = ttk.Button(place, text="Change Pi's folders…", style="Link.TButton",
                                      command=self.change_folders)
        self.folders_btn.pack(side="left")
        self.top_buttons = [
            ttk.Button(row, text="Install Pi", style="Accent.TButton", command=self.install_pi),
            ttk.Button(row, text="Download for later", command=self.save_pi),
            ttk.Button(row, text="Update Pi", style="Accent.TButton", command=self.update_pi),
            ttk.Button(row, text="Stop", style="Danger.TButton", command=self.stop_event.set)]
        self.install_pi_btn, self.save_pi_now_btn, self.update_btn, self.stop_btn = self.top_buttons
        self.info = ttk.Label(top, style="Muted.TLabel", justify="left")
        ui.wrap(self.info, top)

        lists = ui.card(self, px=px)
        lists.outer.pack(fill="both", expand=True)
        bar = ttk.Frame(lists, style="Plain.TFrame")
        bar.pack(fill="x", pady=(0, px(6)))
        self.tools = ttk.Frame(lists, style="Plain.TFrame")  # buttons of the chosen list
        self.tools.pack(fill="x", pady=(0, px(6)))
        self.nav, self.switches, self.switch, self.buttons, self.offers = {}, {}, {}, {}, {}
        self.last = {tab: views[0][0] for tab, views in TABS.items()}  # tab -> view it was left at
        for tab, views in TABS.items():
            self.nav[tab] = ttk.Button(bar, text=tab, command=lambda t=tab: self.show(self.last[t]))
            self.nav[tab].pack(side="left", padx=(0, px(4)))
            self.switches[tab] = ttk.Frame(bar, style="Plain.TFrame")
            for key, label in views:
                self.buttons[key], self.offers[key] = ttk.Frame(self.tools, style="Plain.TFrame"), []
                if label:
                    self.switch[key] = ttk.Button(self.switches[tab], text=label, command=lambda k=key: self.show(k))
                    self.switch[key].pack(side="left", padx=(px(4), 0))

        def button(view, text, command, style="TButton"):
            made = ttk.Button(self.buttons[view], text=text, command=command, style=style)
            self.offers[view].append(made)  # _draw_buttons shows it when it can be used
            return made
        self.add_btn = button("models", "Add to Pi", self.add_selected, "Accent.TButton")
        self.default_btn = button("models", "Make default", self.make_default)
        self.context_btn = button("models", "Change context…", self.add_selected)
        self.remove_btn = button("models", "Remove", self.remove_model, "Danger.TButton")
        self.add_all_btn = button("models", "Add all…", self.add_all)
        self.fix_btn = button("models", "Set all contexts…", self.set_contexts)
        self.add_server_btn = button("servers", "Add server…", self.add_server, "Accent.TButton")
        self.change_server_btn = button("servers", "Change…", self.change_server)
        self.remove_server_btn = button("servers", "Remove…", self.remove_server, "Danger.TButton")
        self.file_btn = button("servers", "Open models.json", self.open_models_file)
        self.page_btn = button("packages", "Web page", self.open_page)
        self.update_one_btn = button("packages", "Update", self.update_package)
        self.update_all_btn = button("packages", "Update all", self.update_packages)
        self.save_btn = button("packages", "Save to folder", self.save_selected)
        self.uninstall_btn = button("packages", "Remove…", self.remove_package, "Danger.TButton")
        self.change_btn = ttk.Button(self.switches["Offline folder"], text="Change folder…", command=self.choose_folder)
        self.change_btn.pack()
        self.words = tk.StringVar()
        entry = ttk.Entry(self.buttons["find"], textvariable=self.words, width=30)
        entry.pack(side="left", padx=(0, px(5)))
        entry.bind("<Return>", lambda _e: self.search())
        self.search_btn = button("find", "Search", self.search)
        self.found_web_btn = button("find", "Web page", self.open_page)
        self.save_found_btn = button("find", "Save to folder", self.save_selected)
        self.install_btn = button("find", "Install", self.install_package, "Accent.TButton")
        ttk.Label(self.buttons["folder"], text="Save for", style="Muted.TLabel").pack(side="left")
        self.computer = ttk.Combobox(self.buttons["folder"], values=list(pi_offline.COMPUTERS), width=15,
                                     state="readonly")
        self.computer.set(pi_offline.this_computer())
        self.computer.bind("<<ComboboxSelected>>", lambda _e: self.computer.selection_clear())
        self.computer.pack(side="left", padx=px(6))
        self.save_pi_btn = button("folder", "Save Pi", self.save_pi)
        self.save_all_btn = button("folder", "Save my packages", self.save_all)
        self.save_skills_btn = button("folder", "Save my skills", self.save_all_skills)
        self.install_all_btn = button("folder", "Install all", lambda: self.install_saved(every=True))
        self.install_saved_btn = button("folder", "Install", self.install_saved, "Accent.TButton")

        self.caption = ttk.Label(lists, style="Muted.TLabel", justify="left")
        ui.wrap(self.caption, lists)
        self.caption.pack(anchor="w", pady=(0, px(6)))
        self.captions = dict.fromkeys(self.buttons, "")
        self.details = ttk.Label(lists, style="Muted.TLabel", justify="left")
        ui.wrap(self.details, lists)
        self.tables = {
            "models": ui.Table(lists, [
                ("name", "Model", 180, "w", False),
                ("good", "Good for", 125, "w", False), ("can", "Can do", 200, "w", False),
                ("status", "In Pi", 80, "w", False), ("context", "Context", 70, "e", False),
                ("speed", "Tokens/sec", 85, "e", False), ("note", "Note", 215, "w", True)],
                px, height=8, on_select=self._draw_buttons),
            "servers": ui.Table(lists, [
                ("name", "Name in Pi", 140, "w", False), ("url", "Address", 240, "w", True),
                ("api", "API", 170, "w", False), ("token", "Token", 190, "w", True),
                ("models", "Models", 190, "w", True)],
                px, height=8, on_select=self._draw_buttons),
            "packages": ui.Table(lists, [
                ("name", "Package", 220, "w", False), ("version", "Version", 90, "w", False),
                ("cost", "Context used", 105, "e", False),
                ("status", "Status", 170, "w", False), ("about", "What it does", 300, "w", True)],
                px, height=8, on_select=self._draw_buttons),
            "find": ui.Table(lists, [
                ("name", "Package", 200, "w", False), ("downloads", "Downloads/month", 145, "e", False),
                ("date", "Updated", 105, "w", False), ("by", "By", 120, "w", False),
                ("about", "What it does", 300, "w", True)],
                px, height=8, on_select=self._draw_buttons),
            "folder": ui.Table(lists, [
                ("name", "Name", 210, "w", False), ("version", "Version", 90, "w", False),
                ("computer", "For", 140, "w", False), ("size", "Size (MB)", 95, "e", False),
                ("status", "Status", 170, "w", False), ("about", "What it is", 190, "w", True)],
                px, height=8, on_select=self._draw_buttons),
            **self._build_skills(lists, button)}
        self.show("models")
        self._draw()

    def show(self, key):
        px = self.app.px
        self.view = key
        for tab, views in TABS.items():
            here = key in dict(views)
            self.nav[tab].configure(style="NavOn.TButton" if here else "Nav.TButton")
            self.switches[tab].pack_forget()
            if here:
                self.last[tab] = key
                self.switches[tab].pack(side="right")
        for name, table in self.tables.items():
            table.pack_forget()
            self.buttons[name].pack_forget()
            if name in self.switch:
                self.switch[name].configure(style="NavOn.TButton" if name == key else "Nav.TButton")
        self.details.pack_forget()
        self.buttons[key].pack(side="left", fill="x")
        if key == "folder":
            self._draw()  # a USB stick may have been plugged in
        elif key not in ("models", "servers"):
            self.details.pack(side="bottom", anchor="w", pady=(px(8), 0))
        if key == "find":
            self._look_for_popular()
        self.caption.configure(text=self.captions[key])
        self.tables[key].pack(fill="both", expand=True)
        self._draw_buttons()

    def _say(self, text):
        """Show a line under Pi's version, or take it away."""
        self.info.configure(text=text)
        if text:
            self.info.pack(anchor="w", pady=(self.app.px(8), 0))
        else:
            self.info.pack_forget()

    # ---- asking online without being told to: problems are not shown ----

    def _look(self, what, job, done):
        """Run job() in the background, once if it works, and done(its result)."""
        if what in self.looked or self.app.running:
            return
        self.looked.add(what)

        def work():
            try:
                result = job()
            except Exception:
                self.looked.discard(what)  # probably offline: try again next time
                result = None
            self.app.call(lambda: done(result))
        threading.Thread(target=work, daemon=True).start()

    def _look_for_popular(self):
        def done(found):
            self.popular = False
            if found and not self.found:
                self.found, self.searched = found, ""
            self._draw()
        if not self.found and "popular" not in self.looked:
            self.popular = True
            self._look("popular", lambda: pi.search_packages(""), done)
            self.popular = "popular" in self.looked
            self._draw()

    def _look_for_updates(self):
        names = [pi.PI_PACKAGE, *dict.fromkeys(p.npm_name for p in self.packages if p.npm_name)]

        def ask(name):
            try:
                return pi.latest_version(name)
            except pi.PiError:
                if name == pi.PI_PACKAGE:
                    raise
                return ""  # for example a private package

        def job():
            with ThreadPoolExecutor(max_workers=4) as pool:
                return dict(zip(names, pool.map(ask, names)))

        def done(latest):
            if latest:
                self.latest = {**{n: v for n, v in latest.items() if v}, **self.latest}
                self._draw()
        self._look("updates", job, done)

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
            self._say(f"Pi is installed but does not start. {problem}")
        self._draw()
        if version and self.app.page == "pi":
            self._look_for_updates()
            self.measure()

    def _read_contexts(self):
        """Ask Ollama how much each model really reads."""
        self.reads_id += 1
        ticket, host, names = self.reads_id, self.app.host, [m.name for m in self.app.models]

        def work():
            reads, used = {}, {}
            for name in names:
                if ticket != self.reads_id:
                    return
                try:
                    used[name] = full_context.stored_settings(show_model(host, name))
                    reads[name] = used[name].get("num_ctx")
                except (OllamaError, ValueError, TypeError, AttributeError):
                    pass

            def show():
                if ticket == self.reads_id:
                    self.reads, self.used, self.used_known = reads, used, True
                    self.app.set_in_use(used)
                    self._draw()
            self.app.call(show)
        threading.Thread(target=work, daemon=True).start()

    def _server_context(self):
        """Context size Ollama gives a model unless it says otherwise, or None if not known."""
        value = (self.app.settings_items.get("OLLAMA_CONTEXT_LENGTH") or {}).get("value")
        return int(value) if tuning.is_local(self.app.host) and str(value or "").isdigit() else None

    def _speed_in_pi(self, name, entry) -> float | None:
        """What auto-tune measured with the context size Pi uses, if it tried that one."""
        rec, trial = self.app.recommended.get(name), None
        if entry and rec and rec.counts:
            trial = tuning.tested_sizes(self.app.measured.get(name), "pi").get(entry.get("contextWindow"))
        return trial and trial["speed"]

    def _too_small(self, entry) -> bool:
        """Does Pi alone fill the context of this model in models.json?"""
        size = (entry or {}).get("contextWindow")
        return bool(self.usage) and isinstance(size, int) and size <= self.usage.total

    def _draw(self):
        app = self.app
        self.problem, before = "", set(self.in_pi)
        try:
            self.packages, self.default = pi.packages(), pi.default_model()
        except pi.PiError as e:
            self.packages, self.default, self.problem = [], ("", ""), str(e)
        try:
            self.provider, self.in_pi = pi.ollama_models(app.host)
        except pi.PiError as e:
            self.provider, self.in_pi, self.problem = None, {}, str(e)
        if app.models and set(self.in_pi) != before:
            app.needs_changed()  # models in Pi are for coding unless something else was chosen

        newest = self.latest.get(pi.PI_PACKAGE, "")
        newer = pi.is_newer(newest, self.version or "")
        self.about.configure(
            text="Looking for Pi…" if self.version is None
            else "Pi is not installed on this computer." if not self.version
            else "Pi is installed" if self.version == "?" else f"Pi {self.version}" + (
                f"   ·   {newest} is available" if newer else "   ·   up to date" if newest else "") + (
                f"   ·   starts with {self.default[1]}" if self.default[1] else ""))
        self.place.configure(text=f"Folder: {pi.agent_dir()}")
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
                m.name, entry, self._speed_in_pi(m.name, entry) or speeds.get(m.name), catalog.can_do(m.name, m.capabilities),
                f"⚠ Ollama reads only {self.reads.get(m.name) or given:,}" if m.name in self.short
                else "⚠ Too small for your packages" if self._too_small(entry)
                else "" if not m.capabilities or "tools" in m.capabilities
                else "Can't use tools, so Pi can only chat with it",
                "error" if m.name in self.short or self._too_small(entry) else None))
        for name, entry in self.in_pi.items():
            if name not in installed and app.models:
                rows.append(self._model_row(name, entry, None, catalog.can_do(name), "Not installed in Ollama", "error"))
        self.tables["models"].set_rows(rows)
        text = self.problem or (f"{len(self.in_pi)} of these are in Pi's models.json. Pick a model and "
                                "add it; in Pi, choose it with /model.")
        if self.short:
            count = len(self.short)
            text += (f"\n⚠ Pi may send {'a model' if count == 1 else f'{count} models'} more context than Ollama "
                     "reads. Ollama silently drops the rest, so Pi forgets things. Press Set all contexts.")
        elif self.usage and any(name in installed and self._too_small(entry) for name, entry in self.in_pi.items()):
            text += (f"\n⚠ Pi sends about {self.usage.total:,} tokens before you type anything, mostly for packages. That "
                     "is too much for some models. Press Set all contexts, or remove packages you don't use.")
        self.captions["models"] = text
        self._draw_servers()

        rows = []
        for p in self.packages:
            latest = self.latest.get(p.npm_name, "")
            cost = self.usage.packages.get(p.source) if self.usage else None
            rows.append({"id": p.source, "sort": {"cost": cost}, "tags": () if p.installed else ("error",), "cells": {
                "name": p.name, "version": p.version or "—", "about": p.about or "—",
                "cost": "…" if self.measuring else "—" if cost is None else f"~{cost:,}" if cost else "0",
                "status": "Files are missing" if not p.installed
                else f"{latest} is available" if pi.is_newer(latest, p.version)
                else "Up to date" if latest else "Installed"}})
        self.tables["packages"].set_rows(rows)
        self.captions["packages"] = self.problem or (
            f"{len(rows)} package{'' if len(rows) == 1 else 's'}, installed for all your projects." if rows
            else "No packages yet. Look for some under Find new.")
        if self.usage:
            u = self.usage
            self.captions["packages"] += (
                f" Pi sends about {u.total:,} tokens before you type anything: {u.total - u.pi - u.own:,} for "
                f"packages, {u.own:,} for your skills and files, {u.pi:,} for Pi itself.")
        elif self.usage_problem:
            self.captions["packages"] += f" {self.usage_problem}"

        mine = {p.npm_name for p in self.packages}
        self.tables["find"].set_rows({
            "id": f["name"], "sort": {"downloads": f["downloads"]},
            "cells": {"name": f["name"], "downloads": f"{f['downloads']:,}", "date": f["date"],
                      "by": f["by"], "about": ("Installed. " if f["name"] in mine else "") + f["about"]}}
            for f in self.found)
        self.captions["find"] = (
            f"{len(self.found)} packages from npm. Anyone can publish one, and it runs with full access "
            "to your computer: check its web page first." if self.found
            else "Looking for the most used packages…" if self.popular
            else "Search npm for Pi packages; leave the box empty for the most used ones.")
        self.captions["find"] += " To install one by name, git address or folder, type that and press Install."
        self._draw_skills()
        self._draw_saved()
        self.caption.configure(text=self.captions[self.view])
        self._draw_buttons()
        app.draw_home()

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
        """Show only what can be done with the selected row; gray while something is running."""
        if not hasattr(self, "tables") or not hasattr(self, "view"):
            return
        idle, there, offered = not self.working, bool(self.version), set()

        def offer(button, on, ready=True):
            if on:
                offered.add(button)
            button.configure(state="normal" if on and ready else "disabled")
        name = self.tables["models"].selected()
        installed = {m.name for m in self.app.models}
        added = name in self.in_pi
        new = len(installed - set(self.in_pi))
        offer(self.add_btn, name in installed and not added and not self.problem, idle)
        offer(self.context_btn, name in installed and added and not self.problem, idle)
        offer(self.default_btn, added and self.default != (self.provider, name) and not self.problem)
        offer(self.remove_btn, added and not self.problem)
        offer(self.add_all_btn, new > 1 and not self.problem, idle)
        offer(self.fix_btn, len(installed & set(self.in_pi)) > 1 and not self.problem, idle)
        server = self.tables["servers"].selected() in self.servers
        offer(self.add_server_btn, True)
        offer(self.change_server_btn, server, idle)
        offer(self.remove_server_btn, server, idle)
        offer(self.file_btn, os.path.exists(self._models_file()))
        package = self._package()
        offer(self.page_btn, package and (package.npm_name or package.homepage))
        offer(self.update_one_btn, there and package and not package.pinned and self._may_update(package), idle)
        offer(self.update_all_btn, there and any(self._may_update(p) for p in self.packages if not p.pinned), idle)
        offer(self.save_btn, package and package.npm_name, idle)
        offer(self.uninstall_btn, there and package, idle)
        offer(self.search_btn, True, idle)
        offer(self.found_web_btn, self._result())
        offer(self.save_found_btn, True, idle)
        offer(self.install_btn, there, idle)
        offer(self.save_pi_btn, True, idle)
        offer(self.save_all_btn, any(p.npm_name for p in self.packages), idle)
        offer(self.save_skills_btn, any(not s.package for s in self.skills), idle)
        # Pi itself can be installed from the folder when there is none yet.
        saved = self._saved()
        offer(self.install_saved_btn, self._saved_skill() or saved and (saved.is_pi or there), idle)
        offer(self.install_all_btn, self._installable() or self._new_saved_skills(), idle)
        offer(self.change_btn, True, idle)
        self._draw_skill_buttons(offer)
        offer(self.install_pi_btn, self.version == "", idle)
        offer(self.save_pi_now_btn, self.version == "", idle)
        offer(self.update_btn, pi.is_newer(self.latest.get(pi.PI_PACKAGE, ""), self.version or ""), idle)
        offer(self.stop_btn, self.working)
        self.check_btn.configure(state="normal" if there and idle else "disabled")
        self.folders_btn.configure(state="normal" if idle else "disabled")
        gap = self.app.px(5)
        ui.show_buttons(self.top_buttons, offered, side="right", padx=(0, gap))
        for buttons in self.offers.values():
            ui.show_buttons(buttons, offered, side="left", padx=(0, gap))
        if self.view == "packages":
            self.details.configure(text=f"{package.source}\n{package.about}" if package else "")
        elif self.view == "find":
            found = self._result()
            self.details.configure(text=f"{found['name']} {found['version']}\n{found['about']}" if found else "")

    def _may_update(self, package):
        """Not when the newest version is known and installed."""
        latest = self.latest.get(package.npm_name)
        return not latest or not package.version or pi.is_newer(latest, package.version)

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

    def _change(self, job, message):
        """Change one of Pi's files, which is quick, and show the result."""
        try:
            job()
        except pi.PiError as e:
            self.app.notify(str(e), "error")
            return
        self._draw()
        self.app.notify(message, "ok")

    def measure(self, then=None):
        """Find out how much context Pi and its packages use, once per set of packages; then call then()."""
        if then:
            self.after_measuring.append(then)
        key = (self.version, tuple((p.source, p.version) for p in self.packages), tuple(s.id for s in self.skills))
        if self.measuring:
            return
        if key == self.measured_for or not self.version or self.app.running or self.working:
            self._measured()
            return
        self.measuring, self.measured_for = True, key

        def work():
            try:
                usage, problem = pi_context.measure(), ""
            except Exception as e:
                usage, problem = None, str(e)
            self.app.call(lambda: self._measured(usage, problem))
        threading.Thread(target=work, daemon=True).start()

    def _measured(self, usage=None, problem=None):
        if problem is not None:
            self.measuring, self.usage, self.usage_problem = False, usage, problem
            self._draw()
            self.app.needs_changed()
        waiting, self.after_measuring = self.after_measuring, []
        for then in waiting:
            then()

    def _facts(self, model) -> dict:
        """What is known about context sizes of a model, for the window that asks for one."""
        rec = self.app.recommended.get(model.name)
        found = self.app.measured.get(model.name) if rec and rec.counts else None
        now = self.in_pi.get(model.name, {}).get("contextWindow")
        tuned = rec.options.get("num_ctx") if found and rec.speed else None
        return {"now": now if isinstance(now, int) else None, "tuned": tuned,
                "suggested": pi_context.suggest(self.usage, tuned, model.context_length),
                "speeds": {size: t["speed"] for size, t in tuning.tested_sizes(found, "pi").items()}}

    def add(self, names):
        """Add installed models to Pi, or change their context size, after asking for the size."""
        models = [m for m in self.app.models if m.name in names]
        if not models or self.working:
            return
        label = models[0].name if len(models) == 1 else f"{len(models)} models"
        known = all(m.name in self.in_pi for m in models)
        if self.measured_for is None or self.measuring:
            self.app.notify("Measuring how much context your Pi uses…")
        self.measure(lambda: ContextDialog(
            self.app, f"Context size of {label}" if known else f"Add {label} to Pi", models, self._facts, self.usage,
            lambda sizes, both: self._add(models, label, known, sizes, both)))

    def _add(self, models, label, known, sizes, both):
        app, host, usage = self.app, self.app.host, self.usage
        jobs = []
        for m in models if both else ():
            rec, size = app.recommended.get(m.name), sizes[m.name]
            found = app.measured.get(m.name) if rec and rec.counts else None
            # What was measured with this size is better than what happens to be in use.
            own = None if size in tuning.tested_sizes(found) else app.tuning.get(m.name)
            jobs.append((m, tuning.options_for(size, own, found, app.hardware, "pi") if tuning.is_local(host)
                         else {**(app.tuning.get(m.name) or {}), "num_ctx": size}))

        def job(progress):
            if both:
                return applied.apply(host, jobs, usage, set(sizes), app.keep_change, progress, self.stop_event.is_set)
            pi.add_models(host, models, sizes)
            pi.set_budgets(pi.ollama_models(host)[0], {
                name: pi_context.budget(size, usage) for name, size in sizes.items()})
            return []

        def done(changes):
            app.settings_changed({c["model"]: c["after"] for c in changes})
            if not known:
                return f"Added {label} to Pi. In Pi, type /model to choose."
            return (f"Pi now uses {sizes[models[0].name]:,} tokens of context for {label}." if len(models) == 1
                    else f"Changed the context of {label}.")
        self._work(f"Changing {label}…" if known else f"Adding {label} to Pi…", job, done)

    def set_contexts(self):
        """Choose the context of every installed model that Pi has."""
        self.add(list(self.in_pi))

    def add_selected(self):
        """Also changes the context size of a model that Pi has."""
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

    def _work(self, doing, job, done, title=""):
        """Run job(progress) in the background, then done(result), which returns the message.

        With a title, problems also open a window, because another one may cover this page.
        """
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
        self._say(doing)
        app.notify(doing)
        self._draw_buttons()
        app.draw_home()

        def progress(line):
            app.call(lambda: self._say(line))

        def work():
            try:
                result = job(progress)
                app.call(lambda: self._finished(lambda: done(result), "ok"))
            except pi.PiStopped:
                app.call(lambda: self._finished(lambda: "Stopped.", "warn"))
            except Exception as e:
                error = str(e)
                app.call(lambda: self._finished(lambda: error, "error"))
                if title:
                    app.call(lambda: messagebox.showerror(title, error, parent=app.focus_get() or app))
        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def _finished(self, message, kind):
        self.working, self.worker = False, None
        text = message()
        # The status bar has room for a short message only.
        self._say(text if kind == "error" or len(text) > 100 else "")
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
        """The package picked or typed under Packages > Find new."""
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
