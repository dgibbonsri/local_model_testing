"""Asks before settings are applied to several models, or where Pi would get too little context."""
from __future__ import annotations

from tkinter import ttk

from . import tuning, ui
from .pi_dialogs import Dialog


class ApplyDialog(Dialog):
    """rows: (model name, settings now, new settings, warning or ""). go(names) is called with the ticked ones."""

    def __init__(self, app, rows, go):
        super().__init__(app, "Apply settings", (920, 460))
        self.rows, self.go, px = rows, go, self.px
        # With several models, one with a warning needs a tick of its own.
        self.chosen = {name for name, _now, _new, warning in rows if not warning or len(rows) == 1}
        about = ttk.Label(self.box, style="Muted.TLabel", justify="left", text=(
            "Stores these settings in the models, so every program uses them, and gives Pi the same context for models "
            "it has. The old settings are kept: Undo puts them back."))
        ui.wrap(about, self.box)
        about.pack(anchor="w", pady=(0, px(8)))
        self.table = ui.Table(self.box, [
            ("name", "Model", 170, "w", True), ("now", "Now", 190, "w", True), ("new", "New", 190, "w", True),
            ("note", "Note", 230, "w", True)], px, height=8, on_tick=self.toggle,
            on_tick_all=self.toggle_all)
        self.table.pack(fill="both", expand=True)
        self._draw()

    def toggle(self, name):
        if name:
            self.chosen ^= {name}
            self._draw()

    def toggle_all(self, on: bool):
        self.chosen = {name for name, *_ in self.rows} if on else set()
        self._draw()

    def _draw(self):
        self.table.set_rows([{
            "id": name, "on": name in self.chosen, "sort": {}, "tags": ("warn",) if warning else (),
            "cells": {"name": name, "now": tuning.describe(now), "new": tuning.describe(new), "note": warning}}
            for name, now, new, warning in self.rows])
        count = len(self.chosen)
        self.save_btn.configure(text=f"Apply to {count} model{'' if count == 1 else 's'}",
                                state="normal" if count else "disabled")

    def save(self):
        self.destroy()
        self.go([name for name, *_ in self.rows if name in self.chosen])
