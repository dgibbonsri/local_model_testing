"""Models page of the desktop app: recommended models, installing, and offline copies."""
from __future__ import annotations

import json
import os
import threading
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from tkinter import filedialog, messagebox, ttk
import tkinter as tk

from . import catalog, tuning, ui
from .download_page import DownloadPage
from .metrics import fmt_params, fmt_size_gb, params_billions
from .offline import delete_saved_model, download_model, install_model, list_folder
from .ollama_client import (
    delete_model, download_size, full_name, MODEL_NAME, OllamaError, pull_model,
    server_version, too_old)

LIBRARY = "https://ollama.com/library"
THIS_COMPUTER, ALL_MODELS = "This computer", "All models"
VIEWS = (("recommended", "Recommended"), ("installed", "Installed"), ("folder", "Downloaded"))


class ModelsPage(DownloadPage):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.version = ""         # of the Ollama server
        self.settings = self._load_settings()
        self.folder = str(self.settings.get("offline_folder") or app.offline_dir)
        self.hide_chinese = self.settings.get("hide_chinese") is True
        self.offline = []         # models in the offline folder
        self.filled = None        # last name taken from a list
        px = app.px

        get = ui.card(self, "Get a model", px)
        get.outer.pack(fill="x", pady=(0, px(10)))
        row = ttk.Frame(get, style="Plain.TFrame")
        row.pack(fill="x")
        self.name_var = tk.StringVar()
        self.ticked_var = tk.StringVar()  # shown instead of a name while models are ticked
        self.entry = entry = ttk.Entry(row, textvariable=self.name_var, width=30)
        entry.pack(side="left")
        entry.bind("<Return>", lambda _e: self.install())
        ui.tip(entry, "Name of a model on ollama.com, for example qwen3:8b. Selecting one in the list fills it in.")
        self.install_btn = ttk.Button(row, text="Install", style="Accent.TButton",
                                      command=self.install)
        self.install_btn.pack(side="left", padx=(px(8), 0))
        self.download_btn = ttk.Button(row, text="Download", command=self.download)
        self.download_btn.pack(side="left", padx=px(8))
        self.stop_btn = ttk.Button(row, text="Stop", style="Danger.TButton", command=self.stop_event.set)
        ttk.Button(row, text="Browse models online",
                   command=lambda: webbrowser.open(LIBRARY)).pack(side="left", padx=(0, px(8)))
        self.info = ttk.Label(get, style="Muted.TLabel", justify="left",
                              text="Pick a model below, tick several, or type a name from ollama.com. Install "
                                   "makes it ready to use here; Download saves a copy for computers without internet.")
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
        self.tools = ttk.Frame(lists, style="Plain.TFrame")  # what can be done in the chosen list
        self.tools.pack(fill="x", pady=(0, px(6)))
        self.installed_buttons = ttk.Frame(self.tools, style="Plain.TFrame")
        self.remove_btn = ttk.Button(self.installed_buttons, text="Remove…", style="Danger.TButton",
                                     command=self.remove)
        self.pi_btn = ttk.Button(self.installed_buttons, text="Add to Pi", command=self.add_to_pi)
        self.filters = ttk.Frame(self.tools, style="Plain.TFrame")
        ttk.Label(self.filters, text="For", style="Muted.TLabel").pack(side="left")
        self.computer = ttk.Combobox(self.filters, state="readonly", width=28,
                                     values=[THIS_COMPUTER, *catalog.COMPUTERS, ALL_MODELS])
        saved = self.settings.get("list_for")
        self.computer.set(saved if saved in self.computer["values"] else THIS_COMPUTER)
        self.computer.bind("<<ComboboxSelected>>", lambda _e: self._pick_computer())
        ui.tip(self.computer, "Lists models that suit this kind of computer, for example one you prepare a USB stick for.")
        self.computer.pack(side="left", padx=px(8))
        self.hide_btn = ttk.Button(self.filters, command=self.toggle_chinese)
        self.hide_btn.pack(side="left")
        self.folder_buttons = ttk.Frame(self.tools, style="Plain.TFrame")
        self.install_folder_btn = ttk.Button(self.folder_buttons, text="Install downloaded",
                                             style="Accent.TButton", command=self.install_offline)
        self.folder_btn = ttk.Button(self.folder_buttons, text="Change folder…",
                                     command=self.choose_folder)
        self.delete_btn = ttk.Button(self.folder_buttons, text="Delete…", style="Danger.TButton",
                                     command=self.delete_offline)
        self.caption = ttk.Label(lists, style="Muted.TLabel", justify="left")
        ui.wrap(self.caption, lists)
        self.caption.pack(anchor="w", pady=(0, px(6)))
        self.captions = dict.fromkeys(self.nav, "")

        self.picks = ui.Table(lists, [
            ("name", "Model", 160, "w", False), ("good", "Good for", 125, "w", False), ("can", "Can do", 170, "w", False),
            ("size", "Size (GB)", 70, "e", False), ("params", "Size (b)", 60, "e", False),
            ("speed", "Expected speed", 170, "w", False),
            ("status", "Status", 115, "w", False), ("country", "Country", 95, "w", False),
            ("released", "Released", 85, "w", True)],
            px, height=8, on_select=self._pick, drop=("can",), snug=("name", "good", "can", "speed", "status", "country"), many=True)
        self.details = ttk.Label(lists, style="Muted.TLabel", justify="left")
        ui.wrap(self.details, lists)
        self.table = ui.Table(lists, [
            ("name", "Model", 170, "w", False), ("good", "Good for", 125, "w", False), ("can", "Can do", 200, "w", False),
            ("size", "Size (GB)", 75, "e", False), ("params", "Size (b)", 60, "e", False),
            ("speed", "Tokens/sec", 90, "e", False), ("quant", "Quantization", 100, "w", False),
            ("fit", "On this computer", 230, "w", True)], px, height=8, on_select=self._draw_buttons,
            drop=("quant", "params"), snug=("name", "good", "can", "fit"), many=True)
        self.folder_table = ui.Table(lists, [
            ("name", "Model", 170, "w", False), ("good", "Good for", 125, "w", False), ("can", "Can do", 200, "w", False),
            ("size", "Size (GB)", 75, "e", False), ("params", "Size (b)", 60, "e", False),
            ("status", "Status", 130, "w", False),
            ("fit", "On this computer", 210, "w", True)],
            px, height=8, on_select=lambda: (self._fill_name(self.folder_table), self._draw_buttons()),
            drop=("params", "can"), snug=("name", "good", "can", "status", "fit"), many=True)
        self.tables = {"recommended": self.picks, "installed": self.table,
                       "folder": self.folder_table}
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
        if key == "recommended":
            self.filters.pack(side="left")
            self.details.pack(side="bottom", anchor="w", pady=(px(8), 0))
        elif key == "installed":
            self.installed_buttons.pack(side="left")
        elif key == "folder":
            self.folder_buttons.pack(side="left")
            self._draw()  # the folder may have changed, for example a USB stick was plugged in
        self.caption.configure(text=self.captions[key])
        self.tables[key].pack(fill="both", expand=True)
        self._draw_get()

    def _pick(self):
        self._fill_name(self.picks)
        pick = next((p for p in catalog.MODELS if p.name == self.picks.selected()), None)
        self.details.configure(text=pick.details() if pick else "Pick a model to see more about it.")
        self._draw_get()

    def _draw_get(self):
        """Install and Download are for the ticked models of the recommended list, or else for the typed name."""
        if not hasattr(self, "tables"):
            return
        ticked = self.picks.ticked() if self.view == "recommended" else []
        self.ticked_var.set(f"{len(ticked)} model{'' if len(ticked) == 1 else 's'} ticked")
        self.entry.configure(textvariable=self.ticked_var if ticked else self.name_var,
                             state="disabled" if ticked else "normal")
        for button, label, have in ((self.install_btn, "Install", self._is_installed),
                                    (self.download_btn, "Download", self._is_downloaded)):
            wanted = [name for name in ticked if not have(name)]
            ui.count(button, label, len(wanted))
            button.configure(state="disabled" if self.pulling or ticked and not wanted else "normal")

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

    def _draw(self):
        app = self.app
        local = tuning.is_local(app.host)
        installed = {m.name.lower() for m in app.models}
        self.offline = list_folder(self.folder)
        in_folder = {m.name.lower() for m in self.offline if m.complete}
        speeds = {m.name: app.speed_of(m.name) for m in app.models if app.speed_of(m.name)}

        def status(name, requires):
            notes = [text for there, text in (
                (name.lower() in installed, "Installed"), (name.lower() in in_folder, "Downloaded")) if there]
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
            "suit it, but can be downloaded for another." if choice == ALL_MODELS else
            f"The best {len(listed)} models{hidden} for a computer with a {hardware.gpu_name} and "
            f"{hardware.ram_bytes / 2**30:.0f} GB of memory. Speeds are estimates." if elsewhere else
            f"The best {len(listed)} models{hidden} for this computer. {hardware.describe()}")

        self.table.set_rows({
            "id": m.name, "tags": () if tuning.fit_note(m.size_bytes, app.hardware)[0] or not local
            else ("error",), "sort": {"size": m.size_bytes, "params": params_billions(m.parameter_size),
                                       "speed": speeds.get(m.name)},
            "cells": {"name": m.name, "size": fmt_size_gb(m.size_bytes),
                      "speed": f"{speeds[m.name]:.1f}" if m.name in speeds else "—",
                      "params": fmt_params(m.parameter_size), "quant": m.quantization or "—",
                      "good": catalog.good_for(m.name, app.models), "can": catalog.can_do(m.name, m.capabilities),
                      "fit": self._fit(m.size_bytes)}} for m in app.models)
        total = sum(m.size_bytes for m in app.models)
        self.captions["installed"] = (f"{len(app.models)} models, {total / 1e9:.0f} GB. Tokens/sec is what "
                                      "auto-tune measured with the best settings.")

        self.folder_table.set_rows({
            "id": m.name, "tags": () if m.complete else ("error",),
            "sort": {"size": m.size_bytes, "params": params_billions(m.params)},
            "cells": {"name": m.name, "size": fmt_size_gb(m.size_bytes), "params": fmt_params(m.params),
                      "status": (status(m.name, m.requires).replace(", Downloaded", "").replace(
                          "Downloaded", "Ready to install") if m.complete else "Files are missing"),
                      "good": catalog.good_for(m.name), "can": catalog.can_do(m.name),
                      "fit": self._fit(m.size_bytes)}} for m in self.offline)
        self.captions["folder"] = f"{self.folder}   ·   " + (
            f"{len(self.offline)} model{'' if len(self.offline) == 1 else 's'}. Copy the whole folder "
            "to the other computer, then choose it there." if self.offline
            else "No models here yet. Pick one under Recommended and press Download, or choose a folder that has some.")
        self._draw_buttons()
        self.caption.configure(text=self.captions[self.view])

    def _draw_buttons(self):
        """Show what can be done with the selected model."""
        if not hasattr(self, "captions") or not hasattr(self, "folder_table"):
            return
        gap = self.app.px(8)
        ticks = len(self.table.ticked())
        ui.count(self.pi_btn, "Add to Pi", ticks)
        ui.count(self.remove_btn, "Remove…", ticks)
        ui.show_buttons([self.pi_btn, self.remove_btn], {self.remove_btn, self.pi_btn} if self.table.selected()
                        else (), side="left", padx=(0, gap))
        models, ticks = self._chosen_downloads(), bool(self.folder_table.ticked())
        ready = [m for m in models if m.complete and not self._is_installed(m.name)]
        ui.count(self.install_folder_btn, "Install downloaded", ticks and len(ready))
        ui.count(self.delete_btn, "Delete…", ticks and len(models))
        wanted = {self.folder_btn}
        if models:
            wanted.add(self.delete_btn)
        if ready:
            wanted.add(self.install_folder_btn)
        buttons = [self.install_folder_btn, self.delete_btn, self.folder_btn]
        ui.show_buttons(buttons, wanted, side="left", padx=(0, gap))
        for button in buttons:
            button.configure(state="disabled" if self.pulling else "normal")

    def _chosen_downloads(self):
        names = self.folder_table.chosen()
        return [m for m in self.offline if m.name in names]

    def _fit(self, size):
        if not tuning.is_local(self.app.host):
            return "Ollama is on another computer"
        return tuning.fit_label(size, self.app.hardware)

    def _table(self):
        return self.tables[self.view]

    def _busy(self, on):
        super()._busy(on)
        self._draw_get()

    def _finished(self, message, kind, refresh=False):
        if kind == "ok":
            self.name_var.set("")
        super()._finished(message, kind, refresh)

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
            tuning._write_json(self.app.settings_path, self.settings)
        except OSError as e:
            self.app.notify(f"Used now, but could not be remembered. {e}", "warn")

    def choose_folder(self):
        if self.app.downloading():
            return
        start = self.folder if os.path.isdir(self.folder) else os.path.expanduser("~")
        chosen = filedialog.askdirectory(parent=self.app, initialdir=start,
                                         title="Folder for downloads")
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
        app, chosen = self.app, self._chosen_downloads()
        if not chosen or not self._ready():
            return

        def problem(model):
            name = model.name
            return ("Installing from a folder needs Ollama on this computer." if not tuning.is_local(app.host) else
                    f"Some files of {name} are missing. Copy the whole folder again, or download it again."
                    if not model.complete else
                    f"{name} is already installed." if self._is_installed(name) else
                    f"{name} needs Ollama {model.requires} or newer; this computer has {self.version}."
                    if too_old(self.version, model.requires) else "")
        models = [m for m in chosen if not problem(m)]
        if not models:
            app.notify(problem(chosen[0]), "warn")
            return
        notes = [problem(m) for m in chosen if problem(m) and not self._is_installed(m.name)]
        for m in models:
            fits, note = tuning.fit_note(m.size_bytes, app.hardware)
            if not fits:
                notes.append(f"{m.name}: {note}")
        if notes and not messagebox.askyesno(
                "Install downloaded", ui.lines(notes) + "\n\nInstall " + (
                    f"{models[0].name} anyway?" if len(models) == 1 else f"these anyway?\n\n{ui.lines([m.name for m in models])}"),
                icon="warning", default="no", parent=app):
            return
        host, folder = app.host, self.folder
        self._busy(True)
        self._batch([(m.name, lambda progress, name=m.name: install_model(
            host, name, folder, progress, self.stop_event.is_set)) for m in models], "models", "install", "Installing",
            f"Installed the downloaded {models[0].name}." if len(models) == 1
            else f"Installed {len(models)} downloaded models.")

    def delete_offline(self):
        models = self._chosen_downloads()
        if not models or not self._ready():
            return
        what = models[0].name if len(models) == 1 else f"{len(models)} models"
        names = [m.name for m in models]
        if self._confirm_delete(f"{what} ({sum(m.size_bytes for m in models) / 1e9:.1f} GB)",
                                ("" if len(models) == 1 else ui.lines(names) + "\n\n")
                                + "Models installed in Ollama are not changed."):
            self._delete(what, lambda folder: sum(delete_saved_model(folder, name) for name in names))

    # ---- install and download ----

    def _is_installed(self, name):
        return full_name(name).lower() in {m.name.lower() for m in self.app.models}

    def install(self):
        self._get(to_folder=False)

    def download(self):
        self._get(to_folder=True)

    def _is_downloaded(self, name):
        return any(m.complete and m.name.lower() == full_name(name).lower() for m in self.offline)

    def _get(self, to_folder):
        app, have = self.app, self._is_downloaded if to_folder else self._is_installed
        ticked = self.picks.ticked() if self.view == "recommended" else []
        typed = self.name_var.get().strip().removeprefix("ollama pull ").removeprefix("ollama run ").strip()
        names = [name for name in ticked if not have(name)] if ticked else [typed]
        if not names or not self._ready():
            return
        problem = None
        if not MODEL_NAME.fullmatch(names[0]):
            problem = "Pick a model in the list, or type a name such as qwen3.5:4b."
        elif have(names[0]):
            problem = f"{names[0]} is already {'downloaded' if to_folder else 'installed'}."
        if problem:
            app.notify(problem, "warn")
            return
        self._busy(True)
        self.info.configure(text=f"Checking the size of {names[0] if len(names) == 1 else f'{len(names)} models'}…")

        def work():
            try:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    sizes = dict(zip(names, pool.map(download_size, names)))
                app.call(lambda: self._confirm(sizes, to_folder))
            except Exception as e:
                error = str(e)
                app.call(lambda: self._finished(error, "error"))
        threading.Thread(target=work, daemon=True).start()

    def _confirm(self, sizes, to_folder):
        """sizes: model -> bytes to download, or None if that is not known."""
        app, icon, names = self.app, "question", list(sizes)
        name, size = names[0], sizes[names[0]]
        local = tuning.is_local(app.host)
        if len(names) > 1:
            lines = []
            for name, size in sizes.items():
                fits = to_folder or not local or size is None or tuning.fit_note(size, app.hardware)[0]
                if size is None or not fits:
                    icon = "warning"
                lines.append(f"{name}: " + ("size not known" if size is None else f"{size / 1e9:.1f} GB")
                             + ("" if fits else ", too big for this computer"))
            question = (f"{ui.lines(lines, 26)}\n\nTogether {sum(filter(None, sizes.values())) / 1e9:.1f} GB. "
                        + (f"Download them to {self.folder}?" if to_folder else "Download and install them?"))
        elif size is None:
            question, icon = f"Could not find out how big {name} is. Try anyway?", "warning"
        elif to_folder:
            question = f"{name}: {size / 1e9:.1f} GB.\n\nDownload it to {self.folder}?"
        else:
            fits, note = tuning.fit_note(size, app.hardware) if local else (True, f"{size / 1e9:.1f} GB.")
            question = f"{name}: {note}\n\nDownload and install it{'' if fits else ' anyway'}?"
            icon = "question" if fits else "warning"
        what = "model" if len(names) == 1 else f"{len(names)} models"
        if not messagebox.askyesno(f"{'Download' if to_folder else 'Install'} {what}", question,
                                   icon=icon, parent=app,
                                   default="yes" if icon == "question" else "no"):
            self._finished("Nothing downloaded.", "info")
            return
        host, folder, stopped = app.host, self.folder, self.stop_event.is_set
        what = names[0] if len(names) == 1 else what
        if to_folder:
            self._batch([(n, lambda progress, n=n: download_model(n, folder, progress, stopped)) for n in names],
                        "models", "download", "Downloading", f"Downloaded {what} to {folder}.")
        else:
            self._batch([(n, lambda progress, n=n: pull_model(host, n, progress, stopped)) for n in names],
                        "models", "install", "Downloading", f"Installed {what}.")

    def add_to_pi(self):
        self.app.pi_page.add(self.table.chosen())

    # ---- remove ----

    def remove(self):
        app, chosen = self.app, self.table.chosen()
        models = [m for m in app.models if m.name in chosen]
        if not models:
            return
        if app.running:
            app.notify("Wait for the test to finish before removing a model.", "warn")
            return
        names, one = [m.name for m in models], len(models) == 1
        what, them = (names[0], "it") if one else (f"{len(names)} models", "them")
        if not messagebox.askyesno(
                "Remove model" if one else f"Remove {what}",
                f"Remove {what} ({sum(m.size_bytes for m in models) / 1e9:.1f} GB) from Ollama?\n\n"
                + ("" if one else ui.lines(names) + "\n\n")
                + f"Using {them} again means downloading {them} again. If you made {'it' if one else 'one'} yourself, it can't "
                "be downloaded. Your saved results are kept.",
                icon="warning", default="no", parent=app):
            return
        host = app.host

        def work():
            failed = []
            for name in names:
                try:
                    delete_model(host, name)
                except (OllamaError, OSError) as e:
                    failed.append(f"Could not remove {name}. {e}")
            if len(failed) == len(names):
                app.call(lambda: app.notify(" ".join(failed), "error"))
            else:
                app.call(lambda: app.refresh_models(" ".join(failed) or f"Removed {what}."))
        threading.Thread(target=work, daemon=True).start()
