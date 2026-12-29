"""Window of the desktop app that tests one model with several context sizes, to find the largest that works."""
from __future__ import annotations

import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from . import full_context, tuning, ui
from .metrics import fmt_duration

FIRST, LAST = 8192, 131072  # the range to start with


class MaxContextDialog(tk.Toplevel):
    def __init__(self, app, selected=None):
        super().__init__(app)
        self.app, self.host, self.models = app, app.host, list(app.models)
        self.sizes, self.chosen = [], set()
        self.status = {}   # context size -> (text, row tag) of this run
        self.savable = None
        self.busy = False
        self.stop_event = threading.Event()
        px = app.px
        self.title("Find max context")
        self.configure(background=ui.BG)
        ui.size_window(self, px, 940, 660, (840, 560))
        self.protocol("WM_DELETE_WINDOW", self.close)
        ui.full_screen_key(self)
        box = ui.card(self, "How much context can this model handle?", px)
        box.outer.pack(fill="both", expand=True, padx=px(12), pady=px(12))
        about = ttk.Label(box, style="Muted.TLabel", justify="left", text=(
            "Tests one model with several context sizes, smallest first. Each test fills almost the whole context, then "
            "asks for facts from its beginning, middle and end. Large sizes can take many minutes. Every result is saved "
            "as soon as it is done. Have your usual programs open, because they use memory too."))
        ui.wrap(about, box)
        about.pack(anchor="w")

        row = ttk.Frame(box, style="Plain.TFrame")
        row.pack(fill="x", pady=(px(8), 0))
        ttk.Label(row, text="Model", style="Card.TLabel").pack(side="left")
        names = [m.name for m in self.models]
        self.name = tk.StringVar(value=selected if selected in names else names[0])
        self.model_box = ttk.Combobox(row, textvariable=self.name, state="readonly", width=34, values=names)
        ui.tip(self.model_box, "The model to test.")
        self.model_box.pack(side="left", padx=px(8))
        self.model_box.bind("<<ComboboxSelected>>", lambda _e: self._pick_model())
        self.first, self.last = tk.StringVar(), tk.StringVar()
        self.range_boxes = []
        for text, var, about in (("Context from", self.first, "The smallest context size to test."),
                                 ("to", self.last, "The largest context size to test. The model's own limit is the most.")):
            ttk.Label(row, text=text, style="Card.TLabel").pack(side="left", padx=(px(8), 0))
            field = ttk.Combobox(row, textvariable=var, width=9)
            ui.tip(field, about).pack(side="left", padx=px(8))
            for event in ("<<ComboboxSelected>>", "<Return>", "<FocusOut>"):
                field.bind(event, lambda _e: self._set_range())
            self.range_boxes.append(field)
        row = ttk.Frame(box, style="Plain.TFrame")
        row.pack(fill="x", pady=px(8))
        self.skip = tk.BooleanVar(value=True)
        self.skip_box = ttk.Checkbutton(row, text="Skip larger sizes after one fails", variable=self.skip)
        self.skip_box.pack(side="left")
        self.untested_btn = ttk.Button(row, text="Only untested", command=lambda: self.pick(self._untested()))
        self.untested_btn.pack(side="right")

        bottom = ttk.Frame(box, style="Plain.TFrame")
        bottom.pack(side="bottom", fill="x", pady=(px(8), 0))
        ttk.Button(bottom, text="Close", command=self.close).pack(side="right")
        self.start_btn = ttk.Button(bottom, style="Accent.TButton", command=self.start)
        self.stop_btn = ttk.Button(bottom, text="Stop", style="Danger.TButton", command=self.stop)
        self.save_btn = ttk.Button(bottom, command=self.save)
        self.message = ttk.Label(box, style="Muted.TLabel", justify="left")
        ui.wrap(self.message, box)
        self.message.pack(side="bottom", anchor="w", pady=(px(4), 0))
        self.detail = ttk.Label(box, style="Muted.TLabel", justify="left")
        ui.wrap(self.detail, box)
        self.detail.pack(side="bottom", anchor="w", pady=(px(4), 0))
        self.conclusion = ttk.Label(box, style="Head.TLabel", justify="left")
        ui.wrap(self.conclusion, box)
        self.conclusion.pack(side="bottom", anchor="w", pady=(px(8), 0))
        self.table = ui.Table(box, [
            ("size", "Context", 85, "e", False), ("settings", "Settings", 180, "w", True),
            ("result", "Result", 260, "w", True), ("read", "Reading", 75, "e", False),
            ("speed", "Tok/s when full", 120, "e", False), ("when", "Tested", 100, "w", False)],
            px, height=6, on_tick=self.toggle, on_select=self._selected, tick_box_only=True,
            on_tick_all=lambda on: self.pick(self.sizes if on else ()))
        self.table.pack(fill="both", expand=True)
        self._pick_model()

    # ---- what to test ----

    @property
    def model(self):
        return next(m for m in self.models if m.name == self.name.get())

    def _results(self) -> dict[int, dict]:
        return full_context.by_size(self.app.full_results, self.model)

    def _settings_at(self, size: int) -> dict:
        app, name = self.app, self.name.get()
        return full_context.options_at(size, app.tuning.get(name), app.measured.get(name), app.hardware)

    def _pick_model(self):
        self.model_box.selection_clear()
        limit = self.model.context_length or tuning.CONTEXTS[-1]
        for field in self.range_boxes:
            field.configure(values=[size for size in tuning.CONTEXTS if size < limit] + [limit])
        self.first.set(min(FIRST, limit))
        self.last.set(min(LAST, limit))
        self.status, self.sizes = {}, []
        self._say("")
        self._set_range()
        best = full_context.largest(self._results())[1]
        if best:
            self.table.select(str(best))

    def _set_range(self) -> bool:
        """List the sizes of the chosen range. Returns whether it is a usable one."""
        if self.busy:
            return False
        try:
            ends = [tuning.clean({"num_ctx": var.get().replace(",", "")}).get("num_ctx")
                    for var in (self.first, self.last)]
            sizes = full_context.sizes_between(*ends, self.model.context_length)
        except ValueError as e:
            self._say(str(e), ui.ERR)
            return False
        if sizes != self.sizes:
            self.sizes = sizes
            self.chosen = self._untested()
            self._say("")
        self._draw()
        return True

    def _untested(self) -> set[int]:
        return set(self.sizes) - set(self._results())

    def toggle(self, row_id):
        if row_id and int(row_id) in self.sizes:
            self.pick(self.chosen ^ {int(row_id)})

    def pick(self, sizes):
        if not self.busy:
            self.chosen = set(sizes)
            self._draw()

    # ---- on screen ----

    def _draw(self):
        if not self.winfo_exists():
            return
        results, rows = self._results(), []
        best = full_context.largest(results)[0]
        for size in sorted({*self.sizes, *results}):  # earlier results outside the range are shown too
            result = results.get(size)
            text, tag = full_context.verdict(result) if result else ("Not tested", "muted")
            if tag == "best" and size != best:
                tag = ""  # only the largest one stands out
            text, tag = self.status.get(size, (text, tag))
            read, speed = (result["read_seconds"], result["reply_speed"]) if result else (None, None)
            rows.append({
                "id": str(size), "on": size in self.chosen if size in self.sizes else None, "tags": (tag,) if tag else (),
                "sort": {"size": size, "read": read, "speed": speed, "when": result["when"] if result else None},
                "cells": {"size": f"{size:,}", "result": text,
                          "settings": tuning.describe(result["options"] if result else self._settings_at(size)),
                          "read": fmt_duration(read) if read else "—", "speed": f"{speed:.1f}" if speed else "—",
                          "when": tuning.fmt_day(result["when"]) if result else "—"}})
        self.table.set_rows(rows)
        self.conclusion.configure(text=full_context.conclude(results))
        count = len(self.chosen)
        self.start_btn.configure(text=f"Test {count} size{'' if count == 1 else 's'}" if count
                                 else "Tick a size to start", state="normal" if count else "disabled")
        self._selected()

    def _selected(self):
        if not hasattr(self, "table"):
            return  # still being built
        row = self.table.selected()
        result = self._results().get(int(row)) if row else None
        self.detail.configure(text=f"{int(row):,}: {full_context.explain(result)}" if result else "")
        good = result and full_context.works(result) and result["options"] != self.app.tuning.get(self.name.get())
        self.savable = result["options"] if good else None
        if good:
            self.save_btn.configure(text=f"Apply {int(row):,}")
        ui.show_buttons([self.start_btn, self.stop_btn, self.save_btn],
                        {self.stop_btn} if self.busy else {self.start_btn, self.save_btn} if good
                        else {self.start_btn}, side="left", padx=(0, self.app.px(6)))

    def _say(self, text, color=ui.MUTED):
        if self.winfo_exists():
            self.message.configure(text=text, foreground=color)

    def _enable(self, on: bool):
        self.model_box.configure(state="readonly" if on else "disabled")
        for widget in (*self.range_boxes, self.skip_box, self.untested_btn):
            widget.configure(state="normal" if on else "disabled")

    # ---- testing ----

    def start(self):
        if not self._set_range() or not self.chosen:
            return
        problem = self.app.busy_reason()
        if problem:
            self._say(problem, ui.WARN)
            return
        jobs = [self._settings_at(size) for size in sorted(self.chosen)]
        self.busy = True
        self.stop_event.clear()
        self.app.set_running(True)
        self._enable(False)
        self.stop_btn.configure(state="normal")
        self.status = {options["num_ctx"]: ("Waiting", "") for options in jobs}
        self._draw()
        threading.Thread(target=self._work, args=(self.model, jobs, self.skip.get()), daemon=True).start()

    def _work(self, model, jobs, skip):
        """Runs in a worker thread, so everything on screen goes through app.call."""
        call, started, done, error = self.app.call, time.monotonic(), 0, ""

        def store(result):
            nonlocal done
            done += 1
            call(lambda: self._store(model, result))
        try:
            full_context.run_sizes(
                self.host, model, jobs, store, skip_after_failure=skip, should_stop=self.stop_event.is_set,
                on_status=lambda size, text: call(lambda: self._progress(size, text)))
        except Exception as e:  # whatever happens, the app must not stay busy
            error = str(e)
        call(lambda: self._finished(done, len(jobs), time.monotonic() - started, error))

    def _progress(self, size, text):
        if self.winfo_exists():
            self.status[size] = ("Testing…", "active")
            self._draw()
            self.table.select(str(size))
            if not self.stop_event.is_set():
                self._say(f"{size:,}: {text}…")

    def _store(self, model, result):
        self.status.pop(result["options"]["num_ctx"], None)
        self.chosen.discard(result["options"]["num_ctx"])
        self.app.store_full_result(model.name, result)
        self._draw()

    def _finished(self, done, total, seconds, error):
        self.busy = False
        self.app.set_running(False)
        stopped = self.stop_event.is_set()
        text = f"{'Stopped. ' if stopped else ''}Tested {done} of {total} sizes in {fmt_duration(seconds)}."
        if error:
            text += f" It ended early: {error}"
        elif done < total and not stopped:
            text += " Larger ones were skipped after one failed."
        if not self.winfo_exists():
            self.app.notify(text, "info")
            return
        self.status = {}
        self._enable(True)
        self._draw()
        best = full_context.largest(self._results())[1]
        if best:
            self.table.select(str(best))
        self._say(text, ui.ERR if error else ui.WARN if stopped else ui.OK)

    def stop(self):
        self.stop_event.set()
        self.stop_btn.configure(state="disabled")
        self._say("Stopping…", ui.WARN)

    def save(self):
        if self.savable:
            self.app.apply_settings({self.name.get(): self.savable}, self._applied)

    def _applied(self, names):
        if self.winfo_exists():
            self._draw()
            self._say(f"Applied to {', '.join(names)}. Every program now uses this context.", ui.OK)

    def close(self):
        if self.busy and not self.stop_event.is_set() and not messagebox.askyesno(
                "Test running", "Stop and close? Sizes already tested keep their results.", parent=self):
            return
        self.stop_event.set()  # the worker then frees the app
        self.destroy()
