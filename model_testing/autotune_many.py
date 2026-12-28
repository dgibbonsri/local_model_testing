"""Window of the desktop app that auto-tunes several models, one after another."""
from __future__ import annotations

import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from . import tuning, ui
from .autotune_dialog import TuneOptions
from .metrics import fmt_duration, fmt_size_gb
from .ollama_client import Cancelled


class AutoTuneManyDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app, self.host, self.models = app, app.host, list(app.models)
        self.too_big = {m.name for m in self.models
                        if tuning.fit_label(m.size_bytes, app.hardware) == "Too big"}
        self.chosen = self._untuned()
        self.status = {}   # model name -> (text, row tag) in this window
        self.found = {}    # model name -> best settings found in this window
        self.busy = False
        self.stop_event, self.skip_event = threading.Event(), threading.Event()
        px = app.px
        self.title("Auto-tune several models")
        self.configure(background=ui.BG)
        self.geometry(f"{px(960)}x{px(600)}")
        self.minsize(px(880), px(470))
        self.transient(app)
        self.protocol("WM_DELETE_WINDOW", self.close)

        box = ui.card(self, "Find the fastest settings for several models", px)
        box.outer.pack(fill="both", expand=True, padx=px(12), pady=px(12))
        about = ttk.Label(box, style="Muted.TLabel", justify="left", text=(
            "Tests the ticked models one after another, up to about 10 combinations each, more if you compare "
            "more sizes. Fast models take a few minutes, big ones 10 or more. Avoid other heavy work meanwhile. Each result is kept as "
            "soon as its model is done and becomes the recommendation; your own settings change only if "
            "you choose so at the end."))
        ui.wrap(about, box)
        about.pack(anchor="w")
        self.options = TuneOptions(box, app, 8192)
        self.options.pack(fill="x", pady=px(8))
        self.options.context.trace_add("write", lambda *_: self._draw())
        self.same = tk.BooleanVar(value=False)
        self.same.trace_add("write", lambda *_: self._draw())
        same = ttk.Checkbutton(self.options.row, text="also for models with their own setting", variable=self.same)
        same.pack(side="left")
        self.options.inputs.append(same)
        row = ttk.Frame(box, style="Plain.TFrame")
        row.pack(fill="x", pady=(0, px(6)))
        ttk.Label(row, text="Models to tune", style="Head.TLabel").pack(side="left")
        self.pick_buttons = [ttk.Button(row, text=text, command=lambda p=pick: self.pick(p())) for text, pick in (
            ("None", set), ("All", lambda: {m.name for m in self.models}), ("Not tuned yet", self._untuned))]

        bottom = ttk.Frame(box, style="Plain.TFrame")
        bottom.pack(side="bottom", fill="x", pady=(px(8), 0))
        ttk.Button(bottom, text="Close", command=self.close).pack(side="right")
        self.start_btn = ttk.Button(bottom, style="Accent.TButton", command=self.start)
        self.stop_btn = ttk.Button(bottom, text="Stop", style="Danger.TButton", command=self.stop)
        self.skip_btn = ttk.Button(bottom, text="Skip this model", command=self.skip)
        self.use_btn = ttk.Button(bottom, command=self.use_best)
        self.message = ttk.Label(box, style="Card.TLabel", justify="left")
        ui.wrap(self.message, box)
        self.message.pack(side="bottom", anchor="w", pady=(px(8), 0))
        self.table = ui.Table(box, [
            ("name", "Model", 170, "w", True),
            ("size", "Size (GB)", 75, "e", False), ("context", "Context", 80, "e", False),
            ("best", "Best settings", 205, "w", True), ("speed", "Tok/s", 70, "e", False),
            ("status", "Status", 200, "w", True)], px, height=6, on_tick=self.toggle)
        self.table.pack(fill="both", expand=True)
        self._draw()

    def _known(self, name):
        """The recommendation, also if the model was removed while this window is open."""
        return self.app.recommended.get(name) or tuning.Recommendation({}, "")

    def _untuned(self) -> set:
        """Models without a usable auto-tune result, except those too big to run."""
        return {m.name for m in self.models
                if not self._known(m.name).speed and m.name not in self.too_big}

    def toggle(self, name):
        if name:
            self.pick(self.chosen ^ {name})

    def pick(self, names):
        if not self.busy:
            self.chosen = set(names)
            self._draw()

    def _context_of(self, model) -> str:
        own = (self.app.tuning.get(model.name) or {}).get("num_ctx")
        return str(own if own and not self.same.get() else self.options.context.get().strip())

    def _status_of(self, name) -> tuple:
        if name in self.status:
            return self.status[name]
        if self._known(name).speed:
            return f"Tuned {tuning.fmt_day(self.app.measured[name]['when'])}", ""
        if name in self.too_big:
            return "Too big for this computer", ""
        return ("Run it again: outdated" if name in self.app.measured else "Not tuned yet"), ""

    def _draw(self):
        rows = []
        for m in self.models:
            on, rec = m.name in self.chosen, self._known(m.name)
            status, tag = self._status_of(m.name)
            rows.append({
                "id": m.name, "on": on, "tags": (tag,) if tag else () if on else ("muted",),
                "sort": {"size": m.size_bytes, "speed": rec.speed},
                "cells": {"name": m.name, "size": fmt_size_gb(m.size_bytes),
                          "context": self._context_of(m), "status": status,
                          "best": tuning.describe(rec.options) if rec.speed else "—",
                          "speed": f"{rec.speed:.1f}" if rec.speed else "—"}})
        self.table.set_rows(rows)
        count, untuned = len(self.chosen), self._untuned()
        self.start_btn.configure(text=f"Auto-tune {count} model{'' if count == 1 else 's'}" if count
                                 else "Tick a model to start", state="normal" if count else "disabled")
        ui.show_buttons(self.pick_buttons, {b for b, useful in zip(self.pick_buttons, (
            count, count < len(self.models), untuned and untuned != self.chosen)) if useful and not self.busy},
            side="right", padx=(self.app.px(6), 0))
        better = self._better()
        self.use_btn.configure(text=f"Use best settings for {len(better)} model{'' if len(better) == 1 else 's'}")
        ui.show_buttons([self.start_btn, self.stop_btn, self.skip_btn, self.use_btn],
                        {self.stop_btn, self.skip_btn} if self.busy
                        else {self.start_btn, self.use_btn} if better else {self.start_btn},
                        side="left", padx=(0, self.app.px(6)))

    def _better(self) -> dict:
        """Settings found here that differ from the user's own."""
        return {name: options for name, options in self.found.items()
                if options != (self.app.tuning.get(name) or {})}

    def _say(self, text, color=ui.MUTED):
        if self.winfo_exists():
            self.message.configure(text=text, foreground=color)

    def _set(self, name, text, tag=""):
        self.status[name] = (text, tag)
        if self.winfo_exists():
            self._draw()
            if tag == "active":
                self.table.select(name)

    def start(self):
        app, jobs = self.app, []
        problem = app.busy_reason()
        if problem:
            self._say(problem, ui.WARN)
            return
        try:
            shared, options = self.options.read()
            for m in self.models:
                if m.name in self.chosen:
                    own = (app.tuning.get(m.name) or {}).get("num_ctx")
                    context = own if own and not self.same.get() else shared
                    jobs.append((m, context, dict(app.tuning.get(m.name) or {})))
        except ValueError as e:
            self._say(str(e), ui.ERR)
            return
        if not jobs:
            return
        self.busy = True
        self.stop_event.clear()
        self.skip_event.clear()
        app.set_running(True)
        self.options.enable(False)
        self.stop_btn.configure(state="normal")
        self.skip_btn.configure(state="normal")
        self.status = {m.name: ("Waiting", "") for m, _context, _current in jobs}
        self._draw()
        threading.Thread(target=self._work, args=(jobs, self.host, app.hardware, options), daemon=True).start()

    def _work(self, jobs, host, hw, options):
        """Runs in a worker thread, so everything on screen goes through app.call."""
        call, started, done = self.app.call, time.monotonic(), 0
        for number, (model, context, current) in enumerate(jobs, start=1):
            if self.stop_event.is_set():
                break
            self.skip_event.clear()
            call(lambda n=model.name: self._begin(n))

            def on_start(options, why, number=number, name=model.name):
                text = f"Model {number} of {len(jobs)}, {name}: trying {tuning.describe(options)}…"
                call(lambda: self._say(text))
            try:
                result = tuning.autotune(
                    host, model, hw, context, current, on_start=on_start, **{
                        **options, "up_to": options["up_to"] and max(options["up_to"], context)},
                    should_stop=lambda: self.stop_event.is_set() or self.skip_event.is_set())
            except Cancelled:
                if not self.stop_event.is_set():
                    call(lambda n=model.name: self._set(n, "Skipped"))
                continue
            except Exception as e:  # one broken model must not end the whole run
                call(lambda n=model.name, e=e: self._set(n, f"Failed. {e}", "error"))
                continue
            done += bool(result["best"])
            call(lambda m=model, r=result: self._result(m, r))
        call(lambda: self._finished(done, len(jobs), time.monotonic() - started))

    def _begin(self, name):
        self._set(name, "Testing…", "active")
        if self.winfo_exists() and not self.stop_event.is_set():
            self.skip_btn.configure(state="normal")

    def _result(self, model, result):
        best = result["best"]
        if not best:
            self._set(model.name, "Nothing worked. Try less context", "error")
            return
        self.app.store_measurement(model, result)
        self.found[model.name] = best["options"]
        self.chosen.discard(model.name)  # what stays ticked can be started again
        same = best["options"] == (self.app.tuning.get(model.name) or {})
        self._set(model.name, "Done: your settings are best" if same else "Done", "best")

    def _finished(self, done, total, seconds):
        stopped = self.stop_event.is_set()
        self.busy = False
        self.app.set_running(False)
        self.status = {name: s for name, s in self.status.items() if s[0] not in ("Waiting", "Testing…")}
        text = f"{'Stopped. ' if stopped else ''}Tuned {done} of {total} models in {fmt_duration(seconds)}."
        if not self.winfo_exists():
            self.app.notify(text, "info")
            return
        self.options.enable(True)
        self._draw()
        self._say(text, ui.OK if done == total else ui.WARN)

    def stop(self):
        self.stop_event.set()
        self.stop_btn.configure(state="disabled")
        self.skip_btn.configure(state="disabled")
        self._say("Stopping. If a model is still loading, this waits for it.", ui.WARN)

    def skip(self):
        self.skip_event.set()
        self.skip_btn.configure(state="disabled")
        self._say("Skipping. If the model is still loading, this waits for it.", ui.WARN)

    def use_best(self):
        better = self._better()
        count = f"{len(better)} model{'' if len(better) == 1 else 's'}"
        self.app._store_tuning(better, f"Saved auto-tuned settings for {count}.")
        self._draw()
        if not self._better():
            self._say(f"Saved for {count}. Benchmarks now use these settings.", ui.OK)

    def close(self):
        if self.busy and not self.stop_event.is_set() and not messagebox.askyesno(
                "Auto-tune running", "Stop and close? Models already done keep their results.", parent=self):
            return
        self.stop_event.set()  # the worker then frees the app
        self.destroy()
