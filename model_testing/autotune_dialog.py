"""Auto-tune window of the desktop app."""
from __future__ import annotations

import threading
import time
import tkinter as tk
from tkinter import ttk

from . import pi_context, tuning, ui
from .autotune_plan import numbers, outcome, PlanBox
from .ollama_client import Cancelled
from .uses import seconds, turn_text, USES


ONE, TWICE = "Only this size", "Twice as much"


class TuneOptions(ttk.Frame):
    """What an auto-tune should try: context sizes, GPU layers and CPU threads.

    `use`: what the model is used for. None for several models, which each have their own use and context.
    """

    def __init__(self, parent, app, context, limit=None, use=None):
        super().__init__(parent, style="Plain.TFrame")
        px = app.px
        sizes = [str(size) for size in tuning.choices(None, limit)["num_ctx"]]
        self.context, self.up_to = tk.StringVar(value=str(context)), tk.StringVar(value=TWICE)
        self.gpu, self.threads = tk.BooleanVar(value=True), tk.BooleanVar(value=True)
        self.row = ttk.Frame(self, style="Plain.TFrame")
        self.row.pack(fill="x")
        self.app, self.limit, self.use = app, limit, use
        if use:
            ttk.Label(self.row, text="Used for", style="Card.TLabel").pack(side="left")
            self.use_box = ttk.Combobox(self.row, values=[u.name for u in USES.values()], width=15, state="readonly")
            self.use_box.set(USES[use].name)
            self.use_box.bind("<<ComboboxSelected>>", self._use_chosen)
            ui.tip(self.use_box, "What you use this model for. It sets the context, and how much reading and writing speed count.")
            self.use_box.pack(side="left", padx=px(8))
        boxes = []
        if use:
            ttk.Label(self.row, text="Context", style="Card.TLabel").pack(side="left")
            boxes.append(ttk.Combobox(self.row, textvariable=self.context, values=sizes, width=8))
            ui.tip(boxes[0], "Tokens you need the model to read at once. The settings are tuned for this size.")
            boxes[0].pack(side="left", padx=px(8))
        ttk.Label(self.row, text="and compare up to" if use else "Compare with context up to",
                  style="Card.TLabel").pack(side="left")
        boxes.append(ttk.Combobox(self.row, textvariable=self.up_to, values=[ONE, TWICE, *sizes], width=14))
        ui.tip(boxes[-1], "Also tries larger sizes, up to this one. If they are as fast, you get more context for free.")
        boxes[-1].pack(side="left", padx=px(8))
        row = ttk.Frame(self, style="Plain.TFrame")
        row.pack(fill="x", pady=(px(6), 0))
        ttk.Label(row, text="Try different", style="Card.TLabel").pack(side="left", padx=(0, px(8)))
        ticks = [ttk.Checkbutton(row, text=text, variable=var) for text, var in (
            ("GPU layers", self.gpu), ("CPU threads", self.threads))]
        for tick in ticks:
            tick.pack(side="left", padx=(0, px(12)))
        self.about = ttk.Label(row, style="Muted.TLabel", font=app.fonts["small"], text=turn_text(use) if use else "")
        self.about.pack(side="left")
        if use:
            self.need = ttk.Label(self, justify="left")
            ui.wrap(self.need, self)
            self.need.pack(anchor="w", pady=(px(6), 0))
            self.context.trace_add("write", lambda *_: self.explain())
            self.explain()
        self.inputs = [*boxes, *ticks]
        for box in boxes:
            box.bind("<<ComboboxSelected>>", lambda e: e.widget.selection_clear())

    def explain(self):
        """Say why the use needs this much context."""
        if self.use and self.winfo_exists():
            text = self.context.get().replace(",", "").strip()
            show_need(self.need, self.use, self.app.pi_page.usage, int(text) if text.isdigit() else 0)

    def _use_chosen(self, _event):
        self.use = next(key for key, u in USES.items() if u.name == self.use_box.get())
        self.use_box.selection_clear()
        self.about.configure(text=turn_text(self.use))
        self.context.set(str(pi_context.needed(self.use, self.app.pi_page.usage, limit=self.limit)))

    def on_change(self, call):
        for var in (self.context, self.up_to, self.gpu, self.threads):
            var.trace_add("write", lambda *_: call())

    def read(self) -> tuple[int, dict]:
        """(context, options of tuning.autotune). Raises ValueError with a readable message."""
        def number(text, what):
            size = tuning.clean({"num_ctx": text.replace(",", "")}).get("num_ctx")
            if not size:
                raise ValueError(f"Choose {what}, for example 8192.")
            return size
        context = number(self.context.get(), "the context you need") if self.use else 0
        chosen = self.up_to.get().strip()
        up_to = None if chosen == TWICE else 0 if chosen == ONE else number(chosen, "a size to compare up to")
        if up_to and up_to < context:
            raise ValueError("The size to compare up to must not be smaller than the context you need.")
        return context, {"up_to": up_to, "gpu": self.gpu.get(), "threads": self.threads.get()}

    def enable(self, on: bool):
        for widget in self.inputs:
            widget.configure(state="normal" if on else "disabled")
        if self.use:
            self.use_box.configure(state="readonly" if on else "disabled")


