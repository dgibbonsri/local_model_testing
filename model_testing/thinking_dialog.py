"""Window that compares a model's thinking levels: right answers against the time they take."""
from __future__ import annotations

import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from . import thinking, ui
from .metrics import fmt_duration
from .ollama_client import Cancelled


class ThinkingDialog(tk.Toplevel):
    def __init__(self, app, model, values):
        super().__init__(app)
        self.app, self.model, self.values, self.host = app, model, values, app.host
        self.busy, self.stop_event = False, threading.Event()
        px = app.px
        self.title(f"Compare thinking – {model.name}")
        self.configure(background=ui.BG)
        ui.size_window(self, px, 860, 560, (720, 460))
        self.protocol("WM_DELETE_WINDOW", self.close)
        box = ui.card(self, f"Does thinking pay off with {model.name}?", px)
        box.outer.pack(fill="both", expand=True, padx=px(12), pady=px(12))
        about = ttk.Label(box, style="Muted.TLabel", justify="left", text=(
            f"Asks the same {len(thinking.QUESTIONS)} short puzzles and code questions with each level, using the settings the model has now, "
            "and checks the answers. Slow models can take 10 minutes or more. One right answer more or less can be chance."))
        ui.wrap(about, box)
        about.pack(anchor="w", pady=(0, px(8)))
        bottom = ttk.Frame(box, style="Plain.TFrame")
        bottom.pack(side="bottom", fill="x", pady=(px(8), 0))
        ttk.Button(bottom, text="Close", command=self.close).pack(side="right")
        ui.full_screen(self, bottom).pack(side="right", padx=px(6))
        self.start_btn = ttk.Button(bottom, text="Start", style="Accent.TButton", command=self.start)
        self.stop_btn = ttk.Button(bottom, text="Stop", style="Danger.TButton", command=self.stop)
        self.use_btn = ttk.Button(bottom, text="Use this level in Pi", command=self.use)
        self.message = ttk.Label(box, style="Card.TLabel", justify="left")
        ui.wrap(self.message, box)
        self.message.pack(side="bottom", anchor="w", pady=(px(8), 0))
        self.detail = ttk.Label(box, style="Muted.TLabel", justify="left")
        ui.wrap(self.detail, box)
        self.detail.pack(side="bottom", anchor="w", pady=(px(8), 0))
        self.table = ui.Table(box, [
            ("level", "Thinking", 110, "w", False), ("right", "Right answers", 120, "e", False),
            ("seconds", "Seconds an answer", 150, "e", False), ("tokens", "Tokens an answer", 150, "e", False),
            ("status", "Status", 200, "w", True)], px, height=5, on_select=self.draw)
        self.table.pack(fill="both", expand=True)
        self.show(thinking.find(app.thinking, model))

    def show(self, result):
        self.result = result
        self.rows((result or {}).get("levels", ()))
        if result:
            level, why, _ = thinking.advise(self.values, self.app.use_of(self.model.name), result)
            self.table.select(thinking.label(level))
            self.say(f"Recommended: {thinking.label(level)}. {why}")
        self.draw()

    def rows(self, found, now=None):
        use = self.app.use_of(self.model.name)
        best = None if self.busy else thinking.advise(self.values, use, {"levels": found})
        known, rows = {thinking.label(r["level"]): r for r in found}, []
        for value in self.values:
            name = thinking.label(value)
            r = known.get(name)
            n = r and r["asked"]
            status = (f"Question {n + 1} of {len(thinking.QUESTIONS)}…" if r and self.busy and value == now else
                      "Recommended" if best and best[2] and best[0] == value else "")
            rows.append({"id": name, "sort": {}, "tags": ("active",) if self.busy and value == now else ("best",) if status else (), "cells": {
                "level": name, "right": f"{r['right']} of {n}" if n else "—",
                "seconds": f"{r['seconds'] / n:.0f}" if n else "—", "tokens": f"{r['tokens'] / n:,.0f}" if n else "—",
                "status": status}})
        self.table.set_rows(rows)

    def draw(self):
        chosen = self.table.selected()
        row = next((r for r in (self.result or {}).get("levels", ()) if thinking.label(r["level"]) == chosen), None)
        text = "" if not row or self.busy else (
            f"{chosen}, wrong: {'; '.join(row['wrong'])}." if row["wrong"] else f"{chosen}: everything right.") + (
            f" {row['cut']} not finished within {thinking.MOST:,} tokens." if row["cut"] else "")
        self.detail.configure(text=text)
        self.start_btn.configure(text="Test again" if self.result else "Start")
        useful = {self.stop_btn} if self.busy else {self.start_btn, self.use_btn} if (
            chosen and self.model.name in self.app.pi_page.in_pi) else {self.start_btn}
        ui.show_buttons([self.start_btn, self.stop_btn, self.use_btn], useful, side="left", padx=(0, self.app.px(6)))

    def say(self, text, color=ui.MUTED):
        if self.winfo_exists():
            self.message.configure(text=text, foreground=color)

    def start(self):
        problem = self.app.busy_reason()
        if problem:
            self.say(problem, ui.WARN)
            return
        self.busy, self.result = True, None
        self.stop_event.clear()
        self.stop_btn.configure(state="normal")
        self.app.set_running(True)
        self.rows(())
        self.draw()
        self.say("Loading the model…")
        options = dict(self.app.tuning.get(self.model.name) or {})
        threading.Thread(target=self._work, args=(options, time.monotonic()), daemon=True).start()

    def _work(self, options, started):
        call = self.app.call

        def step(value, _done, found):
            rows = [dict(r) for r in found]
            call(lambda: self._step(value, rows))
        try:
            result = thinking.compare(self.host, self.model, options, self.values, step, self.stop_event.is_set)
        except Cancelled:
            call(lambda: self._finished(None, "Stopped. Nothing was kept.", ui.WARN))
        except Exception as e:  # whatever it is, the user has to see it
            error = str(e)
            call(lambda: self._finished(None, error, ui.ERR))
        else:
            call(lambda: self._finished(result, f"Done in {fmt_duration(time.monotonic() - started)}.", ui.OK))

    def _step(self, value, rows):
        if self.winfo_exists() and value is not None:
            self.rows(rows, value)
            if not self.stop_event.is_set():
                self.say(f"Testing with thinking {thinking.label(value).lower()}…")

    def _finished(self, result, text, color):
        self.busy = False
        self.app.set_running(False)
        if result:
            self.app.store_thinking(self.model, result)
        if self.winfo_exists():
            self.show(result or thinking.find(self.app.thinking, self.model))
            self.say(f"{text} {self.message.cget('text')}" if result else text, color)

    def use(self):
        value = next((v for v in self.values if thinking.label(v) == self.table.selected()), None)
        if value is not None:
            self.app.set_thinking(self.model.name, value)
            self.say(f"Pi starts {self.model.name} with thinking {thinking.label(value).lower()} from its next session on.", ui.OK)

    def stop(self):
        self.stop_event.set()
        self.stop_btn.configure(state="disabled")
        self.say("Stopping…", ui.WARN)

    def close(self):
        if self.busy and not self.stop_event.is_set() and not messagebox.askyesno(
                "Comparison running", "Stop and close?", parent=self):
            return
        self.stop_event.set()
        self.destroy()
