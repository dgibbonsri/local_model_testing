"""Auto-tune window of the desktop app."""
from __future__ import annotations

import threading
import time
import tkinter as tk
from tkinter import ttk

from . import tuning, ui
from .autotune import autotune
from .ollama_client import Cancelled


class AutoTuneDialog(tk.Toplevel):
    def __init__(self, app, model):
        super().__init__(app)
        self.app, self.model = app, model
        self.current = dict(app.tuning.get(model.name) or {})
        self.picked = None  # settings of the selected row, if they worked
        self.busy = False
        self.stop_event = threading.Event()
        px = app.px
        self.title(f"Auto-tune {model.name}")
        self.configure(background=ui.BG)
        self.geometry(f"{px(820)}x{px(470)}")
        self.minsize(px(700), px(380))
        self.transient(app)
        self.protocol("WM_DELETE_WINDOW", self.close)

        box = ui.card(self, f"Find the fastest settings for {model.name}", px)
        box.outer.pack(fill="both", expand=True, padx=px(12), pady=px(12))
        ttk.Label(box, style="Muted.TLabel", wraplength=px(760),
                  text="Tries up to about 10 combinations of GPU, CPU threads and context, with "
                       "real prompts. Fast models take a few minutes, big ones 10 or more. "
                       "Avoid other heavy work meanwhile. The best result becomes the recommendation; "
                       "your own settings change only if you save. Results are kept for next time.").pack(anchor="w")
        row = ttk.Frame(box, style="Plain.TFrame")
        row.pack(fill="x", pady=px(8))
        ttk.Label(row, text="Context you need (tokens)", style="Card.TLabel").pack(side="left")
        self.context = tk.StringVar(value=str(self.current.get("num_ctx") or 8192))
        ttk.Entry(row, textvariable=self.context, width=9).pack(side="left", padx=px(8))
        ttk.Label(row, style="Muted.TLabel", font=app.fonts["small"],
                  text="Less is faster, but long chats and files get cut off.").pack(side="left")
        bottom = ttk.Frame(box, style="Plain.TFrame")
        bottom.pack(side="bottom", fill="x", pady=(px(8), 0))
        self.start_btn = ttk.Button(bottom, text="Start", style="Accent.TButton",
                                    command=self.start)
        self.stop_btn = ttk.Button(bottom, text="Stop", style="Danger.TButton", state="disabled",
                                   command=self.stop)
        self.save_btn = ttk.Button(bottom, text="Save selected settings", state="disabled",
                                   command=self.save)
        for btn in (self.start_btn, self.stop_btn, self.save_btn):
            btn.pack(side="left", padx=(0, px(6)))
        ttk.Button(bottom, text="Close", command=self.close).pack(side="right")
        self.message = ttk.Label(box, style="Card.TLabel", wraplength=px(760))
        self.message.pack(side="bottom", anchor="w", pady=(px(8), 0))
        self.table = ui.Table(box, [
            ("why", "Tried", 200, "w", True), ("settings", "Settings", 240, "w", True),
            ("speed", "Tok/s", 80, "e", False), ("gpu", "On GPU", 80, "e", False),
            ("note", "", 130, "w", False)], px, height=6, on_select=self._picked)
        self.table.pack(fill="both", expand=True)
        self.rows = []
        self._show_last()

    def _show_last(self):
        """Fill the table with the saved results of the last auto-tune."""
        last = self.app.measured.get(self.model.name)
        if not last or not last["trials"]:
            return
        for trial in last["trials"]:
            self._trial(trial)
        self._mark(last["options"])
        self.start_btn.configure(text="Start again")
        rec = self.app.recommended.get(self.model.name)
        text = f"Results from {tuning.fmt_day(last['when'])}."
        if not rec or rec.speed is None:
            self._say(text + " The model, hardware or free GPU memory has changed since, "
                      "so run it again.", ui.WARN)
        else:
            self._say(text, ui.MUTED)

    def _mark(self, options):
        for row in self.rows:
            if row["options"] == options:
                row["tags"] = ("best",)
                row["cells"]["note"] = "best choice"
                self.table.set_rows(self.rows)
                self.table.select(row["id"])

    def _picked(self):
        """Any setting that worked can be saved, not only the best."""
        row = next((r for r in self.rows if r["id"] == self.table.selected()), None)
        self.picked = row["options"] if row and row["sort"]["speed"] else None
        usable = not self.busy and self.picked is not None and self.picked != self.current
        self.save_btn.configure(state="normal" if usable else "disabled")

    def start(self):
        app = self.app
        problem = app.busy_reason()
        if problem:
            self.message.configure(text=problem, foreground=ui.WARN)
            return
        try:
            context = tuning.clean({"num_ctx": self.context.get()}).get("num_ctx")
            if not context:
                raise ValueError("Enter the context you need, for example 8192.")
        except ValueError as e:
            self.message.configure(text=str(e), foreground=ui.ERR)
            return
        self.busy = True
        self.stop_event.clear()
        app.set_running(True)
        self.start_btn.configure(state="disabled")
        self.save_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.rows, self.started = [], time.monotonic()
        self.table.set_rows([])
        host, model, hw, current = app.host, self.model, app.hardware, self.current

        def on_start(options, why):
            text = f"Trying {tuning.describe(options)}…"
            app.call(lambda: self._say(text, ui.MUTED))

        def work():
            try:
                result = autotune(host, model, hw, context, current, on_start=on_start,
                                  on_trial=lambda t: app.call(lambda: self._trial(t)),
                                  should_stop=self.stop_event.is_set)
                app.call(lambda: self._done(result, None))
            except Cancelled:
                app.call(lambda: self._done(None, "Stopped. Your settings are unchanged."))
            except Exception as e:
                error = f"Auto-tune failed. {e}"
                app.call(lambda: self._done(None, error))
        threading.Thread(target=work, daemon=True).start()

    def _say(self, text, color):
        if self.winfo_exists():
            self.message.configure(text=text, foreground=color)

    def _trial(self, trial):
        if not self.winfo_exists():
            return
        error = trial["error"]
        note = ("out of memory" if "out of memory" in error.lower() else "failed") if error else ""
        gpu = trial["gpu_percent"]
        self.rows.append({
            "id": str(len(self.rows)), "options": trial["options"], "tags": ("error",) if error else (),
            "sort": {"speed": trial["speed"], "gpu": gpu},
            "cells": {"why": trial["why"], "settings": tuning.describe(trial["options"]),
                      "speed": f"{trial['speed']:.1f}" if trial["speed"] else "—",
                      "gpu": f"{gpu:.0f}%" if gpu is not None else "—", "note": note}})
        self.table.set_rows(self.rows)
        self.table.select(self.rows[-1]["id"])

    def _done(self, result, problem):
        self.busy = False
        self.app.set_running(False)
        best = result and result["best"]
        if best:
            self.app.store_measurement(self.model, result)
        if not self.winfo_exists():
            return
        self.start_btn.configure(state="normal", text="Start again")
        self.stop_btn.configure(state="disabled")
        self._picked()
        if problem or not best:
            self._say(problem or "None of the settings worked. Try a smaller context.", ui.WARN)
            return
        self._mark(best["options"])
        seconds = time.monotonic() - self.started
        took = f"{seconds:.0f} s" if seconds < 90 else f"{seconds / 60:.0f} min"
        if best["options"] == self.current:
            self._say(f"Your current settings are already about as fast as any "
                      f"({best['speed']:.1f} tok/s).", ui.OK)
            return
        self._say(f"Best: {tuning.describe(best['options'])} at {best['speed']:.1f} tok/s "
                  f"(took {took}).", ui.OK)

    def stop(self):
        self.stop_event.set()
        self.stop_btn.configure(state="disabled")
        self._say("Stopping. If the model is still loading, this waits for it.", ui.WARN)

    def save(self):
        if self.picked is not None:
            self.app._store_tuning({self.model.name: self.picked},
                                   f"Saved auto-tuned settings for {self.model.name}.")
            self.current = dict(self.picked)
            self.save_btn.configure(state="disabled")
            self._say("Saved. Benchmarks now use these settings.", ui.OK)

    def close(self):
        self.stop_event.set()  # a running test stops; the worker then frees the app
        self.destroy()