def show_need(label, use, usage, size):
    """Explain a context size in this label."""
    text, short = pi_context.explain(use, usage, size) if size else ("Choose or type a number of tokens.", True)
    label.configure(text=f"⚠ {text}" if short else text, style="Card.TLabel", foreground=ui.WARN if short else ui.MUTED)


def merged(app, model, result: dict, context: int, current: dict, options: dict) -> tuple[dict, bool]:
    """(result, whether earlier results were added). Tests the user left out keep their earlier result.

    Otherwise a run of just a few tests would replace a complete one as the recommendation.
    """
    rec = app.recommended.get(model.name)
    if not (options["skip"] and rec and rec.counts):
        return result, False
    both = tuning.with_earlier(result, app.measured[model.name]["trials"], context, current, options.get("use"))
    return both, len(both["trials"]) > len(result["trials"])


class AutoTuneDialog(tk.Toplevel):
    def __init__(self, app, model, context=None):
        super().__init__(app)
        self.app, self.model = app, model
        self.current = dict(app.tuning.get(model.name) or {})
        self.picked = None  # settings of the selected row, if they worked
        self.busy = False
        self.stop_event = threading.Event()
        px = app.px
        self.title(f"Auto-tune {model.name}")
        self.configure(background=ui.BG)
        ui.size_window(self, px, 980, 760, (860, 560))
        self.protocol("WM_DELETE_WINDOW", self.close)
        ui.full_screen_key(self)

        box = ui.card(self, f"Find the best settings for {model.name}", px)
        box.outer.pack(fill="both", expand=True, padx=px(12), pady=px(12))
        about = ttk.Label(box, style="Muted.TLabel", justify="left", text=(
            "Does the ticked tests with real prompts, from top to bottom. The best is the one that takes the least time for a "
            "typical turn: reading, then writing. Close results are tested again, and the winner is checked with a full "
            "context. Fast models take a few minutes, big ones 20 or more; avoid other heavy work meanwhile. The best "
            "result becomes the recommendation. The settings in use change only if you apply it."))
        ui.wrap(about, box)
        about.pack(anchor="w")
        self.options = TuneOptions(box, app, context or app.need_of(model)[0], model.context_length,
                                   app.use_of(model.name))
        self.options.pack(fill="x", pady=px(8))
        self.options.on_change(self._changed_options)
        bottom = ttk.Frame(box, style="Plain.TFrame")
        bottom.pack(side="bottom", fill="x", pady=(px(8), 0))
        self.start_btn = ttk.Button(bottom, text="Start", style="Accent.TButton",
                                    command=self.start)
        self.stop_btn = ttk.Button(bottom, text="Stop", style="Danger.TButton", state="disabled",
                                   command=self.stop)
        self.save_btn = ttk.Button(bottom, text="Apply selected settings", state="disabled",
                                   command=self.save)
        for btn in (self.start_btn, self.stop_btn, self.save_btn):
            btn.pack(side="left", padx=(0, px(6)))
        ttk.Button(bottom, text="Close", command=self.close).pack(side="right")
        self.message = ttk.Label(box, style="Card.TLabel", justify="left")
        ui.wrap(self.message, box)
        self.message.pack(side="bottom", anchor="w", pady=(px(8), 0))

        self.tabs = ttk.Frame(box, style="Plain.TFrame")  # shown once there are saved results
        self.nav = {}
        for key, text in (("plan", "Tests"), ("last", "Saved results")):
            self.nav[key] = ttk.Button(self.tabs, text=text, command=lambda k=key: self.show(k))
            self.nav[key].pack(side="left", padx=(0, px(6)))
        self.holder = holder = ttk.Frame(box, style="Plain.TFrame")
        holder.pack(fill="both", expand=True)
        holder.rowconfigure(0, weight=1)
        holder.columnconfigure(0, weight=1)
        self.view = "plan"
        self.last = ui.Table(holder, [
            ("why", "Test", 200, "w", True), ("settings", "Settings", 240, "w", True),
            ("speed", "Tok/s", 65, "e", False), ("read", "Reading", 70, "e", False),
            ("turn", "Turn (s)", 70, "e", False), ("gpu", "On GPU", 70, "e", False),
            ("note", "Result", 130, "w", False)], px, height=6, on_select=self._picked)
        self.plan = PlanBox(holder, app, self._steps, lambda: [model.name], self._picked, self._say,
                            use_of=lambda _name: self.options.use)
        for view in (self.last, self.plan):
            view.grid(row=0, column=0, sticky="nsew")
        self.plan.show(model.name)
        self.show("plan")
        self._show_last()
        if self.options.use == "pi":
            app.pi_page.measure(self._measured)

    def _measured(self):
        """It is known now how much Pi needs."""
        if self.winfo_exists():
            self.options.explain()

    def _steps(self, _name, extra):
        try:
            context, chosen = self.options.read()
        except ValueError:
            return []  # still being typed; Start tells what is wrong
        return tuning.plan(self.model, self.app.hardware, context, self.current, extra=extra, **chosen)

    def _changed_options(self):
        if not self.busy:
            self.plan.forget()
            self.plan.draw()
            self._picked()

    def show(self, key):
        self.view = key
        (self.plan if key == "plan" else self.last).tkraise()
        for name, btn in self.nav.items():
            btn.configure(style="NavOn.TButton" if name == key else "Nav.TButton")
        self._picked()

    def _show_last(self):
        """Fill the second view with the saved results."""
        last = self.app.measured.get(self.model.name)
        if not last or not last["trials"]:
            return
        self.tabs.pack(fill="x", pady=(0, self.app.px(6)), before=self.holder)
        rows, use = [], self.options.use
        for number, trial in enumerate(last["trials"]):
            note, tag = outcome(trial, last["options"])
            rows.append({
                "id": str(number), "options": trial["options"], "tags": (tag,) if tag else (),
                "sort": {"speed": trial["speed"], "gpu": trial["gpu_percent"], "read": trial["read_speed"],
                         "turn": seconds(trial, use)},
                "cells": {"why": trial["why"], "settings": tuning.describe(trial["options"]), "note": note,
                          **numbers(trial["speed"], trial["gpu_percent"], trial["read_speed"], seconds(trial, use))}})
        self.last.set_rows(rows)
        self.last.select(next((r["id"] for r in rows if r["options"] == last["options"]), "0"))
        rec = self.app.recommended.get(self.model.name)
        day = tuning.fmt_day(last["when"])
        if not rec or not rec.counts:
            self._say(f"The saved results from {day} no longer count: the model, hardware or free GPU memory "
                      "has changed, so run it again.", ui.WARN)
        else:
            self._say(f"Tuned on {day}: {tuning.describe(last['options'])} was best at "
                      f"{last['speed']:.1f} tok/s. See Saved results.", ui.MUTED)

    def _picked(self):
        """Any setting that worked can be saved, not only the best."""
        if self.view == "plan":
            self.picked = self.plan.picked()
        else:
            row = next((r for r in self.last.rows if r["id"] == self.last.selected()), None)
            self.picked = row["options"] if row and row["sort"]["speed"] else None
        usable = not self.busy and self.picked is not None and self.picked != self.current
        self.save_btn.configure(state="normal" if usable else "disabled")
        ready = not self.busy and (self.plan.ticked(self.model.name) or not self.plan.steps(self.model.name))
        self.start_btn.configure(state="normal" if ready else "disabled")

    def start(self):
        app = self.app
        problem = app.busy_reason()
        if problem:
            self._say(problem, ui.WARN)
            return
        try:
            context, chosen = self.options.read()
        except ValueError as e:
            self._say(str(e), ui.ERR)
            return
        self.busy = True
        self.stop_event.clear()
        app.set_running(True)
        self.options.enable(False)
        self.stop_btn.configure(state="normal")
        self.started = time.monotonic()
        host, model, hw, current = app.host, self.model, app.hardware, dict(self.current)
        chosen.update(self.plan.options(model.name), use=self.options.use)
        app.set_need(model.name, self.options.use, context)
        self.plan.begin([model.name])
        self.show("plan")

        def on_step(step_id, state, detail):
            app.call(lambda: self._step(step_id, state, detail))

        def work():
            try:
                result = tuning.autotune(host, model, hw, context, current, on_step=on_step,
                                         should_stop=self.stop_event.is_set, **chosen)
                app.call(lambda: self._done(result, None, context, current, chosen))
            except Cancelled:
                app.call(lambda: self._done(None, "Stopped. Your settings are unchanged."))
            except Exception as e:
                error = f"Auto-tune failed. {e}"
                app.call(lambda: self._done(None, error))
        threading.Thread(target=work, daemon=True).start()

    def _say(self, text, color):
        if self.winfo_exists():
            self.message.configure(text=text, foreground=color)

    def _step(self, step_id, state, detail):
        if self.winfo_exists():
            self.plan.step(self.model.name, step_id, state, detail)
            if state == "running" and not self.stop_event.is_set():
                self._say(f"Trying {tuning.describe(detail)}…", ui.MUTED)

    def _done(self, result, problem, context=0, current=None, chosen=None):
        self.busy = False
        self.app.set_running(False)
        added = False
        if result:
            tested = any(t["speed"] for t in result["trials"])
            result, added = merged(self.app, self.model, result, context, current, chosen)
        best = result and result["best"]
        if best:
            self.app.store_measurement(self.model, result)
        if not self.winfo_exists():
            return
        self.start_btn.configure(text="Start again")
        self.options.enable(True)
        self.stop_btn.configure(state="disabled")
        self.plan.end()
        if best:
            self.plan.mark(self.model.name, best["options"])
            self._show_last()
        self._picked()
        if problem or not best:
            self._say(problem or ("None of the tests had the context you need." if tested else
                                  "None of the settings worked. Try a smaller context."), ui.WARN)
            return
        seconds = time.monotonic() - self.started
        took = f"{seconds:.0f} s" if seconds < 90 else f"{seconds / 60:.0f} min"
        note = " Tests you left out count with their earlier result." if added else ""
        if best["options"] == self.current:
            self._say(f"Your current settings are already about as fast as any "
                      f"({best['speed']:.1f} tok/s).{note}", ui.OK)
            return
        self._say(f"Best: {tuning.describe(best['options'])} at {best['speed']:.1f} tok/s "
                  f"(took {took}).{note}", ui.OK)

    def stop(self):
        self.stop_event.set()
        self.stop_btn.configure(state="disabled")
        self._say("Stopping. If the model is still loading, this waits for it.", ui.WARN)

    def save(self):
        if self.picked is not None:
            self.app.apply_settings({self.model.name: self.picked}, self._applied)

    def _applied(self, _names):
        self.current = dict(self.app.tuning.get(self.model.name) or {})
        if self.winfo_exists():
            self._picked()
            self._say("Applied. Every program now uses these settings. Undo is on the Home and Model Tuning pages.", ui.OK)

    def close(self):
        self.stop_event.set()  # a running test stops; the worker then frees the app
        self.destroy()
