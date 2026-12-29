"""Asks which models' tuning results to delete."""
from __future__ import annotations

from tkinter import ttk

from . import tuning, ui
from .pi_dialogs import Dialog


def _tests(count: int) -> str:
    return f"{count} test{'' if count == 1 else 's'}" if count else "—"


class DeleteResultsDialog(Dialog):
    """go(names) is called with the ticked models."""

    def __init__(self, app, go):
        super().__init__(app, "Delete tuning results", (760, 440))
        self.app, self.go, px = app, go, self.px
        self.names = app.names_with_results()
        self.chosen = set(self.names)
        about = ttk.Label(self.box, style="Muted.TLabel", justify="left", text=(
            "Deletes what was measured for the ticked models: auto-tune, full context and thinking tests. This can't be undone. "
            "The models keep the settings they have now, but count as not tuned, and recommendations are estimates "
            "until you auto-tune them again."))
        ui.wrap(about, self.box)
        about.pack(anchor="w", pady=(0, px(8)))
        self.table = ui.Table(self.box, [
            ("name", "Model", 230, "w", True), ("tuned", "Auto-tune", 190, "w", True),
            ("full", "Full context", 110, "w", False), ("thinking", "Thinking", 110, "w", False)], px, height=8,
            on_tick=self.toggle, on_tick_all=self.toggle_all)
        self.table.pack(fill="both", expand=True)
        self.save_btn.configure(style="Danger.TButton")
        self._draw()

    def toggle(self, name):
        if name:
            self.chosen ^= {name}
            self._draw()

    def toggle_all(self, on: bool):
        self.chosen = set(self.names) if on else set()
        self._draw()

    def _draw(self):
        app, rows = self.app, []
        for name in self.names:
            m = app.measured.get(name)
            rows.append({"id": name, "on": name in self.chosen, "sort": {}, "cells": {
                "name": name, "tuned": f"{_tests(len(m['trials']))}, {tuning.fmt_day(m['when'])}" if m else "—",
                "full": _tests(len(app.full_results.get(name, ()))),
                "thinking": "Compared" if name in app.thinking else "—"}})
        self.table.set_rows(rows)
        count = len(self.chosen)
        self.save_btn.configure(text=f"Delete results of {count} model{'' if count == 1 else 's'}",
                                state="normal" if count else "disabled")

    def save(self):
        if self.chosen:
            self.destroy()
            self.go([name for name in self.names if name in self.chosen])
