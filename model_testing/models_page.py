"""Models page of the desktop app: recommended models, installing, and offline copies."""
from __future__ import annotations

import json
import os
import threading
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from tkinter import filedialog, messagebox, ttk
import tkinter as tk

from . import catalog, pi_places, programs, tuning, ui
from .metrics import fmt_params, fmt_size_gb, params_billions
from .offline import delete_saved_model, download_model, install_model, list_folder
from .ollama_client import (
    Cancelled, delete_model, download_size, full_name, MODEL_NAME, OllamaError, pull_model,
    server_version, too_old)

LIBRARY = "https://ollama.com/library"
THIS_COMPUTER, ALL_MODELS = "This computer", "All models"
VIEWS = (("recommended", "Recommended"), ("installed", "Installed"), ("folder", "Offline folder"),
         ("programs", "Programs"))
PI_SIZE = "about 90 MB"  # Pi with Node.js and its search tools


class ModelsPage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.pulling = False      # downloading or installing
        self.stop_event = threading.Event()
        self.version = ""         # of the Ollama server
        self.settings = self._load_settings()
        self.folder = str(self.settings.get("offline_folder") or app.offline_dir)
        self.hide_chinese = self.settings.get("hide_chinese") is True
        self.offline = []         # models in the offline folder
        self.filled = None        # last name taken from a list
        self.installed = {}       # program -> programs.Installed
        self.releases = {}        # program -> newest version, once its maker was asked
        self.release_problems = {}
        self.looking = False      # for versions of programs
        self.look_online = False  # once more when done, then also for the newest versions
        self.copies = {}          # (program, computer) -> copy in the folder
        px = app.px

        get = ui.card(self, "Get a model", px)
        get.outer.pack(fill="x", pady=(0, px(10)))
        row = ttk.Frame(get, style="Plain.TFrame")
        row.pack(fill="x")
        self.name_var = tk.StringVar()
        entry = ttk.Entry(row, textvariable=self.name_var, width=30)
        entry.pack(side="left")
        entry.bind("<Return>", lambda _e: self.install())
        self.install_btn = ttk.Button(row, text="Install", style="Accent.TButton",
                                      command=self.install)
        self.install_btn.pack(side="left", padx=(px(8), 0))
        self.download_btn = ttk.Button(row, text="Download to folder", command=self.download)
        self.download_btn.pack(side="left", padx=px(8))
        self.stop_btn = ttk.Button(row, text="Stop", style="Danger.TButton", command=self.stop_event.set)
        ttk.Button(row, text="Browse models online",
                   command=lambda: webbrowser.open(LIBRARY)).pack(side="right")
        self.info = ttk.Label(get, style="Muted.TLabel", justify="left",
                              text="Pick a model below, or type a name from ollama.com. Download to "
                                   "folder saves a copy for computers without internet.")
        ui.wrap(self.info, get)
        self.info.pack(anchor="w", pady=(px(8), 0))
        self.progress = ttk.Progressbar(get, maximum=1.0)  # shown while downloading

        lists = ui.card(self, px=px)
        lists.outer.pack(fill="both", expand=True)
        top = ttk.Frame(lists, style="Plain.TFrame")
        top.pack(fill="x", pady=(0, px(6)))
        self.nav = {}
        for key, label in VIEWS:
            self.nav[key] = ttk.Button(top, text=label, command=lambda k=key: self.show(k))
            self.nav[key].pack(side="left", padx=(0, px(4)))
        self.installed_buttons = ttk.Frame(top, style="Plain.TFrame")
        self.remove_btn = ttk.Button(self.installed_buttons, text="Remove…", style="Danger.TButton",
                                     command=self.remove)
        self.pi_btn = ttk.Button(self.installed_buttons, text="Add to Pi", command=self.add_to_pi)
        self.filters = ttk.Frame(top, style="Plain.TFrame")
        self.hide_btn = ttk.Button(self.filters, command=self.toggle_chinese)
        self.hide_btn.pack(side="right")
        self.computer = ttk.Combobox(self.filters, state="readonly", width=28,
                                     values=[THIS_COMPUTER, *catalog.COMPUTERS, ALL_MODELS])
        saved = self.settings.get("list_for")
        self.computer.set(saved if saved in self.computer["values"] else THIS_COMPUTER)
        self.computer.bind("<<ComboboxSelected>>", lambda _e: self._pick_computer())
        self.computer.pack(side="right", padx=px(8))
        ttk.Label(self.filters, text="For", style="Muted.TLabel").pack(side="right")
        self.folder_buttons = ttk.Frame(top, style="Plain.TFrame")
        self.install_folder_btn = ttk.Button(self.folder_buttons, text="Install from folder",
                                             style="Accent.TButton", command=self.install_offline)
        self.folder_btn = ttk.Button(self.folder_buttons, text="Change folder…",
                                     command=self.choose_folder)
        self.delete_btn = ttk.Button(self.folder_buttons, text="Delete…", style="Danger.TButton",
                                     command=self.delete_offline)
        self.program_bar = ttk.Frame(lists, style="Plain.TFrame")
        ttk.Label(self.program_bar, text="Download for", style="Muted.TLabel").pack(side="left")
        self.target = ttk.Combobox(self.program_bar, state="readonly", width=20, values=programs.COMPUTERS)
        self.target.set(programs.this_computer())
        self.target.bind("<<ComboboxSelected>>", lambda _e: (self.target.selection_clear(),
                                                             self._draw_programs(),
                                                             self.caption.configure(text=self.captions["programs"])))
        self.target.pack(side="left", padx=px(8))

        def program_button(text, command, style="TButton"):
            return ttk.Button(self.program_bar, text=text, command=command, style=style)
        self.save_program_btn = program_button("Download", self.save_program)
        self.save_programs_btn = program_button("Download all", self.save_all_programs)
        self.program_btn = program_button("Install", self.install_program, "Accent.TButton")
        self.saved_program_btn = program_button("Install from folder", self.install_saved_program)
        self.delete_program_btn = program_button("Delete…", self.delete_program, "Danger.TButton")
        self.certificates_var = tk.BooleanVar()
        self.certificates_box = ttk.Checkbutton(
            lists, variable=self.certificates_var, command=self.set_certificates,
            text="Let Node.js, Pi and npm accept any certificate (NODE_TLS_REJECT_UNAUTHORIZED=0). Less safe.")
        self.caption = ttk.Label(lists, style="Muted.TLabel", justify="left")
        ui.wrap(self.caption, lists)
        self.caption.pack(anchor="w", pady=(0, px(6)))
        self.captions = dict.fromkeys(self.nav, "")

        self.picks = ui.Table(lists, [
            ("name", "Model", 160, "w", True), ("good", "Good for", 125, "w", False), ("can", "Can do", 170, "w", False),
            ("size", "Size (GB)", 70, "e", False), ("params", "Size (b)", 60, "e", False),
            ("speed", "Expected speed", 170, "w", False),
            ("status", "Status", 115, "w", False), ("country", "Country", 95, "w", False),
            ("released", "Released", 85, "w", False)],
            px, height=8, on_select=self._pick, drop=("can",))
        self.details = ttk.Label(lists, style="Muted.TLabel", justify="left")
        ui.wrap(self.details, lists)
        self.table = ui.Table(lists, [
            ("name", "Model", 170, "w", True), ("good", "Good for", 125, "w", False), ("can", "Can do", 200, "w", False),
            ("size", "Size (GB)", 75, "e", False), ("params", "Size (b)", 60, "e", False),
            ("speed", "Tokens/sec", 90, "e", False), ("quant", "Quantization", 100, "w", False),
            ("fit", "On this computer", 230, "w", True)], px, height=8, on_select=self._draw_buttons,
            drop=("quant", "params"))
        self.folder_table = ui.Table(lists, [
            ("name", "Model", 170, "w", True), ("good", "Good for", 125, "w", False), ("can", "Can do", 200, "w", False),
            ("size", "Size (GB)", 75, "e", False), ("params", "Size (b)", 60, "e", False),
            ("status", "Status", 130, "w", False),
            ("fit", "On this computer", 210, "w", True)],
            px, height=8, on_select=lambda: (self._fill_name(self.folder_table), self._draw_buttons()))
        self.program_table = ui.Table(lists, [
            ("name", "Program", 110, "w", False), ("here", "On this computer", 230, "w", True),
            ("newest", "Newest", 100, "w", False), ("saved", "In folder", 100, "w", False),
            ("size", "Size (MB)", 90, "e", False), ("status", "Status", 200, "w", True)],
            px, height=8, on_select=self._draw_program_buttons)
        self.tables = {"recommended": self.picks, "installed": self.table,
                       "folder": self.folder_table, "programs": self.program_table}
        self.show("recommended")
        self._draw()

    def show(self, key):
        px = self.app.px
        for name, table in self.tables.items():
            self.nav[name].configure(style="NavOn.TButton" if name == key else "Nav.TButton")
            table.pack_forget()
        self.view = key
        self.installed_buttons.pack_forget()
        self.filters.pack_forget()
        self.details.pack_forget()
        self.folder_buttons.pack_forget()
        self.program_bar.pack_forget()
        self.certificates_box.pack_forget()
        if key == "recommended":
            self.filters.pack(side="right")
            self.details.pack(side="bottom", anchor="w", pady=(px(8), 0))
        elif key == "installed":
            self.installed_buttons.pack(side="right")
        elif key == "folder":
            self.folder_buttons.pack(side="right")
            self._draw()  # the folder may have changed, for example a USB stick was plugged in
        elif key == "programs":
            self.program_bar.pack(fill="x", pady=(0, px(6)), before=self.caption)
            if pi_places.WINDOWS:
                self.certificates_box.pack(side="bottom", anchor="w", pady=(px(8), 0))
            self._draw()
            self.look_for_programs()
        self.caption.configure(text=self.captions[key])
        self.tables[key].pack(fill="both", expand=True)

    def _pick(self):
        self._fill_name(self.picks)
        pick = next((p for p in catalog.MODELS if p.name == self.picks.selected()), None)
        self.details.configure(text=pick.details() if pick else "Pick a model to see more about it.")

    def toggle_chinese(self):
        self.hide_chinese = not self.hide_chinese
        self._save_setting("hide_chinese", self.hide_chinese)
        self._draw()

    def _pick_computer(self):
        self.computer.selection_clear()
        self._save_setting("list_for", self.computer.get())
        self._draw()

    def _fill_name(self, table):
        # Redrawing a list selects its row again, which must not replace a name being typed.
        name = table.selected()
        if name and name != self.filled and not self.pulling:
            self.filled = name
            self.name_var.set(name)

    def refresh(self):
        """Draw again, and ask Ollama for its version, which some models depend on."""
        host = self.app.host
        self._draw()

        def work():
            version = server_version(host)
            self.app.call(lambda: self._set_version(version))
        threading.Thread(target=work, daemon=True).start()

    def _set_version(self, version):
        if version != self.version:
            self.version = version
            self._draw()

    def _speeds(self):
        """Newest measured speed of each model."""
        speeds = {}
        for report in self.app.reports.values():  # newest first
            for s in report["summaries"]:
                if s["overall_median_tokens_per_sec"]:
                    speeds.setdefault(s["model"], s["overall_median_tokens_per_sec"])
        return speeds

    def _draw(self):
        app = self.app
        local = tuning.is_local(app.host)
        installed = {m.name.lower() for m in app.models}
        self.offline = list_folder(self.folder)
        in_folder = {m.name.lower() for m in self.offline if m.complete}
        measured_speeds = self._speeds()
        speeds = measured_speeds if local else {}

        def status(name, requires):
            notes = [text for there, text in (
                (name.lower() in installed, "Installed"), (name.lower() in in_folder, "In folder")) if there]
            if "Installed" not in notes and too_old(self.version, requires):
                notes.insert(0, f"Needs Ollama {requires}")
            return ", ".join(notes)

        rows = []
        choice = self.computer.get()
        hardware = catalog.COMPUTERS.get(choice, app.hardware)
        elsewhere = hardware is not app.hardware
        listed = (catalog.rated if choice == ALL_MODELS else catalog.recommended)(hardware)
        shown = [row for row in listed
                 if not (self.hide_chinese and "China" in row[0].countries)]
        for order, (p, rank, speed) in enumerate(shown):
            measured = None if elsewhere else speeds.get(p.name)
            rows.append({"id": p.name, "sort": {"size": p.gb, "params": params_billions(p.params), "speed": -order,
                                  "released": p.released.lstrip("~")},
                         "tags": ("muted",) if not elsewhere and (
                             (choice == ALL_MODELS and rank >= catalog.UNSUITABLE) or too_old(self.version, p.requires)) else (),
                         "cells": {"name": p.name, "size": f"{p.gb:.1f}",
                                   "params": fmt_params(p.params),
                                   "speed": f"Measured {measured:.0f} tok/s" if measured else speed,
                                   "good": p.good_for, "can": catalog.can_do(p.name), "released": p.released,
                                   "country": " / ".join(p.countries) or "—",
                                   "status": status(p.name, p.requires)}})
        self.picks.set_rows(rows)
        self._pick()
        self.hide_btn.configure(text=f"{'Show' if self.hide_chinese else 'Hide'} Chinese models")
        hidden = len(listed) - len(shown)
        hidden = f" ({hidden} hidden)" if hidden else ""
        self.captions["recommended"] = (
            f"All {len(listed)} models{hidden}, with the speed on this computer. Gray ones don't "
            "suit it, but can be downloaded to a folder for another." if choice == ALL_MODELS else
            f"The best {len(listed)} models{hidden} for a computer with a {hardware.gpu_name} and "
            f"{hardware.ram_bytes / 2**30:.0f} GB of memory. Speeds are estimates." if elsewhere else
            f"The best {len(listed)} models{hidden} for this computer. {hardware.describe()}")

        self.table.set_rows({
            "id": m.name, "tags": () if tuning.fit_note(m.size_bytes, app.hardware)[0] or not local
            else ("error",), "sort": {"size": m.size_bytes, "params": params_billions(m.parameter_size),
                                       "speed": measured_speeds.get(m.name)},
            "cells": {"name": m.name, "size": fmt_size_gb(m.size_bytes),
                      "speed": f"{measured_speeds[m.name]:.1f}" if m.name in measured_speeds else "—",
                      "params": fmt_params(m.parameter_size), "quant": m.quantization or "—",
                      "good": catalog.good_for(m.name), "can": catalog.can_do(m.name, m.capabilities),
                      "fit": self._fit(m.size_bytes)}} for m in app.models)
        total = sum(m.size_bytes for m in app.models)
        self.captions["installed"] = (f"{len(app.models)} models, {total / 1e9:.0f} GB. Tokens/sec is from "
                                      "each model's newest benchmark.")

        self.folder_table.set_rows({
            "id": m.name, "tags": () if m.complete else ("error",),
            "sort": {"size": m.size_bytes, "params": params_billions(m.params)},
            "cells": {"name": m.name, "size": fmt_size_gb(m.size_bytes), "params": fmt_params(m.params),
                      "status": (status(m.name, m.requires).replace(", In folder", "").replace(
                          "In folder", "Ready to install") if m.complete else "Files are missing"),
                      "good": catalog.good_for(m.name), "can": catalog.can_do(m.name),
                      "fit": self._fit(m.size_bytes)}} for m in self.offline)
        self.captions["folder"] = f"{self.folder}   ·   " + (
            f"{len(self.offline)} model{'' if len(self.offline) == 1 else 's'}. Copy the whole folder "
            "to the other computer, then choose it there." if self.offline
            else "No models here yet. Use Download to folder, or choose a folder that has some.")
        self._draw_buttons()
        self._draw_programs()
        self.caption.configure(text=self.captions[self.view])

    def _draw_buttons(self):
        """Show what can be done with the selected model."""
        if not hasattr(self, "captions") or not hasattr(self, "folder_table"):
            return
        gap = self.app.px(8)
        ui.show_buttons([self.remove_btn, self.pi_btn], {self.remove_btn, self.pi_btn} if self.table.selected()
                        else (), side="right", padx=(gap, 0))
        model = next((m for m in self.offline if m.name == self.folder_table.selected()), None)
        wanted = {self.folder_btn}
        if model:
            wanted.add(self.delete_btn)
            if model.complete and not self._is_installed(model.name):
                wanted.add(self.install_folder_btn)
        buttons = [self.install_folder_btn, self.folder_btn, self.delete_btn]
        ui.show_buttons(buttons, wanted, side="right", padx=(gap, 0))
        for button in buttons:
            button.configure(state="disabled" if self.pulling else "normal")

    def _fit(self, size):
        if not tuning.is_local(self.app.host):
            return "Ollama is on another computer"
        return tuning.fit_label(size, self.app.hardware)

    # ---- the offline folder ----

    def _load_settings(self):
        try:
            with open(self.app.settings_path, encoding="utf-8") as f:
                return dict(json.load(f))
        except (OSError, ValueError, TypeError):
            return {}

    def _save_setting(self, key, value):
        self.settings[key] = value
        try:
            with open(self.app.settings_path, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, indent=2)
        except OSError as e:
            self.app.notify(f"Used now, but could not be remembered. {e}", "warn")

    def choose_folder(self):
        if self.pulling:
            return
        start = self.folder if os.path.isdir(self.folder) else os.path.expanduser("~")
        chosen = filedialog.askdirectory(parent=self.app, initialdir=start,
                                         title="Folder for offline models")
        if not chosen:
            return
        inside = os.path.join(chosen, os.path.basename(self.app.offline_dir))
        def used(folder):
            return list_folder(folder) or any(os.path.isdir(os.path.join(folder, d)) for d in ("pi", "programs"))
        if not used(chosen) and used(inside):
            chosen = inside  # picked the folder, or USB stick, that the copy is in
        self.folder = os.path.normpath(chosen)
        self._save_setting("offline_folder", self.folder)
        self._draw()

    def install_offline(self):
        app, name = self.app, self.folder_table.selected()
        model = next((m for m in self.offline if m.name == name), None)
        if not model:
            app.notify("Pick a model in the list first.", "warn")
            return
        if not self._ready():
            return
        problem = None
        if not tuning.is_local(app.host):
            problem = "Installing from a folder needs Ollama on this computer."
        elif not model.complete:
            problem = f"Some files of {name} are missing. Copy the whole folder again, or download it again."
        elif self._is_installed(name):
            problem = f"{name} is already installed."
        elif too_old(self.version, model.requires):
            problem = f"{name} needs Ollama {model.requires} or newer; this computer has {self.version}."
        if problem:
            app.notify(problem, "warn")
            return
        fits, note = tuning.fit_note(model.size_bytes, app.hardware)
        if not fits and not messagebox.askyesno(
                "Install model", f"{name}: {note}\n\nInstall it anyway?", icon="warning",
                default="no", parent=app):
            return
        host, folder = app.host, self.folder
        self._busy(True)
        self._work(name, "install", "Installing", f"Installed {name} from the folder.",
                   lambda progress: install_model(host, name, folder, progress,
                                                  self.stop_event.is_set))

    def delete_offline(self):
        app, name = self.app, self.folder_table.selected()
        model = next((m for m in self.offline if m.name == name), None)
        if not model:
            app.notify("Pick a model in the list first.", "warn")
            return
        if self.pulling:
            return
        if self._confirm_delete(f"{name} ({model.size_bytes / 1e9:.1f} GB)",
                                "Models installed in Ollama are not changed."):
            self._delete(name, lambda folder: delete_saved_model(folder, name))

    def _confirm_delete(self, what, note):
        return messagebox.askyesno(
            "Delete from folder", f"Delete {what} from {self.folder}?\n\n{note} "
            "Getting this copy back means downloading it again.",
            icon="warning", default="no", parent=self.app)

    def _delete(self, what, job):
        """Run job(folder), which returns the bytes it freed."""
        app, folder = self.app, self.folder
        self._busy(True)
        self.stop_btn.configure(state="disabled")

        def work():
            try:
                freed = job(folder)
                app.call(lambda: self._finished(
                    f"Deleted {what} from the folder. {freed / 1e9:.2f} GB freed.", "ok"))
            except Exception as e:
                error = str(e)
                app.call(lambda: self._finished(error, "error"))
        threading.Thread(target=work, daemon=True).start()

    # ---- programs: Ollama, Python, Node.js, Pi ----

    def look_for_programs(self, online=True):
        """Find out which versions are installed here and, if `online`, which are the newest."""
        if self.looking:
            self.look_online = self.look_online or online
            return
        self.looking, known = True, dict(self.releases)

        def look(program):
            release, problem = known.get(program), ""
            if not release and online:
                try:
                    release = programs.latest(program)
                except Exception as e:
                    problem = str(e)
            return program, programs.installed(program), release, problem

        def work():
            with ThreadPoolExecutor(max_workers=len(programs.PROGRAMS)) as pool:
                found = list(pool.map(look, programs.PROGRAMS))
            self.app.call(lambda: self._found_programs(found))
        threading.Thread(target=work, daemon=True).start()

    def _found_programs(self, found):
        self.looking, self.release_problems = False, {}
        for program, here, release, problem in found:
            self.installed[program] = here
            if release:
                self.releases[program] = release
            if problem:
                self.release_problems[program] = problem
        self._draw()
        if self.look_online:
            self.look_online = False
            self.look_for_programs()
        self.app.draw_home()

    def set_certificates(self):
        on = self.certificates_var.get()
        try:
            pi_places.accept_any_certificate(on)
        except pi_places.PiError as e:
            self.certificates_var.set(not on)
            self.app.notify(str(e), "error")
            return
        self.app.notify(("Node.js programs now accept any certificate." if on else
                         "Node.js programs check certificates again.") + " Reopen terminals and Pi to use this.",
                        "warn" if on else "ok")

    def _draw_programs(self):
        if pi_places.WINDOWS:
            self.certificates_var.set(pi_places.accepts_any_certificate())
        self.copies, computer = programs.saved(self.folder), self.target.get()
        rows = []
        for program, title in programs.PROGRAMS.items():
            copy, release, here = (self.copies.get((program, computer)), self.releases.get(program),
                                   self.installed.get(program))
            newest = release.version if release else ""
            size = copy.size if copy else release.size(computer) if release else 0
            status = ("Not in the folder" if not copy else "Files are missing" if not copy.complete
                      else f"{newest} is available" if too_old(copy.version, newest) else "Ready to install")
            rows.append({"id": program, "sort": {"size": size},
                         "tags": ("error",) if copy and not copy.complete else (),
                         "cells": {"name": title, "newest": newest or "—", "saved": copy.version if copy else "—",
                                   "size": f"{size / 1e6:,.0f}" if size else "—", "status": status,
                                   "here": "Looking…" if not here else "Not installed" if not here.version
                                   else ("Installed" if here.version == "?" else here.version)
                                   + (" (whole system)" if programs.needs_admin(program) else
                                      "" if here.ours else " (installed another way)")}})
        self.program_table.set_rows(rows)
        problem = next(iter(self.release_problems.values()), "")
        self.captions["programs"] = (
            "Installs for your account only, without admin rights"
            + (". Exception: updating the Ollama this whole computer shares."
               if programs.needs_admin("ollama") else ".")
            + "\nFor a computer without internet: choose its type, press Download all, then copy this app "
            "and the offline folder there, side by side."
            + f"\nOffline folder: {self.folder}" + (f"\n{problem}" if problem else ""))
        self._draw_program_buttons()

    def _draw_program_buttons(self):
        program, computer, idle = self.program_table.selected(), self.target.get(), not self.pulling
        copy, release = self.copies.get((program, computer)), self.releases.get(program)
        here = self.installed.get(program)
        older = bool(here and release and (here.version in ("", "?") or too_old(here.version, release.version)))

        current = copy and copy.complete and release and copy.version == release.version
        self.program_btn.configure(text="Install" if not here or not here.version else "Update")
        wanted = {button for button, useful in (
            (self.save_program_btn, release and not current), (self.save_programs_btn, self.releases),
            (self.program_btn, older), (self.delete_program_btn, copy),
            (self.saved_program_btn, copy and copy.complete and programs.suits(computer))) if useful}
        left = [self.save_program_btn, self.save_programs_btn]
        right = [self.program_btn, self.saved_program_btn, self.delete_program_btn]
        for button in left + right:
            button.configure(state="normal" if idle else "disabled")
        gap = self.app.px(6)
        ui.show_buttons(left, wanted, side="left", padx=(0, gap))
        ui.show_buttons(right, wanted, side="right", padx=(gap, 0))

    def save_program(self):
        if self.program_table.selected():
            self._save_programs([self.program_table.selected()])

    def save_all_programs(self):
        self._save_programs(list(programs.PROGRAMS))

    def _save_programs(self, wanted):
        computer, folder, releases = self.target.get(), self.folder, dict(self.releases)

        def is_saved(program):
            copy = self.copies.get((program, computer))
            return copy and copy.complete and copy.version == releases[program].version
        missing = [p for p in wanted if p not in releases]
        wanted = [p for p in wanted if p in releases and not is_saved(p)]
        if not self._ready():
            return
        if not wanted:
            self.app.notify(f"The newest versions for {computer} are already in the folder." if not missing
                            else self.release_problems.get(missing[0], "Try again in a moment."), "warn")
            return
        names = ", ".join(f"{programs.PROGRAMS[p]} {releases[p].version}" for p in wanted)
        size = sum(releases[p].size(computer) for p in wanted)
        if not messagebox.askyesno("Download programs", f"{names} for {computer}: "
                                   + " and ".join(filter(None, [
                                       size and f"{size / 1e9:.2f} GB", "pi" in wanted and PI_SIZE])) + "."
                                   f"\n\nDownload to {folder}?", parent=self.app):
            return

        def job(progress):
            for program in wanted:
                programs.download(program, computer, folder, releases[program], progress,
                                  self.stop_event.is_set)
        self._busy(True)
        self._work(names, "download", "Downloading", f"Saved {names} for {computer}.", job)

    def _confirm_install(self, program, version, how, older=False):
        """Ask before installing. False if it can't or shouldn't be done."""
        if not self._ready():
            return False
        problem, here = programs.cannot_install(program), self.installed.get(program)
        if problem:
            self.info.configure(text=problem)
            self.app.notify(problem, "warn")
            return False
        title, notes = programs.PROGRAMS[program], []
        if older:
            notes.append(f"That is OLDER than the {here.version} on this computer.")
        if programs.needs_admin(program):
            notes.append("This Ollama is installed for the whole system, so you will be asked for an admin password.")
        else:
            notes.append("It is installed for your account only, without admin rights.")
        if program == "pi":
            notes.append("Node.js is included, and is installed too if this computer has none that works.")
        if program in ("node", "pi") and pi_places.installing_skips_certificates():
            notes.append("It also sets your user variable NODE_TLS_REJECT_UNAUTHORIZED to 0, so Node.js programs "
                         "stop checking certificates. You can change that below the list.")
        if program == "ollama":
            notes.append("Your models and settings are kept. Programs using Ollama are interrupted for a moment.")
        elif here and here.version and not here.ours:
            notes.append(f"The {title} {here.version} you already have ({here.path}) stays as it is"
                         + (", and terminals keep using it. Pi will use the new one." if program == "node"
                            else ", and this app keeps using it."))
        return messagebox.askyesno(f"Install {title}", f"Install {title} {version}? {how}\n\n" + "\n\n".join(notes),
                                   icon="warning" if older else "question", default="no" if older else "yes",
                                   parent=self.app)

    def install_program(self):
        """Install or update to the newest version, through the folder."""
        program, folder, computer = self.program_table.selected(), self.folder, programs.this_computer()
        release = self.releases.get(program)
        if not release:
            return
        here = self.installed.get(program)
        if program == "pi" and here and here.version:
            self._update_pi(release.version)
            return
        copy = self.copies.get((program, computer))
        there = copy and copy.complete and copy.version == release.version
        if not self._confirm_install(program, release.version, "It is already in the offline folder." if there else
                                     "This downloads " + (PI_SIZE if program == "pi"
                                                          else f"{release.size(computer) / 1e6:,.0f} MB")
                                     + f" to {folder}. The download stays there until you delete it."):
            return

        def job(progress):
            if not there:
                programs.download(program, computer, folder, release, progress, self.stop_event.is_set)
            self._run_setup(program, programs.saved(folder)[program, computer], progress)
        self._start_setup(program, job, release.version)

    def _update_pi(self, version):
        """Pi updates itself, because only it knows how it was installed."""
        if self._ready() and messagebox.askyesno(
                "Update Pi", f"Update Pi to {version}?\n\nClose Pi first if it is open.", parent=self.app):
            self._start_setup("pi", lambda progress: programs.update_pi(progress, self.stop_event.is_set), version)

    def install_saved_program(self):
        program = self.program_table.selected()
        copy, here = self.copies.get((program, self.target.get())), self.installed.get(program)
        if copy and self._confirm_install(program, copy.version, "It comes from the offline folder.",
                                          bool(here) and too_old(copy.version, here.version)):
            self._start_setup(program, lambda progress: self._run_setup(program, copy, progress), copy.version)

    def _start_setup(self, program, job, version):
        self.remark = ""
        self._busy(True)
        title = programs.PROGRAMS[program]
        self._work(title, "install", "Downloading", lambda: f"Installed {title} {version}. {self.remark}".strip(), job)

    def _run_setup(self, program, copy, progress):
        """Runs in the background."""
        self.remark = programs.install(program, copy, progress, self.stop_event.is_set)
        if program == "ollama" and tuning.is_local(self.app.host):
            progress("starting", 0, 0)
            programs.wait_until_ready(self.app.host)
        self.app.call(self._program_changed)

    def _program_changed(self):
        self.app.load_server_settings()  # Ollama may have become a service
        self.look_for_programs()

    def delete_program(self):
        program, computer = self.program_table.selected(), self.target.get()
        copy = self.copies.get((program, computer))
        if copy and not self.pulling:
            what = f"{programs.PROGRAMS[program]} for {computer}"
            if self._confirm_delete(f"{what} ({copy.size / 1e6:,.0f} MB)", "Installed programs are not changed."):
                self._delete(what, lambda folder: programs.delete_saved(folder, program, computer))

    # ---- install and download ----

    def _ready(self):
        if self.app.running:
            self.app.notify("Wait for the test to finish: this would slow it down.", "warn")
        elif self.app.pi_page.working:
            self.app.notify("Wait for the Pi page to finish.", "warn")
            return False
        return not self.pulling and not self.app.running

    def _is_installed(self, name):
        return full_name(name).lower() in {m.name.lower() for m in self.app.models}

    def install(self):
        self._get(to_folder=False)

    def download(self):
        self._get(to_folder=True)

    def _get(self, to_folder):
        app, name = self.app, self.name_var.get().strip()
        name = name.removeprefix("ollama pull ").removeprefix("ollama run ").strip()
        if not self._ready():
            return
        problem = None
        if not MODEL_NAME.fullmatch(name):
            problem = "Pick a model in the list, or type a name such as qwen3.5:4b."
        elif not to_folder and self._is_installed(name):
            problem = f"{name} is already installed."
        elif to_folder and any(m.complete and m.name.lower() == full_name(name).lower()
                               for m in self.offline):
            problem = f"{name} is already in the folder."
        if problem:
            app.notify(problem, "warn")
            return
        self._busy(True)
        self.info.configure(text=f"Checking the size of {name}…")

        def work():
            try:
                size = download_size(name)
                app.call(lambda: self._confirm(name, size, to_folder))
            except Exception as e:
                error = str(e)
                app.call(lambda: self._finished(error, "error"))
        threading.Thread(target=work, daemon=True).start()

    def _confirm(self, name, size, to_folder):
        app, icon = self.app, "question"
        if size is None:
            question, icon = f"Could not find out how big {name} is. Try anyway?", "warning"
        elif to_folder:
            question = f"{name}: {size / 1e9:.1f} GB.\n\nDownload it to {self.folder}?"
        else:
            fits, note = (tuning.fit_note(size, app.hardware) if tuning.is_local(app.host)
                          else (True, f"{size / 1e9:.1f} GB."))
            question = f"{name}: {note}\n\nDownload and install it{'' if fits else ' anyway'}?"
            icon = "question" if fits else "warning"
        if not messagebox.askyesno("Download model" if to_folder else "Install model", question,
                                   icon=icon, parent=app,
                                   default="yes" if icon == "question" else "no"):
            self._finished("Nothing downloaded.", "info")
            return
        host, folder = app.host, self.folder
        if to_folder:
            self._work(name, "download", "Downloading", f"Saved {name} in {folder}.",
                       lambda progress: download_model(name, folder, progress,
                                                       self.stop_event.is_set))
        else:
            self._work(name, "install", "Downloading", f"Installed {name}.",
                       lambda progress: pull_model(host, name, progress, self.stop_event.is_set))

    def _work(self, name, verb, doing, success, job):
        """Run job(progress) in the background and report how it went."""
        app = self.app
        app.notify(f"{doing} {name}…")

        def progress(status, done, total):
            app.call(lambda: self._progress(name, doing, status, done, total))

        def work():
            try:
                job(progress)
                app.call(lambda: self._finished(success() if callable(success) else success, "ok",
                                                refresh=verb == "install"))
            except Cancelled:
                app.call(lambda: self._finished(
                    f"Stopped. Starting {name} again continues where it left off.", "warn"))
            except Exception as e:
                error = f"Could not {verb} {name}. {e}"
                app.call(lambda: self._finished(error, "error"))
        threading.Thread(target=work, daemon=True).start()

    def _progress(self, name, doing, status, done, total):
        if total and status.startswith(("pulling", "checking")):
            self.progress.configure(value=done / total)
            text = (f"{'Checking' if status == 'checking' else doing} {name}: "
                    f"{done / 1e9:.2f} of {total / 1e9:.2f} GB")
        else:
            text = f"{name}: {status}"
        self.info.configure(text=text)

    def _finished(self, message, kind, refresh=False):
        self._busy(False)
        self.info.configure(text=message)
        if kind == "ok":
            self.name_var.set("")
        if refresh:
            self.app.refresh_models(message)
        else:
            self._draw()
            self.app.notify(message, kind)

    def _busy(self, on):
        self.pulling = on
        self.stop_event.clear()
        self.progress.configure(value=0)
        for button in (self.install_btn, self.download_btn):
            button.configure(state="disabled" if on else "normal")
        self._draw_buttons()
        self._draw_program_buttons()
        self.stop_btn.configure(state="normal")
        if on:
            self.stop_btn.pack(side="left")
            self.progress.pack(fill="x", pady=(self.app.px(6), 0))
        else:
            self.stop_btn.pack_forget()
            self.progress.pack_forget()

    def add_to_pi(self):
        name = self.table.selected()
        if name:
            self.app.pi_page.add([name])

    # ---- remove ----

    def remove(self):
        app, name = self.app, self.table.selected()
        model = next((m for m in app.models if m.name == name), None)
        if not model:
            return
        if app.running:
            app.notify("Wait for the test to finish before removing a model.", "warn")
            return
        if not messagebox.askyesno(
                "Remove model", f"Remove {name} ({model.size_bytes / 1e9:.1f} GB) from Ollama?\n\n"
                "Using it again means downloading it again. If you made it yourself, it can't "
                "be downloaded. Your saved results are kept.",
                icon="warning", default="no", parent=app):
            return
        host = app.host

        def work():
            try:
                delete_model(host, name)
                app.call(lambda: app.refresh_models(f"Removed {name}."))
            except (OllamaError, OSError) as e:
                error = f"Could not remove {name}. {e}"
                app.call(lambda: app.notify(error, "error"))
        threading.Thread(target=work, daemon=True).start()
