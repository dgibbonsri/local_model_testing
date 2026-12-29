"""Window of the desktop app that fills the context of models, to see whether they stay stable."""
from __future__ import annotations

import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from . import full_context, tuning, ui
from .metrics import fmt_duration
from .ollama_client import Cancelled, OllamaError, show_model

MINE, STORED = "My tuning settings", "Stored in Ollama (used by Pi)"


class FullContextDialog(tk.Toplevel):
    def __init__(self, app, selected=None):
        super().__init__(app)
        self.app, self.host, self.models = app, app.host, list(app.models)
        self.chosen = {selected} if selected else set()
        self.stored = {}   # model name -> settings stored in it, once Ollama has told
        self.status = {}   # model name -> (text, row tag) of this run
        self.busy = False
        self.stop_event = threading.Event()
        px = app.px
        self.title("Test full context")
        self.configure(background=ui.BG)
        ui.size_window(self, px, 940, 640, (840, 540))
        self.transient(app)
        self.protocol("WM_DELETE_WINDOW", self.close)
        box = ui.card(self, "Does it still work when the context is full?", px)
        box.outer.pack(fill="both", expand=True, padx=px(12), pady=px(12))
        about = ttk.Label(box, style="Muted.TLabel", justify="left", text=(
            "Fills almost the whole context with text, then asks for facts from its beginning, middle and end. Shows "
            "whether the model crashes, forgets or gets slow, which short prompts don't. Takes from under a minute to "
            "many minutes per model. Have your usual programs open, because they use memory too."))
        ui.wrap(about, box)
        about.pack(anchor="w")
        row = ttk.Frame(box, style="Plain.TFrame")
        row.pack(fill="x", pady=px(8))
        ttk.Label(row, text="Test with", style="Card.TLabel").pack(side="left")
        self.which = tk.StringVar(value=MINE)
        self.which_box = ttk.Combobox(row, textvariable=self.which, width=30, values=[
            MINE, STORED, *(str(size) for size in tuning.CONTEXTS)])
        self.which_box.pack(side="left", padx=px(8))
        self.which_box.bind("<<ComboboxSelected>>", lambda _e: self.which_box.selection_clear())
        ttk.Label(row, text="or choose or type a context size", style="Muted.TLabel",
                  font=app.fonts["small"]).pack(side="left")
        self.pick_buttons = [ttk.Button(row, text=text, command=lambda p=pick: self.pick(p())) for text, pick in (
            ("None", set), ("All", lambda: {m.name for m in self.models}))]

        bottom = ttk.Frame(box, style="Plain.TFrame")
        bottom.pack(side="bottom", fill="x", pady=(px(8), 0))
        ttk.Button(bottom, text="Close", command=self.close).pack(side="right")
        self.start_btn = ttk.Button(bottom, style="Accent.TButton", command=self.start)
        self.stop_btn = ttk.Button(bottom, text="Stop", style="Danger.TButton", command=self.stop)
        self.save_btn = ttk.Button(bottom, text="Save as my settings", command=self.save)
        self.message = ttk.Label(box, style="Card.TLabel", justify="left")
        ui.wrap(self.message, box)
        self.message.pack(side="bottom", anchor="w", pady=(px(8), 0))
        self.detail = ttk.Label(box, style="Muted.TLabel", justify="left")
        ui.wrap(self.detail, box)
        self.detail.pack(side="bottom", anchor="w", pady=(px(8), 0))
        self.table = ui.Table(box, [
            ("name", "Model", 165, "w", True), ("settings", "Settings", 200, "w", True),
            ("result", "Result", 270, "w", True), ("read", "Reading", 75, "e", False),
            ("speed", "Tok/s when full", 120, "e", False)], px, height=6, on_tick=self.toggle,
            on_select=self._selected, tick_box_only=True)
        self.table.pack(fill="both", expand=True)
        self.which.trace_add("write", lambda *_: self._draw())
        self._draw()
        if selected:
            self.table.select(selected)
        threading.Thread(target=self._ask_stored, daemon=True).start()

    def _ask_stored(self):
        found = {}
        for m in self.models:
            try:
                found[m.name] = full_context.stored_settings(show_model(self.host, m.name))
            except (OllamaError, ValueError, TypeError):
                continue
        self.app.call(lambda: (self.stored.update(found), self._draw()))

    def _settings_for(self, model) -> dict | None:
        """The settings to test a model with, or None if not known (yet). Raises ValueError."""
        which, own = self.which.get().strip(), self.app.tuning.get(model.name)
        if which == STORED or (which == MINE and not (own or {}).get("num_ctx")):
            stored = self.stored.get(model.name)
            return {**stored, **own} if stored and own and which == MINE else stored
        if which == MINE:
            return dict(own)
        size = tuning.clean({"num_ctx": which.replace(",", "")}).get("num_ctx")
        if not size:
            raise ValueError("Choose what to test with, or type a context size.")
        size = min(size, model.context_length or size)
        found = tuning.options_for(size, own, self.app.measured.get(model.name), self.app.hardware)
        return {key: value for key, value in found.items() if value is not None}

    def _result(self, model) -> dict | None:
        try:
            options = self._settings_for(model)
        except ValueError:
            return None
        return full_context.find(self.app.full_results, model, options) if options else None

    def toggle(self, name):
        if name:
            self.pick(self.chosen ^ {name})

    def pick(self, names):
        if not self.busy:
            self.chosen = set(names)
            self._draw()

    def _draw(self):
        if not self.winfo_exists():
            return
        rows = []
        for m in self.models:
            on, result = m.name in self.chosen, self._result(m)
            try:
                settings = tuning.describe(self._settings_for(m) or None).replace("default", "—")
            except ValueError:
                settings = "—"
            text, tag = full_context.verdict(result) if result else ("Not tested", "")
            text, tag = self.status.get(m.name, (text, tag))
            read, speed = (result["read_seconds"], result["reply_speed"]) if result else (None, None)
            rows.append({
                "id": m.name, "on": on, "tags": (tag,) if tag else () if on else ("muted",),
                "sort": {"read": read, "speed": speed},
                "cells": {"name": m.name, "settings": settings, "result": text,
                          "read": fmt_duration(read) if read else "—", "speed": f"{speed:.1f}" if speed else "—"}})
        self.table.set_rows(rows)
        count = len(self.chosen)
        self.start_btn.configure(text=f"Test {count} model{'' if count == 1 else 's'}" if count
                                 else "Tick a model to start", state="normal" if count else "disabled")
        ui.show_buttons(self.pick_buttons, {b for b, useful in zip(self.pick_buttons, (
            count, count < len(self.models))) if useful and not self.busy}, side="right", padx=(self.app.px(6), 0))
        self._selected()

    def _selected(self):
        if not hasattr(self, "table"):
            return  # still being built
        model = next((m for m in self.models if m.name == self.table.selected()), None)
        result = self._result(model) if model else None
        self.detail.configure(text=f"{model.name}, tested {tuning.fmt_day(result['when'])}: "
                              f"{full_context.explain(result)}" if result else "")
        good = result and full_context.verdict(result)[1] != "error"
        self.savable = {model.name: result["options"]} if (
            good and result["options"] != self.app.tuning.get(model.name)) else {}
        ui.show_buttons([self.start_btn, self.stop_btn, self.save_btn],
                        {self.stop_btn} if self.busy else {self.start_btn, self.save_btn} if self.savable
                        else {self.start_btn}, side="left", padx=(0, self.app.px(6)))

    def _say(self, text, color=ui.MUTED):
        if self.winfo_exists():
            self.message.configure(text=text, foreground=color)

    def start(self):
        problem = self.app.busy_reason()
        if problem:
            self._say(problem, ui.WARN)
            return
        try:
            jobs = [(m, self._settings_for(m)) for m in self.models if m.name in self.chosen]
        except ValueError as e:
            self._say(str(e), ui.ERR)
            return
        unknown = [m.name for m, options in jobs if not options]
        if unknown:
            self._say(f"Ollama did not tell the settings of {', '.join(unknown)}. Choose a context size.", ui.WARN)
            return
        # Ask for nothing where the stored settings count, to test exactly what other programs get.
        as_stored = self.which.get().strip() == STORED
        jobs = [(m, None if as_stored else options) for m, options in jobs]
        self.busy = True
        self.stop_event.clear()
        self.app.set_running(True)
        self.which_box.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.status = {m.name: ("Waiting", "") for m, _options in jobs}
        self._draw()
        threading.Thread(target=self._work, args=(jobs,), daemon=True).start()

    def _work(self, jobs):
        """Runs in a worker thread, so everything on screen goes through app.call."""
        call, started, done, failed = self.app.call, time.monotonic(), 0, 0
        for number, (model, options) in enumerate(jobs, start=1):
            if self.stop_event.is_set():
                break

            def status(text, number=number, name=model.name):
                call(lambda: self._progress(name, f"Model {number} of {len(jobs)}, {name}: {text}…"))
            try:
                result = full_context.run(self.host, model, options, on_status=status,
                                          should_stop=self.stop_event.is_set)
            except Cancelled:
                break
            except Exception as e:  # one broken model must not end the whole run
                call(lambda n=model.name, e=e: self._set(n, f"Failed. {e}", "error"))
                continue
            done += 1
            failed += full_context.verdict(result)[1] == "error"
            call(lambda m=model, r=result: self._store(m, r))
        call(lambda: self._finished(done, failed, len(jobs), time.monotonic() - started))

    def _set(self, name, text, tag=""):
        self.status[name] = (text, tag)
        self._draw()

    def _progress(self, name, text):
        if self.winfo_exists():
            self._set(name, "Testing…", "active")
            self.table.select(name)
            if not self.stop_event.is_set():
                self._say(text)

    def _store(self, model, result):
        self.status.pop(model.name, None)
        self.app.store_full_result(model.name, result)
        self._draw()

    def _finished(self, done, failed, total, seconds):
        self.busy = False
        self.app.set_running(False)
        text = f"{'Stopped. ' if self.stop_event.is_set() else ''}Tested {done} of {total} in {fmt_duration(seconds)}."
        if failed:
            text += f" {failed} failed; select a model to see why."
        if not self.winfo_exists():
            self.app.notify(text, "info")
            return
        self.status = {name: s for name, s in self.status.items() if s[1] == "error"}
        self.which_box.configure(state="normal")
        self._draw()
        self._say(text, ui.OK if done == total and not failed else ui.WARN)

    def stop(self):
        self.stop_event.set()
        self.stop_btn.configure(state="disabled")
        self._say("Stopping…", ui.WARN)

    def save(self):
        if self.savable:
            name = next(iter(self.savable))
            self.app._store_tuning(self.savable, f"Saved settings for {name}.")
            self._draw()
            self._say(f"Saved for {name}. Benchmarks now use these settings. To use them in Pi as well, "
                      "use Change context on the Pi page.", ui.OK)

    def close(self):
        if self.busy and not self.stop_event.is_set() and not messagebox.askyesno(
                "Test running", "Stop and close? Models already tested keep their results.", parent=self):
            return
        self.stop_event.set()  # the worker then frees the app
        self.destroy()
