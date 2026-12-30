"""Window of the desktop app that auto-tunes several models, one after another."""
from __future__ import annotations

import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from . import home, pi_context, tuning, ui
from .autotune_dialog import merged, show_need, TuneOptions
from .autotune_plan import PlanBox
from .metrics import fmt_duration, fmt_size_gb
from .ollama_client import Cancelled
from .uses import USES


class AutoTuneManyDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app, self.host, self.models = app, app.host, list(app.models)
        self.too_big = {m.name for m in self.models
                        if tuning.fit_label(m.size_bytes, app.hardware) == "Too big"}
        self.needs = {}    # model name -> (context, use) chosen in this window
        self.typing = ""   # what is wrong with the context being typed
        self.filling, self.shown_need = False, None
        self.chosen = self._untuned()
        self.status = {}   # model name -> (text, row tag) in this window
        self.found = {}    # model name -> best settings found in this window
        self.busy = False
        self.stop_event, self.skip_event = threading.Event(), threading.Event()
        px = app.px
        self.title("Auto-tune several models")
        self.configure(background=ui.BG)
        ui.size_window(self, px, 980, 800, (880, 670))
        self.protocol("WM_DELETE_WINDOW", self.close)
        ui.full_screen_key(self)

        box = ui.card(self, "Find the best settings for several models", px)
        box.outer.pack(fill="both", expand=True, padx=px(12), pady=px(12))
        about = ttk.Label(box, style="Muted.TLabel", justify="left", text=(
            "Tunes the ticked models one after another. Select a model to choose its use, context and tests. Fast models "
            "take a few minutes, big ones 20 or more; avoid other heavy work meanwhile. Each result is kept as soon "
            "as its model is done and becomes the recommendation; your own settings change only if you choose so "
            "at the end."))
        ui.wrap(about, box)
        about.pack(anchor="w")
        self.options = TuneOptions(box, app, 8192)
        self.options.pack(fill="x", pady=px(8))
        self.options.on_change(self._changed_options)
        row = ttk.Frame(box, style="Plain.TFrame")
        row.pack(fill="x", pady=(0, px(6)))
        ttk.Label(row, text="Models to tune", style="Head.TLabel").pack(side="left")
        self.untuned_btn = ttk.Button(row, text="Not tuned yet", command=lambda: self.pick(self._untuned()))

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
        tables = ttk.Frame(box, style="Plain.TFrame")
        tables.pack(fill="both", expand=True)
        tables.columnconfigure(0, weight=1)
        for number in (0, 3):  # share the height
            tables.rowconfigure(number, weight=1, uniform="table")
        self.table = ui.Table(tables, [
            ("name", "Model", 155, "w", True),
            ("size", "Size (GB)", 75, "e", False), ("use", "Used for", 115, "w", False),
            ("context", "Context", 70, "e", False), ("best", "Best settings", 195, "w", True), ("speed", "Tok/s", 70, "e", False),
            ("status", "Status", 175, "w", True)], px, height=5, on_tick=self.toggle,
            on_select=self._selected, tick_box_only=True,
            on_tick_all=lambda on: self.pick(m.name for m in self.models if on))
        self.table.grid(row=0, column=0, sticky="nsew")
        row = ttk.Frame(tables, style="Plain.TFrame")
        row.grid(row=1, column=0, sticky="ew", pady=(px(8), px(4)))
        self.plan_title = ttk.Label(row, style="Head.TLabel")
        self.plan_title.pack(side="left")
        ttk.Label(row, text="Used for", style="Card.TLabel").pack(side="left", padx=(px(16), px(6)))
        self.use_box = ttk.Combobox(row, values=[u.name for u in USES.values()], width=15, state="readonly")
        ui.tip(self.use_box, "What you use the selected model for. It sets the context, and how much reading and writing speed count.")
        self.use_box.pack(side="left")
        self.use_box.bind("<<ComboboxSelected>>", self._use_chosen)
        ttk.Label(row, text="Context", style="Card.TLabel").pack(side="left", padx=(px(12), px(6)))
        self.context = tk.StringVar()
        self.context_box = ttk.Combobox(row, textvariable=self.context, values=list(tuning.CONTEXTS), width=8)
        ui.tip(self.context_box, "Tokens you need the model to read at once. The settings are tuned for this size.")
        self.context_box.pack(side="left")
        self.context_box.bind("<<ComboboxSelected>>", lambda e: e.widget.selection_clear())
        self.context.trace_add("write", lambda *_: self._context_typed())
        self.every = tk.BooleanVar(value=False)
        self.every_box = ttk.Checkbutton(row, text="change all ticked models", variable=self.every)
        self.every_box.pack(side="right")
        self.need_label = ttk.Label(tables, justify="left")
        ui.wrap(self.need_label, tables)
        self.need_label.grid(row=2, column=0, sticky="w", pady=(0, px(4)))
        self.plan = PlanBox(tables, app, self._steps, self._targets, self._draw, self._say, height=5, use_of=lambda name: self._need(name)[1])
        self.plan.grid(row=3, column=0, sticky="nsew")
        self._draw()
        app.pi_page.measure(self._measured)

    def _known(self, name):
        """The recommendation, also if the model was removed while this window is open."""
        return self.app.recommended.get(name) or tuning.Recommendation({}, "")

    def _untuned(self) -> set:
        """Models without a usable auto-tune result for the context they use, except those too big to run."""
        return {m.name for m in self.models if m.name not in self.too_big and home.needs_tuning(
            self._known(m.name).counts, self.app.measured.get(m.name), self._need(m.name)[0])}

    def _need(self, name) -> tuple[int, str]:
        """(context, use) to tune a model for."""
        return self.needs.get(name) or next((self.app.need_of(m) for m in self.models if m.name == name), (8192, "chat"))

    def _measured(self):
        """It is known now how much Pi needs."""
        if self.winfo_exists() and not self.busy:
            self._show_need()
            self._changed_options()

    def _show_need(self):
        """Fill in the use and context of the selected model, and explain them."""
        size, use = self._need(self.plan.name)
        self.filling = True
        self.use_box.set(USES[use].name)
        self.context.set(str(size))
        self.filling, self.typing = False, ""
        show_need(self.need_label, use, self.app.pi_page.usage, size)

    def _use_chosen(self, _event):
        self.use_box.selection_clear()
        use = next(key for key, u in USES.items() if u.name == self.use_box.get())
        for m in self.models:
            if m.name in self._targets():
                self.needs[m.name] = (pi_context.needed(use, self.app.pi_page.usage, limit=m.context_length), use)
        self._show_need()
        self._changed_options()

    def _context_typed(self):
        if self.filling or self.busy or not self.plan.name:
            return
        if self.typing:
            self._say("")  # it may be right now
        try:
            size = tuning.clean({"num_ctx": self.context.get().replace(",", "")}).get("num_ctx")
            self.typing = "" if size else "Choose or type the context, for example 24576."
        except ValueError as e:
            size, self.typing = None, str(e)
        show_need(self.need_label, self._need(self.plan.name)[1], self.app.pi_page.usage, size or 0)
        if size:
            for m in self.models:
                if m.name in self._targets():
                    self.needs[m.name] = (min(size, m.context_length or size), self._need(m.name)[1])
            self._changed_options()

    def _other_context(self, name) -> int | None:
        """The context a tuned model needs, if auto-tune did not try it."""
        size = self._need(name)[0]
        return size if size and size not in tuning.tested_sizes(self.app.measured.get(name)) else None

    def toggle(self, name):
        if name:
            self.pick(self.chosen ^ {name})

    def pick(self, names):
        if not self.busy:
            self.chosen = set(names)
            self._draw()

    def _selected(self):
        if hasattr(self, "plan"):  # not while the window is being built
            name = self.table.selected()
            self.plan_title.configure(text=f"Tests for {name}" if name else "Tests")
            self.plan.show(name)
            if name != self.shown_need:  # a redrawn list must not undo what is being typed
                self.shown_need = name
                self._show_need()

    def _targets(self) -> set:
        """Models whose tests a change applies to."""
        return {self.plan.name} | (self.chosen if self.every.get() else set())

    def _changed_options(self):
        if not self.busy:
            self.plan.forget()
            self.plan.draw()
            self._draw()

    def _job(self, model) -> tuple:
        """(context, the user's settings, options of tuning.plan) for a model. Raises ValueError."""
        _none, options = self.options.read()
        current = dict(self.app.tuning.get(model.name) or {})
        context = self._need(model.name)[0]
        return context, current, {**options, "up_to": options["up_to"] and max(options["up_to"], context)}

    def _steps(self, name, extra) -> list:
        model = next((m for m in self.models if m.name == name), None)
        try:
            context, current, options = self._job(model)
        except ValueError:
            return []  # still being typed; Start tells what is wrong
        return tuning.plan(model, self.app.hardware, context, current, extra=extra, **options)

    def _context_of(self, model) -> str:
        return f"{self._need(model.name)[0]:,}"

    def _status_of(self, name) -> tuple:
        if name in self.status:
            return self.status[name]
        if self._known(name).counts:
            if self._other_context(name):
                return f"Not tuned for {self._other_context(name):,}", ""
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
                "cells": {"name": m.name, "size": fmt_size_gb(m.size_bytes), "use": USES[self._need(m.name)[1]].name,
                          "context": self._context_of(m), "status": status,
                          "best": tuning.describe(rec.options) if rec.speed else "—",
                          "speed": f"{rec.speed:.1f}" if rec.speed else "—"}})
        self.table.set_rows(rows)
        count, untuned = len(self.chosen), self._untuned()
        self.start_btn.configure(text=f"Auto-tune {count} model{'' if count == 1 else 's'}" if count
                                 else "Tick a model to start", state="normal" if count else "disabled")
        ui.show_buttons([self.untuned_btn], {self.untuned_btn} if untuned and untuned != self.chosen and not self.busy
                        else set(), side="right", padx=(self.app.px(6), 0))
        better = self._better()
        self.use_btn.configure(text=f"Apply best settings to {len(better)} model{'' if len(better) == 1 else 's'}")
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
        if self.typing:
            self._say(self.typing, ui.ERR)
            return
        empty = [m.name for m in self.models if m.name in self.chosen and self.plan.steps(m.name)
                 and not self.plan.ticked(m.name)]
        if empty:
            self._say(f"No tests are ticked for {', '.join(empty)}. Tick some, or untick the model.", ui.ERR)
            return
        try:
            jobs = [(m, *self._job(m)) for m in self.models if m.name in self.chosen]
        except ValueError as e:
            self._say(str(e), ui.ERR)
            return
        if not jobs:
            return
        jobs = [(m, context, current, {**options, **self.plan.options(m.name), "use": self._need(m.name)[1]})
                for m, context, current, options in jobs]
        for m, context, *_ in jobs:
            app.set_need(m.name, self._need(m.name)[1], context)
        self.busy = True
        self.stop_event.clear()
        self.skip_event.clear()
        app.set_running(True)
        self.options.enable(False)
        self.stop_btn.configure(state="normal")
        self.skip_btn.configure(state="normal")
        self.status = {m.name: ("Waiting", "") for m, *_ in jobs}
        for widget in (self.every_box, self.use_box, self.context_box):
            widget.configure(state="disabled")
        self.plan.begin([m.name for m, *_ in jobs])
        self._draw()
        threading.Thread(target=self._work, args=(jobs, self.host, app.hardware), daemon=True).start()

    def _work(self, jobs, host, hw):
        """Runs in a worker thread, so everything on screen goes through app.call."""
        call, started, done = self.app.call, time.monotonic(), 0
        for number, (model, context, current, options) in enumerate(jobs, start=1):
            if self.stop_event.is_set():
                break
            self.skip_event.clear()
            call(lambda n=model.name: self._begin(n))

            def on_step(step_id, state, detail, number=number, name=model.name):
                call(lambda: self._step(f"Model {number} of {len(jobs)}, {name}", name, step_id, state, detail))
            try:
                result = tuning.autotune(
                    host, model, hw, context, current, on_step=on_step, **options,
                    should_stop=lambda: self.stop_event.is_set() or self.skip_event.is_set())
            except Cancelled:
                if not self.stop_event.is_set():
                    call(lambda n=model.name: self._ended(n, "Skipped"))
                continue
            except Exception as e:  # one broken model must not end the whole run
                call(lambda n=model.name, e=e: self._ended(n, f"Failed. {e}", "error"))
                continue
            done += bool(result["best"])
            call(lambda m=model, r=result, c=context, own=current, o=options: self._result(m, r, c, own, o))
        call(lambda: self._finished(done, len(jobs), time.monotonic() - started))

    def _begin(self, name):
        self._set(name, "Testing…", "active")
        if self.winfo_exists() and not self.stop_event.is_set():
            self.skip_btn.configure(state="normal")

    def _ended(self, name, text, tag=""):
        self._set(name, text, tag)
        if self.winfo_exists():
            self.plan.settle(name)

    def _step(self, where, name, step_id, state, detail):
        if self.winfo_exists():
            self.plan.step(name, step_id, state, detail)
            if state == "running" and not self.stop_event.is_set():
                self._say(f"{where}: trying {tuning.describe(detail)}…")

    def _result(self, model, result, context, current, options):
        tested = any(t["speed"] for t in result["trials"])
        result, _added = merged(self.app, model, result, context, current, options)
        best = result["best"]
        if not best:
            self._set(model.name, "No test had enough context" if tested else "Nothing worked. Try less context",
                      "error")
            return
        self.app.store_measurement(model, result)
        self.found[model.name] = best["options"]
        self.chosen.discard(model.name)  # what stays ticked can be started again
        same = best["options"] == (self.app.tuning.get(model.name) or {})
        self._set(model.name, "Done: your settings are best" if same else "Done", "best")
        if self.winfo_exists():
            self.plan.mark(model.name, best["options"])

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
        for widget, state in ((self.every_box, "normal"), (self.use_box, "readonly"), (self.context_box, "normal")):
            widget.configure(state=state)
        self.plan.end()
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
        self.app.apply_settings(self._better(), self._applied)

    def _applied(self, names):
        if self.winfo_exists():
            self._draw()
            self._say(f"Applied to {', '.join(names)}. Undo is on the Home and Model Tuning pages.", ui.OK)

    def close(self):
        if self.busy and not self.stop_event.is_set() and not messagebox.askyesno(
                "Auto-tune running", "Stop and close? Models already done keep their results.", parent=self):
            return
        self.stop_event.set()  # the worker then frees the app
        self.destroy()
