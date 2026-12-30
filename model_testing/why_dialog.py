"""Window that explains the settings of one model, with the evidence for each."""
from __future__ import annotations

from tkinter import ttk

from . import full_context, home, tuning, ui, why
from .autotune_plan import numbers
from .pi_dialogs import Dialog
from .uses import turn_text, USES

COLORS = {why.MEASURED: "ok", why.ESTIMATE: "warn", why.GIVEN: "muted"}


class WhyDialog(Dialog):
    def __init__(self, app, model):
        super().__init__(app, f"Why these settings? {model.name}", (980, 700), large=True)
        self.model, px = model, self.px
        self.save_btn.configure(text="Auto-tune…")
        if not tuning.is_local(app.host):
            self.save_btn.pack_forget()
        self.close_btn.configure(text="Close")
        self.table = ui.Table(self.box, [
            ("settings", "Timed by auto-tune", 300, "w", True), ("speed", "Tok/s", 70, "e", False),
            ("read", "Reading", 75, "e", False), ("turn", "Turn (s)", 75, "e", False), ("gpu", "On the GPU", 95, "e", False), ("note", "Note", 220, "w", True)], px, height=6)
        self.text = ui.text_box(self.box, app, height=10)
        self.text.outer.pack(fill="both", expand=True)
        self.draw()
        if model.name in app.pi_page.in_pi:
            app.pi_page.measure(self.draw)  # what Pi needs is one of the reasons

    def draw(self):
        if not self.winfo_exists():
            return
        app, name = self.app, self.model.name
        used, rec = app.tuning.get(name) or {}, app.recommended.get(name)
        measured = app.measured.get(name) if tuning.is_local(app.host) else None
        need, use = app.need_of(self.model)
        parts, found = [], app.reasons(self.model)
        if tuning.is_local(app.host):
            parts.append((home.model_status(used, measured, bool(rec and rec.counts), use, need).about + "\n", None))
            parts.append((f"Used for: {USES[use].name}. {turn_text(use)}\n", "muted"))
        if rec:
            parts.append((rec.reason + "\n", "muted"))
        for r in found:
            same = r.best in ("", r.use)
            parts += [(f"{r.label}: {r.use}" + ("" if same else f"  →  {r.best} recommended"), "head"),
                      (f"   {r.basis}\n" if r.basis else "\n", COLORS.get(r.basis))]
            if r.why:
                parts.append((r.why + "\n", None))
            if r.note:
                parts.append((f"⚠ {r.note}\n", "warn"))
        result = full_context.find(app.full_results, self.model, used)
        parts.append(("With a full context\n", "head"))
        parts.append((full_context.explain(result) + "\n", full_context.verdict(result)[1].replace("best", "ok"))
                     if result else ("Not tested with the settings in use. The timings above use short texts, so they don't show "
                                     "whether a long chat stays quick and stable. “Test full context…” on the Model Tuning page does.\n", None))
        parts.append(("How it answers", "head"))
        shown = app.description(name, self.draw)
        given = why.given(shown)
        if given:
            parts.append((f"   {why.GIVEN}\n", "muted"))
            for r in given:
                parts += [(f"{r.label} {r.use}", "mono"), (f"   {r.why}\n", None)]
        else:
            parts.append(("\n" + ("This model came without settings of its own for this, so Ollama's defaults count."
                                  if shown else "Asking Ollama…") + "\n", None))
        parts.append(("What the labels mean\n", "head"))
        parts += [part for label, about in why.BASES.items() for part in ((label, COLORS[label]), (f": {about}\n", "muted"))]
        ui.set_text(self.text, parts)
        rows = why.tests(measured, used, rec.options if rec else {}, use)
        self.table.set_rows([{
            "id": str(n), "sort": {key: row[key] for key in ("speed", "read", "turn", "gpu")},
            "tags": ("best",) if row["best"] else () if row["speed"] else ("error",),
            "cells": {"settings": row["settings"], "note": row["note"],
                      **numbers(row["speed"], row["gpu"], row["read"], row["turn"])}}
            for n, row in enumerate(rows)])
        if rows:
            self.table.pack(side="bottom", fill="x", pady=(self.px(8), 0), before=self.text.outer)
        else:
            self.table.pack_forget()

    def save(self):
        app, name = self.app, self.model.name
        self.destroy()
        app.tuning_table.select(name)
        app.open_autotune((app.tuning.get(name) or {}).get("num_ctx"))
