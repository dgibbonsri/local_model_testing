#!/usr/bin/env python
"""Local Model Manager: desktop app to install, benchmark and tune local models.

Run with:  python launcher.py   (or double-click launch.bat / run ./launch.sh)
"""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from model_testing import catalog, programs, tuning, ui
from model_testing.html_report import collect_ollama_settings, command_note, fmt_long_input
from model_testing.autotune_dialog import AutoTuneDialog
from model_testing.metrics import (
    best_picks, change_percent, current_smartness, fmt_gpu, fmt_seconds, fmt_size_gb, fmt_spread,
    gpu_percent, noise_percent, prompt_ids, repeat_noise)
from model_testing.models_page import ModelsPage
from model_testing.pi_page import PiPage
from model_testing.ollama_client import Cancelled, list_models, OllamaError, show_model
from model_testing.questions import CATEGORIES, PROMPTS
from model_testing.report import (
    current_html, list_reports, load_report, save_note, benchmark_time, write_reports)
from model_testing.runner import count_steps, run_model

DEFAULT_HOST = "http://localhost:11434"
ALL_BENCHMARKS, ALL_MODELS = "All benchmarks", "All models"
UNREADABLE = (OSError, ValueError, KeyError, TypeError, AttributeError)


def fmt_speed(value) -> str:
    return f"{value:.1f}" if isinstance(value, (int, float)) else "—"


def fmt_change(percent) -> str:
    if percent is None:
        return "—"
    return "0%" if abs(percent) < 0.5 else f"{percent:+.0f}%"


def fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} s"
    minutes = round(seconds / 60)
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60} min"


def open_path(path: str) -> None:
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa: S606 - intentional, local file
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])


APP_NAME = "Local Model Manager"
NO_RECOMMENDATION = tuning.Recommendation({}, "")


