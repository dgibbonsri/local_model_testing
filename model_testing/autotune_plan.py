"""The list of tests an auto-tune will do, to look at, change and follow. Part of both auto-tune windows."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from . import tuning, ui
from .uses import seconds

KINDS = {"CPU threads": "num_thread", "GPU layers": "num_gpu", "Draft tokens": tuning.DRAFT}


class PlanBox(ttk.Frame):
    """Shows the plan of one model at a time and remembers the changes and progress of each.

    plan_of(name, extra) gives a model's tuning.Step list. targets() gives the models that a change
    applies to. changed() is called after a change or another selection, and say(text, color) shows
    a problem.
    """

    def __init__(self, parent, app, plan_of, targets, changed, say, height=6, use_of=lambda name: None):
        super().__init__(parent, style="Plain.TFrame")
        self.app, self.plan_of, self.targets, self.changed, self.say = app, plan_of, targets, changed, say
        self.use_of = use_of  # model name -> what it is used for, which decides the time of a turn
        self.name, self.busy = None, False
        self.left_out = {}  # model name -> ids of the steps not to do
        self.extra = {}     # model name -> [(option, value)] added by the user
        self.fixed = {}     # model name -> steps of the run that `progress` is about
        self.progress = {}  # model name -> {step id: (state, detail)}
        self.best = {}      # model name -> best settings of that run
        px = app.px
        self.bar = ttk.Frame(self, style="Plain.TFrame")
        self.bar.pack(side="bottom", fill="x", pady=(px(6), 0))
        ttk.Label(self.bar, text="Add a test with", style="Card.TLabel").pack(side="left")
        self.kind, self.value = tk.StringVar(value="CPU threads"), tk.StringVar()
        self.kind_box = ttk.Combobox(self.bar, textvariable=self.kind, values=list(KINDS), width=11,
                                     state="readonly")
        self.value_box = ttk.Combobox(self.bar, textvariable=self.value, width=6)
        ui.tip(self.kind_box, "Which setting your own test changes.")
        ui.tip(self.value_box, "The value to try. Then press Add.")
        self.kind_box.pack(side="left", padx=px(6))
        self.value_box.pack(side="left")
        self.add_btn = ttk.Button(self.bar, text="Add", command=self.add)
        self.add_btn.pack(side="left", padx=px(6))
        self.reset_btn = ttk.Button(self.bar, text="Undo changes", command=self.reset)
        self.count = ttk.Label(self.bar, style="Muted.TLabel")
        self.count.pack(side="right")
        self.kind_box.bind("<<ComboboxSelected>>", self._kind_chosen)
        self.value_box.bind("<<ComboboxSelected>>", lambda _e: self.value_box.selection_clear())
        self.value_box.bind("<Return>", lambda _e: self.add())
        self._kind_chosen()
        self.table = ui.Table(self, [
            ("why", "Test", 165, "w", True), ("settings", "Settings", 240, "w", True),
            ("speed", "Tok/s", 60, "e", False), ("read", "Reading", 65, "e", False),
            ("turn", "Turn (s)", 65, "e", False), ("gpu", "On GPU", 65, "e", False),
            ("status", "Status", 215, "w", True)], px, height=height, on_select=changed,
            on_tick=self.toggle, tick_box_only=True, on_tick_all=self.toggle_all)
        self.table.pack(fill="both", expand=True)

    def _kind_chosen(self, _event=None):
        hw = self.app.hardware
        self.kind_box.selection_clear()
        self.value.set("")
        self.value_box.configure(values=(
            [0, 99] if KINDS[self.kind.get()] == "num_gpu" else list(range(0, 11)) if KINDS[self.kind.get()] == tuning.DRAFT else list(range(1, (hw.threads or 16) + 1))))

    # ---- what to do ----

    def steps(self, name) -> list:
        return self.fixed.get(name) or self.plan_of(name, tuple(self.extra.get(name, ())))

    def ticked(self, name) -> list:
        return [s for s in self.steps(name) if s.id not in self.left_out.get(name, ())]

    def options(self, name) -> dict:
        """The changes to this model's plan, as options of tuning.autotune."""
        return {"skip": frozenset(self.left_out.get(name, ())), "extra": tuple(self.extra.get(name, ()))}

    def toggle(self, step_id):
        if self.busy or not step_id or not self.name:
            return
        out = step_id not in self.left_out.get(self.name, ())
        for name in self.targets():
            ids = self.left_out.setdefault(name, set())
            (ids.add if out else ids.discard)(step_id)
        self.draw()
        self.say("", ui.MUTED)
        self.changed()

    def toggle_all(self, on: bool):
        if self.busy or not self.name:
            return
        for name in self.targets():
            self.left_out[name] = set() if on else {step.id for step in self.steps(name)}
        self.draw()
        self.say("", ui.MUTED)
        self.changed()

    def add(self):
        if self.busy or not self.name:
            return
        key, threads = KINDS[self.kind.get()], self.app.hardware.threads
        try:
            value = tuning.clean({key: self.value.get()}).get(key)
            if value is None:
                raise ValueError(f"Type how many {self.kind.get()} to try.")
            if key == "num_thread" and threads and value > threads:
                raise ValueError(f"This computer has {threads} threads. More would only slow it down.")
            able = [name for name in self.targets() if key != tuning.DRAFT or (self.app.tuning.get(name) or {}).get(key) is not None]
            if not able:
                raise ValueError("This model has no part that guesses ahead, so draft tokens do nothing.")
        except ValueError as e:
            self.say(str(e), ui.ERR)
            return
        kind = {"num_gpu": "gpu", "num_thread": "threads"}.get(key, "draft")
        step_id = f"{kind}:{value}"
        for name in able:
            if (key, value) not in self.extra.setdefault(name, []):
                self.extra[name].append((key, value))
            self.left_out.get(name, set()).discard(step_id)
            self.forget(name)
        self.value.set("")
        self.draw()
        if self.table.tree.exists(step_id):
            self.table.select(step_id)
            self.say("", ui.MUTED)
        else:
            self.say("Your current settings already test that.", ui.MUTED)
        self.changed()

    def reset(self):
        for name in self.targets():
            self.left_out.pop(name, None)
            self.extra.pop(name, None)
            self.forget(name)
        self.draw()
        self.say("", ui.MUTED)
        self.changed()

    # ---- progress ----

    def forget(self, name=None):
        """Show the plan again instead of the last run, for one model or all."""
        for kept in (self.fixed, self.progress, self.best):
            if name is None:
                kept.clear()
            else:
                kept.pop(name, None)

    def begin(self, names):
        """A run of these models starts."""
        self.busy = True
        self.forget()
        for name in names:
            self.fixed[name], self.progress[name] = self.plan_of(name, tuple(self.extra.get(name, ()))), {}
        self._enable()
        self.draw()

    def step(self, name, step_id, state, detail):
        self.progress.setdefault(name, {})[step_id] = (state, detail)
        if name == self.name:
            self.draw()
            if state == "running":
                self.table.select(step_id)

    def end(self):
        """The run is over. Steps it did not finish are no longer running."""
        self.busy = False
        self._enable()
        for name in list(self.progress):
            self.settle(name)
        self.draw()

    def settle(self, name):
        """This model's tests ended early, so none of them is running."""
        done = self.progress.get(name, {})
        for step in self.steps(name):
            if done.get(step.id, ("running",))[0] == "running" and step.id not in self.left_out.get(name, ()):
                done[step.id] = ("stopped", None)
        self.draw()

    def mark(self, name, options):
        self.best[name] = options
        self.draw()
        if name == self.name:
            for step_id, (state, detail) in self.progress.get(name, {}).items():
                if state == "done" and detail["options"] == options:
                    self.table.select(step_id)

    def picked(self) -> dict | None:
        """Settings of the selected row, if they were tested and worked."""
        state, detail = self.progress.get(self.name, {}).get(self.table.selected(), ("", None))
        return detail["options"] if state == "done" and detail["speed"] else None

    # ---- on screen ----

    def show(self, name):
        if name != self.name:
            self.name = name
            self.draw()

    def _enable(self):
        for widget in (self.value_box, self.add_btn, self.reset_btn):
            widget.configure(state="disabled" if self.busy else "normal")
        self.kind_box.configure(state="disabled" if self.busy else "readonly")

    def _row(self, step):
        on = step.id not in self.left_out.get(self.name, ())
        state, detail = self.progress.get(self.name, {}).get(step.id, ("", None))
        settings, status, tag = step.text(), "", "" if on else "muted"
        speed = gpu = read = turn = None
        if state == "running":
            settings, status, tag = tuning.describe(detail), "Testing…", "active"
        elif state == "skipped":
            status, tag = f"Skipped: {detail}", "muted"
        elif state == "stopped":
            status, tag = "Not tested", "muted"
        elif state == "done":
            settings, speed, gpu = tuning.describe(detail["options"]), detail["speed"], detail["gpu_percent"]
            read, turn = detail.get("read_speed"), seconds(detail, self.use_of(self.name))
            status, tag = outcome(detail, self.best.get(self.name))
        elif not on:
            status = "Left out"
        elif self.name in self.fixed:
            status = "Waiting"
        return {"id": step.id, "on": on, "tags": (tag,) if tag else (), "sort": {"speed": speed, "gpu": gpu, "read": read, "turn": turn},
                "cells": {"why": step.why, "settings": settings, "status": status, **numbers(speed, gpu, read, turn)}}

    def draw(self):
        if not self.winfo_exists():
            return
        steps = self.steps(self.name) if self.name else []
        self.table.set_rows([self._row(s) for s in steps])
        ticked = len(self.ticked(self.name)) if self.name else 0
        self.count.configure(text=f"{ticked} of {len(steps)} tests ticked" if steps else "")
        altered = self.left_out.get(self.name) or self.extra.get(self.name)
        ui.show_buttons([self.reset_btn], {self.reset_btn} if altered else set(), side="left")


def numbers(speed, gpu, read=None, turn=None) -> dict:
    return {"read": f"{read:,.0f}" if read else "—", "turn": f"{turn:.1f}" if turn else "—",
            "speed": f"{speed:.1f}" if speed else "—", "gpu": f"{gpu:.0f}%" if gpu is not None else "—"}


def outcome(trial, best) -> tuple[str, str]:
    """(status, row tag) of a finished test."""
    if trial.get("status"):  # a check with a full context
        return trial["status"], trial["tag"]
    if trial["error"]:
        return "Out of memory" if "out of memory" in trial["error"].lower() else "Failed", "error"
    return ("Best choice", "best") if trial["options"] == best else ("Done", "")
