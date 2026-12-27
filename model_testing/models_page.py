"""Models page of the desktop app: install and remove Ollama models."""
from __future__ import annotations

import threading
import webbrowser
from tkinter import messagebox, ttk
import tkinter as tk

from . import tuning, ui
from .metrics import fmt_size_gb
from .ollama_client import (
    Cancelled, delete_model, download_size, full_name, MODEL_NAME, OllamaError, pull_model)

LIBRARY = "https://ollama.com/library"


class ModelsPage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.pulling = False
        self.stop_event = threading.Event()
        px = app.px

        get = ui.card(self, "Install a model", px)
        get.outer.pack(fill="x", pady=(0, px(10)))
        row = ttk.Frame(get, style="Plain.TFrame")
        row.pack(fill="x")
        self.name_var = tk.StringVar()
        entry = ttk.Entry(row, textvariable=self.name_var, width=34)
        entry.pack(side="left")
        entry.bind("<Return>", lambda _e: self.install())
        self.install_btn = ttk.Button(row, text="Install", style="Accent.TButton",
                                      command=self.install)
        self.install_btn.pack(side="left", padx=px(8))
        self.stop_btn = ttk.Button(row, text="Stop", style="Danger.TButton", state="disabled",
                                   command=self.stop_event.set)
        self.stop_btn.pack(side="left")
        ttk.Button(row, text="Browse models online",
                   command=lambda: webbrowser.open(LIBRARY)).pack(side="right")
        self.info = ttk.Label(get, style="Muted.TLabel", wraplength=px(1000),
                              text="Type a name as shown on ollama.com, for example qwen3.5:4b. "
                                   "Its size is checked first.")
        self.info.pack(anchor="w", pady=(px(8), px(4)))
        self.progress = ttk.Progressbar(get, maximum=1.0)
        self.progress.pack(fill="x")

        installed = ui.card(self, px=px)
        installed.outer.pack(fill="both", expand=True)
        top = ttk.Frame(installed, style="Plain.TFrame")
        top.pack(fill="x", pady=(0, px(6)))
        self.title = ttk.Label(top, text="Installed", style="Head.TLabel")
        self.title.pack(side="left")
        self.remove_btn = ttk.Button(top, text="Remove…", style="Danger.TButton",
                                     command=self.remove)
        self.remove_btn.pack(side="right")
        self.table = ui.Table(installed, [
            ("name", "Model", 240, "w", True), ("size", "Size (GB)", 85, "e", False),
            ("params", "Params", 80, "e", False), ("quant", "Quantization", 120, "w", False),
            ("fit", "On this computer", 480, "w", True)], px, height=8)
        self.table.pack(fill="both", expand=True)

    def refresh(self):
        app = self.app
        local = tuning.is_local(app.host)
        rows = []
        for m in app.models:
            ok, note = tuning.fit_note(m.size_bytes, app.hardware)
            rows.append({"id": m.name, "tags": () if ok or not local else ("error",),
                         "sort": {"size": m.size_bytes},
                         "cells": {"name": m.name, "size": fmt_size_gb(m.size_bytes),
                                   "params": m.parameter_size or "—",
                                   "quant": m.quantization or "—",
                                   "fit": note.split(" GB", 1)[1].lstrip(". ").replace("is too", "Too")
                                   if local else "Ollama is on another computer"}})
        self.table.set_rows(rows)
        total = sum(m.size_bytes for m in app.models)
        self.title.configure(text=f"Installed: {len(app.models)} models, {total / 1e9:.0f} GB")
        self.remove_btn.configure(state="normal" if rows else "disabled")

    # ---- install ----

    def install(self):
        app, name = self.app, self.name_var.get().strip()
        name = name.removeprefix("ollama pull ").removeprefix("ollama run ").strip()
        if self.pulling:
            return
        if app.running:
            app.notify("Wait for the test to finish: a download would slow it down.", "warn")
            return
        if not MODEL_NAME.fullmatch(name):
            app.notify("Type a model name such as qwen3.5:4b.", "warn")
            return
        if full_name(name).lower() in {m.name.lower() for m in app.models}:
            app.notify(f"{name} is already installed.", "warn")
            return
        self._busy(True)
        self.info.configure(text=f"Checking the size of {name}…")

        def work():
            try:
                size = download_size(name)
                app.call(lambda: self._confirm(name, size))
            except Exception as e:
                error = str(e)
                app.call(lambda: self._finished(error, "error"))
        threading.Thread(target=work, daemon=True).start()

    def _confirm(self, name, size):
        app = self.app
        if size is None:
            question = f"Could not find out how big {name} is. Download it anyway?"
            icon = "warning"
        else:
            fits, note = (tuning.fit_note(size, app.hardware) if tuning.is_local(app.host)
                          else (True, f"{size / 1e9:.1f} GB."))
            question = f"{name}: {note}\n\nDownload it{'' if fits else ' anyway'}?"
            icon = "question" if fits else "warning"
        if not messagebox.askyesno("Install model", question, icon=icon, parent=app,
                                   default="yes" if icon == "question" else "no"):
            self._finished("Not installed.", "info")
            return
        host = app.host

        def progress(status, done, total):
            app.call(lambda: self._progress(name, status, done, total))

        def work():
            try:
                pull_model(host, name, progress, self.stop_event.is_set)
                app.call(lambda: self._finished(f"Installed {name}.", "ok", refresh=True))
            except Cancelled:
                app.call(lambda: self._finished(
                    f"Stopped. Installing {name} again continues where it left off.", "warn"))
            except Exception as e:
                error = f"Could not install {name}. {e}"
                app.call(lambda: self._finished(error, "error"))
        threading.Thread(target=work, daemon=True).start()

    def _progress(self, name, status, done, total):
        if total and status.startswith("pulling"):
            self.progress.configure(value=done / total)
            text = f"Downloading {name}: {done / 1e9:.2f} of {total / 1e9:.2f} GB"
        else:
            text = f"{name}: {status}"
        self.info.configure(text=text)

    def _finished(self, message, kind, refresh=False):
        self._busy(False)
        self.info.configure(text=message)
        if refresh:
            self.name_var.set("")
            self.app.refresh_models(message)
        else:
            self.app.notify(message, kind)

    def _busy(self, on):
        self.pulling = on
        self.stop_event.clear()
        self.progress.configure(value=0)
        self.install_btn.configure(state="disabled" if on else "normal")
        self.stop_btn.configure(state="normal" if on else "disabled")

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