class LauncherApp(tk.Tk):
    out_dir = os.path.join(ROOT, "results")
    tuning_path = os.path.join(ROOT, "tuning.json")
    measured_path = os.path.join(ROOT, "autotune.json")
    settings_path = os.path.join(ROOT, "settings.json")
    offline_dir = os.path.join(ROOT, "offline_models")  # until another folder is chosen
    open_path = staticmethod(open_path)

    def __init__(self):
        super().__init__(className="Local-model-manager")
        self.title(APP_NAME)
        # Fonts follow the display's DPI, so sizes given in pixels have to as well.
        self.ui_scale = max(1.0, self.winfo_fpixels("1i") / 96.0)
        width = min(self.px(1120), int(self.winfo_screenwidth() * 0.95))
        height = min(self.px(800), int(self.winfo_screenheight() * 0.88))
        self.geometry(f"{width}x{height}")
        self.minsize(min(self.px(980), width), min(self.px(680), height))
        ui.apply_theme(self, self.ui_scale)

        self.events: queue.Queue = queue.Queue()  # worker threads -> main thread
        self.models = []           # installed models (ModelInfo)
        self.included = {}         # model name -> ticked on the Benchmarks page?
        self.live = {}             # model name -> status text during a benchmark
        self.host = DEFAULT_HOST   # host the model list came from
        self.shown = {}            # (host, refresh, model) -> Ollama's description of the model
        self.refresh_id = 0        # so a slow, outdated reply is ignored
        self.running = False
        self.stop_event = threading.Event()
        self.reports = {}          # benchmark folder -> loaded report, newest first
        self.report_labels = {}    # picker label -> benchmark folder
        self.report = None         # benchmark of the row selected on the Results page
        self.board_runs = {}       # Results row -> (benchmark folder, summary)
        self.hardware = tuning.detect_hardware()
        self.tuning = {}           # model name -> {option: value}
        self.measured = tuning.load_measured(self.measured_path)  # model name -> auto-tune result
        self.recommended = {}      # model name -> tuning.Recommendation
        self.settings_items = {}   # server setting name -> details

        self._build_ui()
        try:
            self.tuning = tuning.load_tuning(self.tuning_path)
        except ValueError as e:
            self.notify(f"Tuning settings ignored. {e}", "warn")
        self.reload_reports()
        self.load_server_settings()
        self.refresh_models()
        self.protocol("WM_DELETE_WINDOW", self.quit_app)
        self.bind("<F5>", lambda _e: self.refresh_models())
        self.bind("<Control-Return>", lambda _e: self.start_run())
        self._poll_events()

    def px(self, size: float) -> int:
        return int(size * self.ui_scale)

    # ================ layout ================

    def _build_ui(self):
        px = self.px
        header = ttk.Frame(self, padding=(px(16), px(12), px(16), px(8)))
        header.pack(fill="x")
        ttk.Label(header, text=APP_NAME, style="Title.TLabel").pack(side="left", padx=(0, px(14)))
        self.nav = {}
        for key, label in (("run", "Benchmarks"), ("results", "Results"), ("tuning", "Tuning"),
                           ("models", "Models"), ("pi", "Pi")):
            btn = ttk.Button(header, text=label, width=ui.button_width(self, label),
                             command=lambda k=key: self.show_page(k))
            btn.pack(side="left", padx=(0, px(4)))
            self.nav[key] = btn
        self.refresh_btn = ttk.Button(header, text="Refresh", width=8, command=self.refresh_models)
        self.refresh_btn.pack(side="right")
        self.host_var = tk.StringVar(value=DEFAULT_HOST)
        entry = ttk.Entry(header, textvariable=self.host_var, width=19)
        entry.pack(side="right", padx=px(8))
        entry.bind("<Return>", lambda _e: self.refresh_models())
        ttk.Label(header, text="Ollama", style="BgMuted.TLabel").pack(side="right")
        self.dot = ttk.Label(header, text="●", foreground=ui.MUTED)
        self.dot.pack(side="right", padx=(0, px(6)))

        self.status = ttk.Label(self, text="", style="BgMuted.TLabel",
                                padding=(px(16), px(4), px(16), px(8)))
        self.status.pack(side="bottom", fill="x")

        body = ttk.Frame(self, padding=(px(16), px(4), px(16), 0))
        body.pack(fill="both", expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.pages = {}
        for key, build in (("run", self._build_run), ("results", self._build_results),
                           ("tuning", self._build_tuning), ("models", self._build_models),
                           ("pi", self._build_pi)):
            page = ttk.Frame(body)
            page.grid(row=0, column=0, sticky="nsew")
            build(page)
            self.pages[key] = page
        self.show_page("run")

    def show_page(self, key: str):
        self.page = key
        self.pages[key].tkraise()
        for name, btn in self.nav.items():
            btn.configure(style="NavOn.TButton" if name == key else "Nav.TButton")
        if key == "pi":
            self.pi_page.refresh()  # Pi may have changed its files

    def _build_models(self, page):
        self.models_page = ModelsPage(page, self)
        self.models_page.pack(fill="both", expand=True)

    def _build_pi(self, page):
        self.pi_page = PiPage(page, self)
        self.pi_page.pack(fill="both", expand=True)

    def call(self, function):
        """Run something on the main thread; safe to use from worker threads."""
        self.events.put(("call", function))

    def _on_call(self, function):
        function()

    def busy_reason(self) -> str | None:
        """Why a speed test can't start now, if it can't."""
        if self.running:
            return "Another test is running. Wait for it or stop it first."
        if self.models_page.pulling:
            return "A model is downloading, which would slow the test. Wait for it or stop it."
        if self.pi_page.working:
            return "Pi is being changed, which would slow the test. Wait for it or stop it."
        return None

    def set_running(self, on: bool):
        self.running = on
        state = "disabled" if on else "normal"
        self.run_btn.configure(state=state)
        self.refresh_btn.configure(state=state)
        if not on:
            self._update_run_summary()

    def notify(self, text: str, kind: str = "info"):
        """Show a message in the status bar."""
        colors = {"info": ui.MUTED, "ok": ui.OK, "warn": ui.WARN, "error": ui.ERR}
        self.status.configure(text=" ".join(text.split())[:220], foreground=colors[kind])

    def _button_row(self, parent, buttons):
        row = ttk.Frame(parent, style="Plain.TFrame")
        for text, command, *style in buttons:
            ttk.Button(row, text=text, command=command,
                       style=style[0] if style else "TButton").pack(side="left",
                                                                    padx=(0, self.px(6)))
        return row

    # ---------------- Benchmarks page ----------------

    def _build_run(self, page):
        px = self.px
        # Bottom parts are packed first, so the model table is what shrinks.
        bar = ui.card(page, px=px)
        bar.outer.pack(side="bottom", fill="x", pady=(px(10), 0))
        self.run_btn = ttk.Button(bar, text="▶  Run benchmark", style="Accent.TButton",
                                  command=self.start_run)
        self.run_btn.pack(side="left")
        self.stop_btn = ttk.Button(bar, text="Stop", style="Danger.TButton",
                                   command=self.stop_run, state="disabled")
        self.stop_btn.pack(side="left", padx=px(8))
        self.log_btn = ttk.Button(bar, text="Show log", command=self.toggle_log)
        self.log_btn.pack(side="right")
        progress = ttk.Frame(bar, style="Plain.TFrame")
        progress.pack(side="left", fill="x", expand=True, padx=px(10))
        self.progress_label = ttk.Label(progress, text="", style="Muted.TLabel")
        self.progress_label.pack(anchor="w")
        self.progress = ttk.Progressbar(progress, maximum=1.0)
        self.progress.pack(fill="x", pady=(px(4), 0))

        self.log_card = ui.card(page, "Log", px)
        self.log = ui.text_box(self.log_card, self, height=6, mono=True)
        self.log.outer.pack(fill="both", expand=True)

        options = ui.card(page, "Options", px)
        options.outer.pack(side="bottom", fill="x", pady=(px(10), 0))
        self.runs_var, self.timeout_var = tk.StringVar(value="3"), tk.StringVar(value="180")
        self.prompt_var = {}
        first = ttk.Frame(options, style="Plain.TFrame")
        first.pack(fill="x")
        ttk.Label(first, text="Prompts", style="Muted.TLabel").pack(side="left", padx=(0, px(8)))
        for p in PROMPTS:
            var = self.prompt_var[p["id"]] = tk.BooleanVar(value=True)
            var.trace_add("write", lambda *_: self._update_run_summary())
            ttk.Checkbutton(first, text=p["label"], variable=var).pack(side="left",
                                                                       padx=(0, px(14)))
        ttk.Label(first, text="Runs per prompt", style="Muted.TLabel").pack(side="left",
                                                                            padx=(px(10), px(6)))
        ttk.Spinbox(first, from_=1, to=20, width=4, textvariable=self.runs_var).pack(side="left")
        self.runs_var.trace_add("write", lambda *_: self._update_run_summary())
        ttk.Label(first, text="Timeout (s)", style="Muted.TLabel").pack(side="left",
                                                                        padx=(px(16), px(6)))
        ttk.Spinbox(first, from_=10, to=3600, increment=10, width=6,
                    textvariable=self.timeout_var).pack(side="left")
        second = ttk.Frame(options, style="Plain.TFrame")
        second.pack(fill="x", pady=(px(8), 0))
        self.note_var = tk.StringVar()
        ttk.Entry(second, textvariable=self.note_var, width=18).pack(side="right")
        ttk.Label(second, text="Note", style="Muted.TLabel").pack(side="right", padx=px(6))
        self.use_tuning_var = tk.BooleanVar(value=True)
        self.smartness_var = tk.BooleanVar(value=False)
        self.long_var = tk.BooleanVar(value=True)
        self.stop_on_error_var = tk.BooleanVar(value=False)
        self.verbose_var = tk.BooleanVar(value=True)
        for text, var in (("My tuning settings", self.use_tuning_var),
                          ("Long input", self.long_var),
                          ("Smartness (slow)", self.smartness_var),
                          ("Stop on error", self.stop_on_error_var),
                          ("Detailed log", self.verbose_var)):
            ttk.Checkbutton(second, text=text, variable=var).pack(side="left", padx=(0, px(14)))
        for var in (self.use_tuning_var, self.smartness_var, self.long_var):
            var.trace_add("write", lambda *_: self._draw_models())

        models = ui.card(page, px=px)
        models.outer.pack(fill="both", expand=True)
        top = ttk.Frame(models, style="Plain.TFrame")
        top.pack(fill="x", pady=(0, px(6)))
        ttk.Label(top, text="Models to test", style="Head.TLabel").pack(side="left")
        self.run_summary = ttk.Label(top, text="", style="Muted.TLabel")
        self.run_summary.pack(side="left", padx=px(12))
        ttk.Button(top, text="None", command=lambda: self.include_all(False)).pack(side="right")
        ttk.Button(top, text="All", command=lambda: self.include_all(True)).pack(
            side="right", padx=px(6))
        self.model_table = ui.Table(models, [
            ("on", "", 40, "center", False), ("name", "Model", 170, "w", True),
            ("good", "Good for", 125, "w", False), ("can", "Can do", 200, "w", False),
            ("fits", "Runs on", 90, "w", False), ("settings", "Settings", 150, "w", True),
            ("last", "Last tok/s", 80, "e", False), ("status", "Status", 130, "w", True),
            ("size", "Size (GB)", 75, "e", False), ("params", "Params", 65, "e", False)], px)
        self.model_table.pack(fill="both", expand=True)
        tree = self.model_table.tree
        tree.bind("<ButtonRelease-1>", self._click_model)
        tree.bind("<space>", lambda _e: self.toggle_model(self.model_table.selected()))

    def toggle_log(self):
        if self.log_card.outer.winfo_manager():
            self.log_card.outer.pack_forget()
            self.log_btn.configure(text="Show log")
        else:
            self.log_card.outer.pack(side="bottom", fill="both", pady=(self.px(10), 0),
                                     before=self.model_table.master.master)
            self.log_btn.configure(text="Hide log")

    def _click_model(self, event):
        tree = self.model_table.tree
        if tree.identify_region(event.x, event.y) == "cell":
            self.toggle_model(tree.identify_row(event.y))

    def toggle_model(self, name):
        if name and not self.running:
            self.included[name] = not self.included.get(name, True)
            self._draw_models()

    def include_all(self, on: bool):
        if not self.running:
            self.included = {m.name: on for m in self.models}
            self._draw_models()

    @staticmethod
    def _fits(rec) -> str:
        options, share = rec.options, rec.gpu_percent
        if share is not None:
            return "GPU" if share >= 99.5 else "GPU + CPU" if share > 0 else "CPU"
        if not options:
            return "—"
        if options.get("num_gpu") == 99:
            return "GPU"
        return "CPU" if options.get("num_gpu") == 0 else "GPU + CPU"

    def _draw_models(self):
        speeds, rows = self._latest_speeds(), []
        for m in self.models:
            on = self.included.get(m.name, True)
            options = self.tuning.get(m.name) if self.use_tuning_var.get() else None
            fits = self._fits(self.recommended.get(m.name, NO_RECOMMENDATION))
            if fits == "GPU + CPU" and not self.hardware.vram_bytes:
                fits = "CPU"
            status = self.live.get(m.name, "")
            rows.append({
                "id": m.name, "tags": () if on else ("muted",),
                "cells": {"on": "☑" if on else "☐", "name": m.name,
                          "size": fmt_size_gb(m.size_bytes), "params": m.parameter_size or "—",
                          "fits": fits, "settings": tuning.describe(options),
                          "last": fmt_speed(speeds.get(m.name)), "status": status,
                          "good": catalog.good_for(m.name),
                          "can": catalog.can_do(m.name, m.capabilities)},
                "sort": {"size": m.size_bytes, "last": speeds.get(m.name)}})
        self.model_table.set_rows(rows)
        self._update_run_summary()

    def _selected_models(self):
        return [m for m in self.models if self.included.get(m.name, True)]

    def _update_run_summary(self):
        if self.running:
            return
        chosen = self._selected_models()
        prompts = [k for k, v in self.prompt_var.items() if v.get()]
        try:
            runs = max(1, int(self.runs_var.get()))
        except ValueError:
            runs = 1
        total = len(chosen) * count_steps(prompts, runs, self.smartness_var.get(),
                                          self.long_var.get())
        self.run_summary.configure(text=f"{len(chosen)} of {len(self.models)} selected")
        self.progress_label.configure(
            text=f"Ready: {len(chosen)} models, {total} requests" if chosen and prompts
            else "Pick at least one model and one prompt")

    # ---------------- Results page ----------------

    def _build_results(self, page):
        px = self.px
        top = ttk.Frame(page)
        top.pack(fill="x", pady=(0, px(10)))
        ttk.Label(top, text="Benchmark", style="BgMuted.TLabel").pack(side="left", padx=(0, px(8)))
        self.report_picker = ttk.Combobox(top, state="readonly", width=44)
        self.report_picker.pack(side="left")
        self.report_picker.bind("<<ComboboxSelected>>", lambda _e: self._pick_benchmark())
        ttk.Label(top, text="Model", style="BgMuted.TLabel").pack(side="left", padx=px(8))
        self.model_picker = ttk.Combobox(top, state="readonly", width=20)
        self.model_picker.pack(side="left")
        self.model_picker.bind("<<ComboboxSelected>>", lambda _e: self._pick_model())
        self.html_btn = ttk.Button(top, text="Open HTML report", style="Accent.TButton",
                                   command=self.open_report)
        self.html_btn.pack(side="right")
        self.folder_btn = ttk.Button(top, text="Open folder", command=self.open_folder)
        self.folder_btn.pack(side="right", padx=px(8))

        picks = ttk.Frame(page)
        picks.pack(fill="x", pady=(0, px(10)))
        self.pick_labels = []
        for i in range(4):
            picks.columnconfigure(i, weight=1, uniform="pick")
            box = ui.card(picks, px=px)
            box.outer.configure(padding=(px(12), px(8)))
            box.outer.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else px(8), 0))
            labels = [ttk.Label(box, style=style) for style in
                      ("Muted.TLabel", "Head.TLabel", "Muted.TLabel")]
            for label in labels:
                label.pack(anchor="w")
            labels[2].configure(font=self.fonts["small"], wraplength=px(215))
            self.pick_labels.append(labels)

        panes = ttk.Panedwindow(page, orient="vertical")
        panes.pack(fill="both", expand=True)
        board = ui.card(panes, px=px)
        self.board_title = ttk.Label(board, style="Head.TLabel")
        self.board_title.pack(anchor="w", pady=(0, px(6)))
        self.board = ui.Table(board, [
            ("model", "Model", 170, "w", True), ("when", "Tested", 120, "w", False),
            ("settings", "Settings", 165, "w", False),
            ("speed", "Tok/s", 60, "e", False), ("bar", "", 100, "w", False),
            ("change", "Change", 70, "e", False), ("smart", "Smartness", 85, "e", False),
            ("sanity", "Sanity", 65, "e", False), ("size", "Size (GB)", 85, "e", False),
            ("warmup", "Warmup (s)", 95, "e", False), ("released", "Released", 110, "w", False),
            ("country", "Country", 100, "w", False), ("gpu", "On GPU", 70, "e", False),
            ("long", "Long input (s)", 105, "e", False), ("note", "Note", 170, "w", False),
            ("server", "Server settings", 270, "w", False),
            ("good", "Good for", 125, "w", False), ("can", "Can do", 200, "w", False)],
            px, height=7, on_select=self._show_result)
        # Packed before the table so a small window shrinks the table, not the note.
        self.board_note = ttk.Label(board, style="Muted.TLabel", font=self.fonts["small"])
        self.board_note.pack(side="bottom", anchor="w", pady=(px(6), 0))
        self.board.pack(fill="both", expand=True)
        detail = ui.card(panes, px=px)
        tabs = ttk.Frame(detail, style="Plain.TFrame")
        tabs.pack(fill="x", pady=(0, px(6)))
        self.detail_nav = {}
        for key, label in (("text", "Details"), ("chart", "Speed over time")):
            self.detail_nav[key] = ttk.Button(tabs, text=label,
                                              command=lambda k=key: self.show_detail(k))
            self.detail_nav[key].pack(side="left", padx=(0, px(4)))
        self.note_btn = ttk.Button(tabs, text="Edit note…", command=self.edit_note)
        self.note_btn.pack(side="right")
        self.detail = ui.text_box(detail, self, height=9)
        self.chart = ui.SpeedChart(detail, self, px)
        self.show_detail("text")
        panes.add(board.outer, weight=3)
        panes.add(detail.outer, weight=2)

    def reload_reports(self):
        """Read saved benchmarks again, keeping the current view if it still exists."""
        listed = list_reports(self.out_dir)
        loaded = {}
        for _, path in listed:
            try:
                loaded[path] = self.reports.get(path) or load_report(path)
            except UNREADABLE:
                continue
        self.reports = loaded
        self.report_labels = {label: path for label, path in listed if path in loaded}
        labels = [ALL_BENCHMARKS, *self.report_labels] if loaded else []
        models = sorted({s["model"] for r in loaded.values() for s in r["summaries"]},
                        key=str.lower)
        self.report_picker.configure(values=labels)
        self.model_picker.configure(values=[ALL_MODELS, *models])
        if self.report_picker.get() not in labels:
            self.report_picker.set(ALL_BENCHMARKS if labels else "No saved benchmarks yet")
        if self.model_picker.get() not in models:
            self.model_picker.set(ALL_MODELS)
        self._draw_picks()
        self._draw_results()
        self.models_page.refresh()  # it shows the newest speeds

    def show_detail(self, key: str):
        self.detail.outer.pack_forget()
        self.chart.pack_forget()
        (self.chart if key == "chart" else self.detail.outer).pack(fill="both", expand=True)
        for name, btn in self.detail_nav.items():
            btn.configure(style="NavOn.TButton" if name == key else "Nav.TButton")

    def _draw_picks(self):
        """Best model per job, among installed models if the list is known."""
        installed = {m.name for m in self.models}
        picks = best_picks([s for r in self.reports.values() for s in r["summaries"]
                            if not installed or s["model"] in installed])
        for labels, p in zip(self.pick_labels, picks):
            for label, text in zip(labels, (p["job"], p["model"] or "—", p["why"])):
                label.configure(text=text)

    def _draw_chart(self):
        """Every benchmark's speeds, for runs with the same prompts as the selected one."""
        _, chosen = self.board_runs.get(self.board.selected()) or (None, None)
        if not chosen:
            self.chart.show([], {}, None)
            return
        # A failed run has no prompts of its own: use the model's newest good run.
        wanted = prompt_ids(chosen) or next(
            (prompt_ids(s) for r in self.reports.values() for s in r["summaries"]
             if s["model"] == chosen["model"] and s["prompts"]), frozenset())
        benchmarks, series = [], {}
        for path, report in reversed(self.reports.items()):
            runs = [s for s in report["summaries"]
                    if s["overall_median_tokens_per_sec"] and prompt_ids(s) == wanted]
            if not runs:
                continue
            for s in runs:
                details = tuning.describe(s["tuning"])
                if report["note"]:
                    details += f"\n{report['note']}"
                series.setdefault(s["model"], {})[len(benchmarks)] = (
                    s["overall_median_tokens_per_sec"], details)
            benchmarks.append(f"{benchmark_time(path):%b %d %H:%M}")
        self.chart.show(benchmarks, series, chosen["model"])

    def edit_note(self):
        if not self.report:
            return
        path = self.report["dir"]
        note = simpledialog.askstring(
            "Benchmark note", f"Note for the benchmark of {benchmark_time(path):%Y-%m-%d %H:%M}, for example "
            "what you changed:", initialvalue=self.report["note"], parent=self)
        if note is None:
            return
        try:
            save_note(path, note)
        except UNREADABLE as e:
            self.notify(f"Could not save the note. {e}", "error")
            return
        self.report["note"] = " ".join(note.split())
        self._draw_results()

    def _pick_benchmark(self):
        self.model_picker.set(ALL_MODELS)
        self._draw_results()

    def _pick_model(self):
        # One model in one benchmark is a single row; its runs in every benchmark are worth comparing.
        self.report_picker.set(ALL_BENCHMARKS if self.reports else "No saved benchmarks yet")
        self._draw_results()

    def _latest_speeds(self) -> dict:
        speeds = {}
        for report in self.reports.values():  # newest first
            for s in report["summaries"]:
                if s["overall_median_tokens_per_sec"] is not None:
                    speeds.setdefault(s["model"], s["overall_median_tokens_per_sec"])
        return speeds

    def _earlier_run(self, path, summary):
        """(report, summary) of the model's last run before `path` with the same prompts."""
        paths = list(self.reports)
        for older in paths[paths.index(path) + 1:]:
            for s in self.reports[older]["summaries"]:
                if (s["model"] == summary["model"] and s["overall_median_tokens_per_sec"]
                        and prompt_ids(s) == prompt_ids(summary)):
                    return self.reports[older], s
        return None

    def _change(self, path, summary):
        """(earlier run, change in %, is it within normal variation?), or None."""
        earlier = self._earlier_run(path, summary)
        change = change_percent(summary, earlier[1]) if earlier else None
        if change is None:
            return None
        history = [(s, r["server_settings"]) for r in reversed(self.reports.values())
                   for s in r["summaries"] if s["model"] == summary["model"]]
        return earlier, change, abs(change) <= noise_percent(summary, earlier[1],
                                                             repeat_noise(history))

    def _draw_results(self):
        only = self.report_labels.get(self.report_picker.get())
        model = self.model_picker.get()
        shown = [(path, s) for path, report in self.reports.items() if only in (None, path)
                 for s in report["summaries"] if model in (ALL_MODELS, s["model"])]
        if only:
            self.board_title.configure(text="Leaderboard")
            columns = ("model", "settings", "speed", "bar", "change", "smart", "gpu", "long",
                       "good", "can", "sanity", "size", "warmup", "released", "country")
            note = ("Click a heading to sort. Change compares with the model's last earlier run "
                    "with the same prompts; ≈ means it could be chance.")
        else:
            self.board_title.configure(text="All runs" if model == ALL_MODELS
                                       else f"All runs of {model}")
            columns = ("model", "when", "settings", "speed", "bar", "change", "smart", "gpu", "long",
                       "good", "can", "note", "server")
            note = ("Newest run of each model first. Change compares with the run before it with "
                    "the same prompts; ≈ means it could be chance. Green = its fastest run.")
            shown.sort(key=lambda run: run[1]["model"].lower())  # keeps newest first per model
        self.board.show_columns(columns)
        self.board_note.configure(text=note)

        top_speed = max((s["overall_median_tokens_per_sec"] or 0 for _, s in shown), default=0)
        # Speeds only compare fairly between the same prompts, so "fastest" is per prompt set.
        groups = {}
        for _, s in shown:
            if s["overall_median_tokens_per_sec"]:
                key = None if only else (s["model"], prompt_ids(s))
                groups.setdefault(key, []).append(s["overall_median_tokens_per_sec"])
        self.board_runs = {}
        rows = []
        for path, s in shown:
            speed, compared = s["overall_median_tokens_per_sec"], self._change(path, s)
            change = compared[1] if compared else None
            peers = groups.get(None if only else (s["model"], prompt_ids(s)), [])
            best = speed and speed == max(peers) and (only or len(peers) > 1)
            smart, server = s["smartness_accuracy"], self.reports[path]["server_settings"]
            comparable = current_smartness(s)
            row_id = f"{path}|{s['model']}"
            self.board_runs[row_id] = (path, s)
            rows.append({
                "id": row_id,
                "tags": ("error",) if s["error"] else ("best",) if best else (),
                "cells": {
                    "model": s["model"], "when": f"{benchmark_time(path):%Y-%m-%d %H:%M}",
                    "settings": tuning.describe(s["tuning"]),
                    "server": tuning.describe_server(server),
                    "speed": "failed" if s["error"] else fmt_speed(speed),
                    "bar": "━" * max(1, round(speed / top_speed * 11)) if speed else "",
                    "change": ("≈ " if compared and compared[2] else "") + fmt_change(change),
                    "smart": "—" if smart is None else f"{smart:.0f}%" if comparable is not None
                    else f"{smart:.0f}% old",
                    "gpu": fmt_gpu(s["memory"]), "long": fmt_long_input(s["long_input"]),
                    "note": self.reports[path]["note"],
                    "sanity": f"{s['sanity_pass_count']}/{s['total_runs']}"
                    if s["total_runs"] else "—",
                    "size": fmt_size_gb(s["size_bytes"]), "warmup": fmt_seconds(s["warmup_ms"]),
                    "released": s["release_date"] or "—", "country": s["country"] or "—",
                    "good": catalog.good_for(s["model"]),
                    "can": catalog.can_do(s["model"], s["capabilities"])},
                "sort": {"when": benchmark_time(path).timestamp(), "speed": speed, "bar": speed, "change": change,
                         "smart": comparable, "gpu": gpu_percent(s["memory"]),
                         "long": s["long_input"]["total_ms"] if s["long_input"] else None,
                         "sanity": s["sanity_pass_rate"],
                         "size": s["size_bytes"], "warmup": s["warmup_ms"], "released":
                         s["release_date"].lstrip("~") if s["release_date"] else None}})
        self.board.set_rows(rows)

    def _show_result(self):
        path, s = self.board_runs.get(self.board.selected()) or (None, None)
        self.report = self.reports.get(path)
        state = "normal" if s else "disabled"
        self.html_btn.configure(state=state)
        self.folder_btn.configure(state=state)
        self.note_btn.configure(state=state)
        self._draw_chart()
        if not s:
            ui.set_text(self.detail, [("Run a benchmark to see results here.", "muted")])
            return
        name, ctx = s["model"], s["context_length"]
        speed, compared = s["overall_median_tokens_per_sec"], self._change(path, s)
        facts = [s["developer"], s["country"], s["parameter_size"], s["quantization"],
                 f"{ctx:,} token context" if isinstance(ctx, int) else None]
        parts = [(f"{name}   {benchmark_time(path):%Y-%m-%d %H:%M}\n", "head"), (" · ".join(f for f in facts if f) + "\n\n", "muted")]
        if s["error"]:
            parts.append((s["error"].strip() + "\n\n", "error"))
        if s["prompts"]:
            parts.append((f"{'Prompt':<24}{'Tok/s':>8}{'':>6}{'First token':>14}{'Total time':>13}"
                          f"{'Sanity':>9}\n", ("mono", "muted")))
        for p in s["prompts"]:
            parts.append((f"{p['label']:<24}{fmt_speed(p['median_eval_tokens_per_sec']):>8}"
                          f"{fmt_spread(p['spread_percent']):>6}"
                          f"{fmt_seconds(p['median_ttft_ms']) + ' s':>14}"
                          f"{fmt_seconds(p['median_latency_ms']) + ' s':>13}"
                          f"{str(p['sanity_pass_count']) + '/' + str(p['runs_completed']):>9}\n",
                          "mono"))
            if p.get("error"):
                parts.append((f"  {p['error']}\n", "error"))
        long_input = s["long_input"]
        if long_input and long_input["passed"]:
            parts.append((f"\nLong input: read {long_input['prompt_tokens']:,} tokens at "
                          f"{long_input['read_tokens_per_sec'] or 0:,.0f} tok/s, first word after "
                          f"{fmt_seconds(long_input['ttft_ms'])} s\n", None))
        elif long_input:
            parts.append((f"\nLong input: {long_input['reason']}\n", "warn"))
        if s["smartness_categories"]:
            parts.append(("Smartness: " + ", ".join(
                f"{CATEGORIES.get(c, c).lower()} {v:.0f}%"
                for c, v in s["smartness_categories"].items()) + "\n", None))
            if s["smartness_failed"]:
                parts.append(("Failed questions: " + "; ".join(
                    f"{t['id']} ({t['reason']})" for t in s["smartness_failed"]) + "\n", "muted"))
        elif s["smartness_accuracy"] is not None:
            parts.append((f"Smartness: {s['smartness_accuracy']:.0f}% on the old questions, not "
                          "comparable with new scores\n", "muted"))
        used = tuning.describe(s["tuning"])
        memory = s["memory"]
        server = tuning.describe_server(self.report["server_settings"])
        parts += [("\nSettings used: ", "muted"), (used + "\n", None),
                  ("Server settings: ", "muted"), (server + "\n", None)]
        if memory:
            parts += [("Memory: ", "muted"), (
                f"{memory['size_bytes'] / 1e9:.1f} GB loaded, {fmt_gpu(memory)} on the GPU, "
                f"{memory['context_length'] or 0:,} token context\n", None)]
        if compared:
            (old_report, old), change, noise = compared
            before = old["overall_median_tokens_per_sec"]
            parts += [(f"Run before ({benchmark_time(old_report['dir']):%Y-%m-%d %H:%M}): ", "muted"),
                      (f"{fmt_speed(before)} → {fmt_speed(speed)} tok/s "
                       f"({fmt_change(change)}" + (", could be chance)" if noise else ")"), None)]
            changes = [f"{label}{was} → {now}" for label, was, now in (
                ("", tuning.describe(old["tuning"]), used),
                ("server ", tuning.describe_server(old_report["server_settings"]), server))
                if was != now and "not recorded" not in (was, now)]
            parts.append((f", settings changed: {'; '.join(changes)}\n" if changes
                          else ", same model settings\n", None))
        if s["recommended"]:
            parts += [("Recommended then: ", "muted"),
                      (tuning.describe(s["recommended"]["options"]) + "\n", None),
                      (s["recommended"]["reason"], "muted")]
        ui.set_text(self.detail, parts)

    def open_report(self):
        if not self.report:
            return
        try:
            open_path(current_html(self.report["dir"]))
        except UNREADABLE as e:
            self.notify(f"Could not open the report. {e}", "error")

    def open_folder(self):
        if self.report:
            try:
                open_path(self.report["dir"])
            except OSError as e:
                self.notify(f"Could not open the folder. {e}", "error")

    # ---------------- Tuning page ----------------

    def _build_tuning(self, page):
        px = self.px
        tabs = ttk.Frame(page)
        tabs.pack(fill="x", pady=(0, px(8)))
        self.tuning_nav, self.tuning_views = {}, {}
        holder = ttk.Frame(page)
        holder.pack(fill="both", expand=True)
        holder.rowconfigure(0, weight=1)
        holder.columnconfigure(0, weight=1)
        for key, label, build in (("models", "Per model", self._build_model_tuning),
                                  ("server", "Server settings", self._build_server),
                                  ("help", "How to set these", self._build_help)):
            btn = ttk.Button(tabs, text=label, command=lambda k=key: self.show_tuning(k))
            btn.pack(side="left", padx=(0, px(4)))
            view = ttk.Frame(holder)
            view.grid(row=0, column=0, sticky="nsew")
            build(view)
            self.tuning_nav[key], self.tuning_views[key] = btn, view
        ttk.Label(tabs, text=self.hardware.describe(), style="BgMuted.TLabel",
                  font=self.fonts["small"]).pack(side="right")
        self.show_tuning("models")

    def show_tuning(self, key: str):
        self.tuning_views[key].tkraise()
        for name, btn in self.tuning_nav.items():
            btn.configure(style="NavOn.TButton" if name == key else "Nav.TButton")

    def _build_model_tuning(self, view):
        px = self.px
        edit = ui.card(view, px=px)
        edit.outer.pack(side="bottom", fill="x", pady=(px(10), 0))
        self.edit_title = ttk.Label(edit, text="", style="Head.TLabel")
        self.edit_title.grid(row=0, column=0, columnspan=3, sticky="w")
        self.edit_reason = ttk.Label(edit, text="", style="Muted.TLabel", wraplength=px(900))
        self.edit_reason.grid(row=1, column=0, columnspan=3, sticky="w", pady=(px(2), px(8)))
        self.tuning_vars, self.tuning_hints = {}, {}
        for row, (key, label, _lo, _hi, effect) in enumerate(tuning.OPTIONS, start=2):
            var = self.tuning_vars[key] = tk.StringVar()
            ttk.Label(edit, text=label, style="Card.TLabel").grid(row=row, column=0, sticky="w")
            field = ttk.Entry(edit, textvariable=var, width=10)
            field.grid(row=row, column=1, padx=px(12), pady=px(4))
            field.bind("<Return>", lambda _e: self.apply_tuning())
            about = ttk.Frame(edit, style="Plain.TFrame")
            about.grid(row=row, column=2, sticky="w")
            ttk.Label(about, text=effect, style="Muted.TLabel", font=self.fonts["small"]).pack(anchor="w")
            hint = self.tuning_hints[key] = ttk.Label(about, style="Card.TLabel", font=self.fonts["small"])
            hint.pack(anchor="w")
        self._button_row(edit, [
            ("Apply", self.apply_tuning, "Accent.TButton"),
            ("Auto-tune…", self.open_autotune),
            ("Use recommended", self.use_recommended),
            ("Reset to default", self.reset_tuning),
            ("Save as Ollama model…", self.save_tuned_model),
        ]).grid(row=9, column=0, columnspan=3, sticky="w", pady=(px(10), 0))

        table = ui.card(view, px=px)
        table.outer.pack(fill="both", expand=True)
        top = ttk.Frame(table, style="Plain.TFrame")
        top.pack(fill="x", pady=(0, px(6)))
        ttk.Label(top, text="Settings per model", style="Head.TLabel").pack(side="left")
        ttk.Button(top, text="Use recommended for all",
                   command=self.use_recommended_all).pack(side="right")
        self.tuning_table = ui.Table(table, [
            ("name", "Model", 170, "w", True),
            ("good", "Good for", 125, "w", False), ("can", "Can do", 200, "w", False),
            ("mine", "Your settings", 180, "w", True), ("rec", "Recommended", 180, "w", True),
            ("basis", "Based on", 140, "w", False), ("match", "", 120, "w", False)],
            px, height=5, on_select=self._show_tuning)
        self.tuning_table.pack(fill="both", expand=True)

    def _build_server(self, view):
        px = self.px
        detail = ui.card(view, px=px)
        detail.outer.pack(side="bottom", fill="x", pady=(px(10), 0))
        self.server_title = ttk.Label(detail, text="", style="Head.TLabel")
        self.server_title.pack(anchor="w")
        self.server_effect = ttk.Label(detail, style="Muted.TLabel", wraplength=px(1000))
        self.server_effect.pack(anchor="w", pady=(px(2), px(8)))
        self.server_cmd = ui.text_box(detail, self, height=4, mono=True)
        self.server_cmd.outer.pack(fill="x")
        self.server_buttons = self._button_row(detail, [
            ("Copy command", lambda: self._copy_setting(0), "Accent.TButton"),
            ("Copy undo command", lambda: self._copy_setting(1))])
        self.server_buttons.pack(anchor="w", pady=(px(8), 0))
        self.server_note = ttk.Label(detail, style="Muted.TLabel", font=self.fonts["small"],
                                     wraplength=px(1000))
        self.server_note.pack(anchor="w", pady=(px(8), 0))
        table = ui.card(view, "Ollama server settings (apply to every model)", px)
        table.outer.pack(fill="both", expand=True)
        self.server_table = ui.Table(table, [
            ("name", "Setting", 270, "w", False), ("value", "Current value", 170, "w", False),
            ("effect", "What it does", 480, "w", True)], px, height=5,
            on_select=self._show_setting)
        self.server_table.pack(fill="both", expand=True)

    def _build_help(self, view):
        box = ui.card(view, px=self.px)
        box.outer.pack(fill="both", expand=True)
        text = ui.text_box(box, self, mono=True)
        text.outer.pack(fill="both", expand=True)
        ui.set_text(text, [(line + "\n", "head" if line.isupper() or line.startswith("EVERY ")
                            else None) for line in tuning.HOW_TO.splitlines()])

    def load_server_settings(self):
        self.settings_items = {i["name"]: i for i in collect_ollama_settings()}
        self.server_note.configure(text=f"Paste the command into a terminal. {command_note()} "
                                        "The value is an example; edit it if you want another.")
        self.server_table.set_rows(
            {"id": name, "sort": {}, "tags": () if i["value"] else ("muted",),
             "cells": {"name": name, "value": i["value"] or "default", "effect": i["effect"]}}
            for name, i in self.settings_items.items())

    def _show_setting(self):
        item = self.settings_items.get(self.server_table.selected())
        if not item:
            return
        self.server_title.configure(text=item["name"])
        self.server_effect.configure(text=item["effect"])
        commands = item["commands"]
        ui.set_text(self.server_cmd, [(commands[0], None) if commands
                                      else ("Set this in Ollama's own configuration.", "muted")])
        for btn in self.server_buttons.winfo_children():
            btn.configure(state="normal" if commands else "disabled")

    def _copy_setting(self, which: int):
        item = self.settings_items.get(self.server_table.selected())
        if item and item["commands"]:
            self.clipboard_clear()
            self.clipboard_append(item["commands"][which])
            self.notify("Copied. Paste it into a terminal while this app is open.", "ok")

    def _refresh_tuning(self):
        """Work out recommendations again and redraw everything that shows them."""
        local = tuning.is_local(self.host)
        self.recommended = tuning.recommend_all(
            [(m.name, m.size_bytes, m.context_length) for m in self.models],
            self.hardware, self.out_dir, self.measured) if local else {
            m.name: tuning.Recommendation(
                {}, "No recommendation: Ollama is running on another computer.")
            for m in self.models}
        rows = []
        for m in self.models:
            mine, advice = self.tuning.get(m.name) or {}, self.recommended[m.name]
            rec = advice.options
            rows.append({"id": m.name, "sort": {}, "cells": {
                "name": m.name, "mine": tuning.describe(mine), "rec": tuning.describe(rec),
                "basis": (f"Measured, {advice.speed:.1f} tok/s" if advice.speed
                          else "Estimate" if rec else "—"),
                "match": "✓ as recommended" if rec and mine == rec else "",
                "good": catalog.good_for(m.name),
                "can": catalog.can_do(m.name, m.capabilities)}})
        self.tuning_table.set_rows(rows)
        self.models_page.refresh()
        self.pi_page.refresh()
        self._draw_picks()
        self._draw_models()

    def _show_tuning(self):
        name = self.tuning_table.selected()
        for key, var in self.tuning_vars.items():
            var.set(self.tuning.get(name, {}).get(key, ""))
        rec = self.recommended.get(name, NO_RECOMMENDATION)
        self.edit_title.configure(text=name or "No models found")
        self.edit_reason.configure(
            text=f"Recommended: {tuning.describe(rec.options)}. {rec.reason}" if name else "")
        self._show_hints()

    def _show_hints(self):
        """Explain blank fields for the selected model; Ollama is asked once per model."""
        model = next((m for m in self.models if m.name == self.tuning_table.selected()), None)
        if not model:
            for label in self.tuning_hints.values():
                label.configure(text="")
            return
        host, key = self.host, (self.host, self.refresh_id, model.name)
        texts = tuning.hints(self.shown.get(key), self.hardware if tuning.is_local(host) else None,
                             model.size_bytes, model.context_length)
        for option, label in self.tuning_hints.items():
            label.configure(text=texts[option])
        if key in self.shown:
            return
        self.shown[key] = None  # being asked

        def work():
            try:
                shown = show_model(host, model.name)
            except (OllamaError, ValueError):
                return  # the hints just say less
            self.call(lambda: (self.shown.update({key: shown}), self._show_hints()))
        threading.Thread(target=work, daemon=True).start()

    def _store_tuning(self, changes: dict, message: str):
        updated = {**self.tuning, **changes}
        try:
            tuning.save_tuning(self.tuning_path, updated)
        except OSError as e:
            self.notify(f"Could not save settings. {e}", "error")
            return
        self.tuning = updated
        self._refresh_tuning()
        self.notify(message, "ok")

    def store_measurement(self, model, result: dict):
        """Make an auto-tune result the recommendation for its model."""
        self.measured[model.name] = tuning.measurement(result, model.size_bytes, self.hardware)
        try:
            tuning.save_measured(self.measured_path, self.measured)
        except OSError as e:
            self.notify(f"Could not save the auto-tune result. {e}", "error")
        self._refresh_tuning()

    def _read_tuning_fields(self):
        try:
            return tuning.clean({k: v.get() for k, v in self.tuning_vars.items()})
        except ValueError as e:
            self.notify(str(e), "error")
            return None

    def apply_tuning(self):
        name, options = self.tuning_table.selected(), self._read_tuning_fields()
        if name and options is not None:
            self._store_tuning({name: options}, f"Saved settings for {name}.")

    def use_recommended(self):
        name = self.tuning_table.selected()
        if name:
            self._store_tuning({name: self.recommended[name][0]},
                               f"{name} now uses the recommended settings.")

    def use_recommended_all(self):
        if self.recommended:
            self._store_tuning({n: rec.options for n, rec in self.recommended.items()},
                               "All models now use their recommended settings.")

    def open_autotune(self):
        model = next((m for m in self.models if m.name == self.tuning_table.selected()), None)
        problem = self.busy_reason()
        if not model:
            return
        if not tuning.is_local(self.host):
            problem = "Auto-tune needs Ollama on this computer."
        if problem:
            self.notify(problem, "warn")
            return
        AutoTuneDialog(self, model)

    def reset_tuning(self):
        name = self.tuning_table.selected()
        if name:
            self._store_tuning({name: {}}, f"{name} is back to Ollama's defaults.")

    def save_tuned_model(self):
        source, options = self.tuning_table.selected(), self._read_tuning_fields()
        if not source or options is None:
            return
        if not options:
            self.notify("Enter at least one setting first.", "warn")
            return
        name = simpledialog.askstring(
            "Save as Ollama model", f"Creates a copy of {source} with {tuning.describe(options)}.\n"
            "The original is not changed. Name for the copy:",
            initialvalue=f"{source}-tuned", parent=self)
        name = (name or "").strip()
        if not name:
            return
        host = self.host
        self.notify(f"Creating {name}…")

        def work():
            try:
                full = name if ":" in name.rsplit("/", 1)[-1] else f"{name}:latest"
                if full.lower() in {m.name.lower() for m in list_models(host)}:
                    raise OllamaError(f"A model called {full} already exists.")
                tuning.create_tuned_model(host, source, name, options)
                self.events.put(("model_saved", name))
            except Exception as e:
                self.events.put(("notice", (f"Could not save the model. {e}", "error")))
        threading.Thread(target=work, daemon=True).start()

    # ================ Ollama connection ================

    def refresh_models(self, message: str | None = None):
        if self.running:
            self.notify("The model list can be refreshed when the benchmark finishes.", "warn")
            return
        host = self.host_var.get().strip().rstrip("/") or DEFAULT_HOST
        if "://" not in host:
            host = f"http://{host}"
        self.host_var.set(host)
        self.refresh_id += 1
        ticket = self.refresh_id
        self.dot.configure(foreground=ui.WARN)
        self.notify(f"Connecting to {host}…")

        def work():
            try:
                self.events.put(("models", (ticket, host, list_models(host, timeout=10), message)))
            except Exception as e:
                self.events.put(("models_failed", (ticket, host, str(e))))
        threading.Thread(target=work, daemon=True).start()

    def _on_models(self, payload):
        ticket, host, models, message = payload
        if ticket != self.refresh_id or self.running:
            return
        self.host, self.models = host, models
        self.live = {}
        self.dot.configure(foreground=ui.OK)
        self._refresh_tuning()
        if models:
            self.notify(message or f"Connected. {len(models)} models installed.",
                        "ok" if message else "info")
        else:
            self.notify("Connected, but no models are installed. Install one on the Models page", "warn")

    def _on_models_failed(self, payload):
        ticket, host, error = payload
        if ticket == self.refresh_id:
            self.dot.configure(foreground=ui.ERR)
            if tuning.is_local(host) and not programs.find_ollama():
                self.notify("Ollama is not installed on this computer. Install it under Models > Programs.", "error")
            else:
                self.notify(f"Can't reach Ollama at {host}. Is it running? ({error})", "error")

    # ================ running a benchmark ================

    def start_run(self):
        problem = self.busy_reason()
        if problem:
            self.notify(problem, "warn")
            return
        # Snapshot everything here: tkinter variables are not thread-safe.
        chosen = self._selected_models()
        prompts = [p["id"] for p in PROMPTS if self.prompt_var[p["id"]].get()]
        if not chosen or not prompts:
            self.notify("Pick at least one model and one prompt.", "warn")
            return
        try:
            runs, timeout = int(self.runs_var.get()), float(self.timeout_var.get())
            if not (1 <= runs <= 100 and 1 <= timeout <= 86400):
                raise ValueError
        except ValueError:
            self.notify("Runs must be 1 or more, and the timeout a number of seconds.", "error")
            return
        params = {
            "host": self.host, "runs": runs, "timeout": timeout, "prompts": prompts,
            "verbose": self.verbose_var.get(), "smartness": self.smartness_var.get(),
            "long_input": self.long_var.get(), "note": self.note_var.get().strip(),
            "stop_on_error": self.stop_on_error_var.get(),
            "tuning": dict(self.tuning) if self.use_tuning_var.get() else {},
        }
        self.set_running(True)
        self.refresh_id += 1  # ignore any model list still on its way
        self.stop_event.clear()
        self.steps_per_model = count_steps(prompts, runs, params["smartness"],
                                           params["long_input"])
        self.benchmark_size = len(chosen)
        self.current = (0, "")
        self.steps_done = 0
        self.started = time.monotonic()
        self.stop_btn.configure(state="normal")
        ui.set_text(self.log, [])
        self.live = {m.name: "Waiting" for m in chosen}
        self._draw_models()
        self.notify("Benchmark running. For fair results, avoid heavy work on this computer.")
        self.show_page("run")
        threading.Thread(target=self._run_thread, args=(chosen, params), daemon=True).start()
        self._tick()

    def stop_run(self):
        if self.running and not self.stop_event.is_set():
            self.stop_event.set()
            self.stop_btn.configure(state="disabled")
            self.notify("Stopping. If a model is still loading, this waits for it.", "warn")

    def _tick(self):
        """Update the progress bar and time estimate once a second."""
        if not self.running:
            return
        index, name = self.current
        total = self.benchmark_size * self.steps_per_model
        done = min(max(self.steps_done, index * self.steps_per_model), total)
        elapsed = time.monotonic() - self.started
        text = f"Model {index + 1} of {self.benchmark_size}: {name}   ·   {fmt_duration(elapsed)} elapsed"
        if self.stop_event.is_set():
            text = "Stopping…"
        elif index >= 1 and done < total:  # too rough to show before one model is done
            text += f"   ·   roughly {fmt_duration(elapsed / done * (total - done))} left"
        self.progress_label.configure(text=text)
        self.progress.configure(value=done / total)
        self.after(1000, self._tick)

    def _run_thread(self, chosen, params):
        put, verbose = self.events.put, params["verbose"]

        def log(text=""):
            put(("log", str(text)))

        log(f"{params['host']}  |  {len(chosen)} models  |  {params['runs']} runs per prompt  |  "
            f"prompts: {', '.join(params['prompts'])}")
        results, stopped = [], False
        for index, m in enumerate(chosen):
            options = params["tuning"].get(m.name) or {}
            put(("model_start", (index, m.name)))
            log(f"\n{m.name}  ({tuning.describe(options)})")
            try:
                res = run_model(params["host"], m, runs=params["runs"], timeout=params["timeout"],
                                prompt_filter=set(params["prompts"]), verbose=verbose,
                                smartness=params["smartness"], long_input=params["long_input"],
                                tuning=options, log=log,
                                on_step=lambda: put(("step", None)),
                                should_stop=self.stop_event.is_set)
            except Cancelled:
                stopped = True
                put(("model_done", (m.name, "Stopped", "muted")))
                break
            except Exception as e:
                res = {"model": m.name, "family": m.family, "parameter_size": m.parameter_size,
                       "quantization": m.quantization, "context_length": m.context_length,
                       "runner": m.runner, "size_bytes": m.size_bytes,
                       "capabilities": m.capabilities, "tuning": options, "warmup_ms": None,
                       "prompts": [], "error": f"unexpected: {e}"}
            results.append(res)
            speeds = [r["eval_tokens_per_sec"] for p in res["prompts"] for r in p["runs"]
                      if r["eval_tokens_per_sec"] is not None]
            problem = res["error"] or next((p["error"] for p in res["prompts"] if p["error"]), None)
            if problem:
                memory = "out of memory" in problem.lower()
                put(("model_done", (m.name, "Failed: out of memory" if memory
                                    else "Failed (see log)", "error")))
                log(f"  ERROR: {problem}")
                if params["stop_on_error"]:
                    log("Stopping after the first error.")
                    break
            else:
                speed = sum(speeds) / len(speeds) if speeds else None
                put(("model_done", (m.name, f"Done, {fmt_speed(speed)} tok/s", "best")))
        if not results:
            put(("finished", (None, stopped, None)))
            return
        try:
            os.makedirs(self.out_dir, exist_ok=True)
            report = write_reports(results, self.out_dir, params["host"], params["runs"],
                                   note=params["note"], measured=self.measured)
            log(f"\nSaved: {report['dir']}")
            put(("finished", (report["dir"], stopped, None)))
        except Exception as e:
            log(f"\nCould not write the report: {e}")
            put(("finished", (None, stopped, str(e))))

    def _on_finished(self, payload):
        folder, stopped, error = payload
        self.set_running(False)
        self.note_var.set("")
        self.stop_btn.configure(state="disabled")
        for name, status in self.live.items():
            if status in ("Waiting", "Testing…"):
                self.live[name] = "Not tested"
        if folder:
            self.report_picker.set(ALL_BENCHMARKS)
            self.model_picker.set(ALL_MODELS)
            self.reload_reports()
            if folder in self.reports:
                self.board.select(f"{folder}|{self.reports[folder]['summaries'][0]['model']}")
        self._refresh_tuning()
        self.progress.configure(value=0 if stopped or error else 1)
        took = fmt_duration(time.monotonic() - self.started)
        if error:
            self.notify(f"The benchmark ran, but the report could not be saved. {error}", "error")
        elif stopped:
            self.notify("Benchmark stopped. Finished models were saved." if folder
                        else "Benchmark stopped before any model finished; nothing was saved.", "warn")
        else:
            failed = sum(1 for s in self.reports[folder]["summaries"]
                         if s["error"] or any(p["error"] for p in s["prompts"]))
            self.notify(f"Benchmark finished in {took}." + (f" {failed} failed." if failed else ""),
                        "warn" if failed else "ok")
        if folder and not stopped and self.page == "run":
            self.show_page("results")

    # ================ events from worker threads ================

    def _poll_events(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                getattr(self, f"_on_{kind}")(payload)
        except queue.Empty:
            pass
        self.after(80, self._poll_events)

    def _on_log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _on_step(self, _payload):
        self.steps_done += 1

    def _on_model_start(self, payload):
        self.current = payload
        self.steps_done = payload[0] * self.steps_per_model
        self.live[payload[1]] = "Testing…"
        self.model_table.update_cells(payload[1], tags=("active",), status="Testing…")
        self.model_table.tree.see(payload[1])

    def _on_model_done(self, payload):
        name, status, tag = payload
        self.live[name] = status
        self.model_table.update_cells(name, tags=(tag,), status=status)

    def _on_model_saved(self, name):
        self.refresh_models(f"Created {name}. Use it with: ollama run {name}")

    def _on_notice(self, payload):
        self.notify(*payload)

    def quit_app(self):
        if self.running and not messagebox.askyesno(
                "Test running", "Quit and lose the results of this test?", parent=self):
            return
        if self.models_page.pulling and not messagebox.askyesno(
                "Downloading", "Quit and stop the download? It can be continued later.",
                parent=self):
            return
        if self.pi_page.working and not messagebox.askyesno(
                "Pi", "Quit and stop what Pi is doing? A package or update may be left unfinished.",
                parent=self):
            return
        self.stop_event.set()
        self.models_page.stop_event.set()
        self.pi_page.stop_event.set()
        if self.pi_page.worker:
            self.pi_page.worker.join(12)  # let it stop Pi before the app is gone
        self.destroy()


def main():
    LauncherApp().mainloop()


if __name__ == "__main__":
    main()
