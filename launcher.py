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

from model_testing import applied, catalog, full_context, pi, pi_context, programs, server_settings, thinking, tuning, ui, why
from model_testing.apply_dialog import ApplyDialog
from model_testing.autotune_dialog import AutoTuneDialog
from model_testing.autotune_many import AutoTuneManyDialog
from model_testing.full_context_dialog import FullContextDialog
from model_testing.guided_dialog import GuidedDialog
from model_testing.home_page import HomePage
from model_testing.max_context_dialog import MaxContextDialog
from model_testing.metrics import (
    best_picks, change_percent, current_smartness, expected_seconds, fmt_duration, fmt_gpu,
    fmt_long_input, fmt_seconds, fmt_size_gb, fmt_spread, gpu_percent, noise_percent, prompt_ids, repeat_noise)
from model_testing.models_page import ModelsPage
from model_testing.pi_page import PiPage
from model_testing.ollama_client import Cancelled, list_models, loaded_models, OllamaError, show_model
from model_testing.questions import CATEGORIES, PROMPTS, SMARTNESS_TESTS
from model_testing.report import (
    benchmark_time, delete_report, list_reports, load_report, save_note, write_reports)
from model_testing.runner import count_steps, run_model
from model_testing.server_settings import collect_ollama_settings, command_note, setting_commands
from model_testing.thinking_dialog import ThinkingDialog
from model_testing.uses import turn_text, USES
from model_testing.why_dialog import WhyDialog

DEFAULT_HOST = "http://localhost:11434"
TEST_PAGES = {"run": "Benchmarks", "results": "Results"}
ALL_BENCHMARKS, ALL_MODELS = "All benchmarks", "All models"
UNREADABLE = (OSError, ValueError, KeyError, TypeError, AttributeError)


def fmt_speed(value) -> str:
    return f"{value:.1f}" if isinstance(value, (int, float)) else "—"


def fmt_change(percent) -> str:
    if percent is None:
        return "—"
    return "0%" if abs(percent) < 0.5 else f"{percent:+.0f}%"


def open_path(path: str) -> None:
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa: S606 - intentional, local file
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])


APP_NAME = "Local Model Manager"
NO_RECOMMENDATION = tuning.Recommendation({}, "")
NOTHING = object()  # no earlier value, as None is one


class LauncherApp(tk.Tk):
    out_dir = os.path.join(ROOT, "results")
    applied_path = os.path.join(ROOT, "applied.json")
    measured_path = os.path.join(ROOT, "autotune.json")
    full_path = os.path.join(ROOT, "fullcontext.json")
    thinking_path = os.path.join(ROOT, "thinking.json")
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
        self.minsize(min(self.px(980), width), min(self.px(740), height))
        ui.apply_theme(self, self.ui_scale)

        self.events: queue.Queue = queue.Queue()  # worker threads -> main thread
        self.models = []           # installed models (ModelInfo)
        self.included = {}         # model name -> ticked on the Benchmarks page?
        self.live = {}             # model name -> status text during a benchmark
        self.host = DEFAULT_HOST   # host the model list came from
        self.shown = {}            # (host, refresh, model) -> Ollama's description of the model
        self.refresh_id = 0        # so a slow, outdated reply is ignored
        self.connected = None      # does Ollama answer? None while asking
        self.running = False
        self.stop_event = threading.Event()
        self.reports = {}          # benchmark folder -> loaded report, newest first
        self.report_labels = {}    # picker label -> benchmark folder
        self.report = None         # benchmark of the row selected on the Results page
        self.board_runs = {}       # Results row -> (benchmark folder, summary)
        self.hardware = tuning.detect_hardware()
        self.tuning = {}           # model name -> {option: value} stored in it, as Ollama told
        self.changes = applied.load(self.applied_path)  # settings applied earlier, for Undo
        self.measured = tuning.load_measured(self.measured_path)  # model name -> auto-tune result
        self.full_results = full_context.load(self.full_path)  # model name -> tests with a full context
        self.thinking = thinking.load(self.thinking_path)  # model name -> comparison of its thinking levels
        self.recommended = {}      # model name -> tuning.Recommendation
        self.settings_items = {}   # server setting name -> details

        self._build_ui()
        self._restore_options()
        self.reload_reports()
        self.load_server_settings()
        self.refresh_models()
        self.models_page.look_for_programs(online=False)
        self.protocol("WM_DELETE_WINDOW", self.quit_app)
        self.bind("<F11>", lambda _e: self.attributes("-fullscreen", not self.attributes("-fullscreen")))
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
        for key, label in (("home", "Home"), ("models", "Models"), ("tuning", "Tuning"), ("pi", "Pi"),
                           ("tests", "Tests")):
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

        self.tests_bar = ttk.Frame(self, padding=(px(16), 0, px(16), px(6)))  # shown on the pages about tests
        self.last_test = "run"
        self.tests_nav = {}
        for key, label in TEST_PAGES.items():
            self.tests_nav[key] = ttk.Button(self.tests_bar, text=label, command=lambda k=key: self.show_page(k))
            self.tests_nav[key].pack(side="left", padx=(0, px(4)))
        body = self.body = ttk.Frame(self, padding=(px(16), px(4), px(16), 0))
        body.pack(fill="both", expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.pages = {}
        for key, build in (("run", self._build_run), ("results", self._build_results),
                           ("tuning", self._build_tuning), ("models", self._build_models),
                           ("pi", self._build_pi), ("home", self._build_home)):  # home shows what the others know
            page = ttk.Frame(body)
            page.grid(row=0, column=0, sticky="nsew")
            build(page)
            self.pages[key] = page
        self.show_page("home")

    def show_page(self, key: str):
        if key == "tests":
            key = self.last_test
        self.page = key
        self.pages[key].tkraise()
        if key in TEST_PAGES:
            self.last_test = key
            self.tests_bar.pack(fill="x", before=self.body)
        else:
            self.tests_bar.pack_forget()
        for name, btn in {**self.nav, **self.tests_nav}.items():
            on = name == key or name == "tests" and key in TEST_PAGES
            btn.configure(style="NavOn.TButton" if on else "Nav.TButton")
        if key == "home":
            self.home_page.opened()
        if key == "pi":
            self.pi_page.refresh()  # Pi may have changed its files

    def _build_models(self, page):
        self.models_page = ModelsPage(page, self)
        self.models_page.pack(fill="both", expand=True)

    def _build_pi(self, page):
        self.pi_page = PiPage(page, self)
        self.pi_page.pack(fill="both", expand=True)

    def _build_home(self, page):
        self.home_page = HomePage(page, self)
        self.home_page.pack(fill="both", expand=True)

    def draw_home(self):
        """Something that the Home page shows has changed."""
        if "home" in self.pages:
            self.home_page.draw_soon()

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
        self.delete_btn.configure(state="disabled" if on or not self.report else "normal")
        if not on:
            self._update_run_summary()
        self.draw_home()

    def notify(self, text: str, kind: str = "info"):
        """Show a message in the status bar."""
        colors = {"info": ui.MUTED, "ok": ui.OK, "warn": ui.WARN, "error": ui.ERR}
        self.status.configure(text=" ".join(text.split())[:220], foreground=colors[kind])

    # ---------------- Benchmarks page ----------------

    def _build_run(self, page):
        px = self.px
        # Bottom parts are packed first, so the model table is what shrinks.
        bar = ui.card(page, px=px)
        bar.outer.pack(side="bottom", fill="x", pady=(px(10), 0))
        self.run_btn = ttk.Button(bar, text="▶  Run benchmark", style="Accent.TButton",
                                  command=self.start_run)
        self.run_btn.pack(side="left")
        self.stop_btn = ttk.Button(bar, text="Stop", style="Danger.TButton", command=self.stop_run)
        self.log_btn = ttk.Button(bar, text="Show log", command=self.toggle_log)
        self.log_btn.pack(side="right")
        progress = ttk.Frame(bar, style="Plain.TFrame")
        progress.pack(side="left", fill="x", expand=True, padx=px(10))
        self.progress_label = ttk.Label(progress, text="", style="Muted.TLabel")
        self.progress_label.pack(anchor="w")
        self.progress = ttk.Progressbar(progress, maximum=1.0)  # shown while testing

        self.log_card = ui.card(page, "Log", px)
        self.log = ui.text_box(self.log_card, self, height=6, mono=True)
        self.log.outer.pack(fill="both", expand=True)

        options = ui.card(page, px=px)
        options.outer.pack(side="bottom", fill="x", pady=(px(10), 0))
        self.runs_var, self.timeout_var = tk.StringVar(value="3"), tk.StringVar(value="180")
        self.note_var = tk.StringVar()
        self.use_tuning_var, self.long_var = tk.BooleanVar(value=True), tk.BooleanVar(value=True)
        self.smartness_var, self.stop_on_error_var = tk.BooleanVar(value=False), tk.BooleanVar(value=False)
        self.verbose_var = tk.BooleanVar(value=True)
        self.prompt_var = {p["id"]: tk.BooleanVar(value=True) for p in PROMPTS}

        def line(label):
            row = ttk.Frame(options, style="Plain.TFrame")
            ttk.Label(row, text=label, style="Muted.TLabel", width=9).pack(side="left")
            return row

        def ticks(row, *pairs):
            for text, var in pairs:
                ttk.Checkbutton(row, text=text, variable=var).pack(side="left", padx=(0, px(14)))

        def number(row, label, var, first, last, step=1):
            ttk.Spinbox(row, from_=first, to=last, increment=step, width=5, textvariable=var).pack(side="left")
            ttk.Label(row, text=label, style="Muted.TLabel").pack(side="left", padx=(px(6), px(16)))
        first = line("Test")
        first.pack(fill="x")
        ticks(first, *((p["label"], self.prompt_var[p["id"]]) for p in PROMPTS),
              ("Long input", self.long_var), ("Smartness (slow)", self.smartness_var))
        second = line("Run")
        second.pack(fill="x", pady=(px(8), 0))
        number(second, "times each", self.runs_var, 1, 20)
        ticks(second, ("With the settings in use", self.use_tuning_var))
        ttk.Label(second, text="Note", style="Muted.TLabel").pack(side="left", padx=(px(4), px(6)))
        self.more_options_btn = ttk.Button(second, text="More options", command=self.toggle_options)
        self.more_options_btn.pack(side="right")
        ttk.Entry(second, textvariable=self.note_var).pack(side="left", fill="x", expand=True, padx=(0, px(12)))
        self.more_options = line("")
        number(self.more_options, "seconds at most per reply", self.timeout_var, 10, 3600, 10)
        ticks(self.more_options, ("Stop at the first error", self.stop_on_error_var),
              ("Detailed log", self.verbose_var))
        third = self.context_row = line("Context")
        third.pack(side="bottom", fill="x", pady=(px(8), 0))
        self.context_buttons = [ttk.Button(third, text=text, command=command) for text, command in (
            ("Find max context…", lambda: self.open_max_context(self.model_table.selected())),
            ("Test full context…", lambda: self.open_full_context(self.model_table.selected())))]
        for button in self.context_buttons:
            button.pack(side="left", padx=(0, px(6)))
        ttk.Label(third, text="Does it still work when the context is full? One model at several sizes, or several models.",
                  style="Muted.TLabel", font=self.fonts["small"]).pack(side="left", padx=(px(6), 0))
        for var in (*self.prompt_var.values(), self.runs_var):
            var.trace_add("write", lambda *_: self._update_run_summary())
        for var in (self.use_tuning_var, self.smartness_var, self.long_var):
            var.trace_add("write", lambda *_: self._draw_models())

        models = ui.card(page, px=px)
        models.outer.pack(fill="both", expand=True)
        top = ttk.Frame(models, style="Plain.TFrame")
        top.pack(fill="x", pady=(0, px(6)))
        ttk.Label(top, text="Models to test", style="Head.TLabel").pack(side="left")
        self.run_summary = ttk.Label(top, text="", style="Muted.TLabel")
        self.run_summary.pack(side="left", padx=px(12))
        self.pick_buttons = [ttk.Button(top, text=text, command=lambda w=which: self.include(w))
                             for text, which in (("None", "none"), ("All", "all"), ("Only untested", "untested"))]
        self.model_table = ui.Table(models, [
            ("name", "Model", 165, "w", True),
            ("good", "Good for", 115, "w", False), ("can", "Can do", 190, "w", False),
            ("fits", "Runs on", 85, "w", False), ("settings", "Settings", 150, "w", True),
            ("last", "Last tok/s", 75, "e", False), ("status", "Status", 150, "w", True),
            ("size", "Size (GB)", 75, "e", False), ("params", "Params", 65, "e", False)], px,
            drop=("params", "size", "fits", "can"), on_tick=self.toggle_model)
        self.model_table.pack(fill="both", expand=True)

    def toggle_log(self):
        if self.log_card.outer.winfo_manager():
            self.log_card.outer.pack_forget()
            self.log_btn.configure(text="Show log")
        else:
            self.log_card.outer.pack(side="bottom", fill="both", pady=(self.px(10), 0),
                                     before=self.model_table.master.master)
            self.log_btn.configure(text="Hide log")

    def toggle_options(self):
        shown = bool(self.more_options.winfo_manager())
        if shown:
            self.more_options.pack_forget()
        else:
            self.more_options.pack(fill="x", pady=(self.px(8), 0))
        self.more_options_btn.configure(text="More options" if shown else "Fewer options")

    def _benchmark_settings(self) -> dict:
        """The settings to test each model with: those in use, or else their context with the rest left to Ollama."""
        if self.use_tuning_var.get():
            return dict(self.tuning)
        return {name: {"num_ctx": used["num_ctx"]} for name, used in self.tuning.items() if used.get("num_ctx")}

    def _option_vars(self) -> dict:
        return {"runs": self.runs_var, "timeout": self.timeout_var, "tuning": self.use_tuning_var,
                "long_input": self.long_var, "smartness": self.smartness_var,
                "stop_on_error": self.stop_on_error_var, "verbose": self.verbose_var,
                **{f"prompt {name}": var for name, var in self.prompt_var.items()}}

    def _restore_options(self):
        """Start with the choices of the last benchmark."""
        saved = self.models_page.settings.get("benchmark")
        if not isinstance(saved, dict):
            return
        for name, var in self._option_vars().items():
            value = saved.get(name)
            if isinstance(value, bool) if isinstance(var, tk.BooleanVar) else str(value).isdigit():
                var.set(value)
        skipped = saved.get("skipped")
        self.included = {str(name): False for name in skipped} if isinstance(skipped, list) else {}

    def toggle_model(self, name):
        if name and not self.running:
            self.included[name] = not self.included.get(name, True)
            self._draw_models()

    def include(self, which: str):
        if not self.running:
            tested = self._latest_speeds() if which == "untested" else {}
            self.included = {m.name: which != "none" and m.name not in tested for m in self.models}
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
            options = self._benchmark_settings().get(m.name)
            fits = self._fits(self.recommended.get(m.name, NO_RECOMMENDATION))
            if fits == "GPU + CPU" and not self.hardware.vram_bytes:
                fits = "CPU"
            status = self.live.get(m.name, "")
            rows.append({
                "id": m.name, "on": on, "tags": () if on else ("muted",),
                "cells": {"name": m.name,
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
        self.run_summary.configure(text=f"{len(chosen)} of {len(self.models)} selected")
        tested = self._latest_speeds()
        untested = [m for m in self.models if m.name not in tested]
        ui.show_buttons(self.pick_buttons, {
            button for button, useful in zip(self.pick_buttons, (
                chosen, len(chosen) < len(self.models), untested and chosen != untested)) if useful},
            side="right", padx=(self.px(6), 0))
        self.progress_label.configure(text=self._expected(chosen, prompts, runs) if chosen and prompts
                                      else "Pick at least one model and one of the first three tests")

    def _expected(self, chosen, prompts, runs) -> str:
        """What a benchmark will do and roughly how long it takes, from the newest earlier runs."""
        known = {}
        for report in self.reports.values():  # newest first
            for s in report["summaries"]:
                known[s["model"]] = known.get(s["model"]) or expected_seconds(
                    s, prompts, runs, len(SMARTNESS_TESTS) if self.smartness_var.get() else 0, self.long_var.get())
        times = [known.get(m.name) for m in chosen]
        found = [t for t in times if t]
        text = f"{len(chosen)} model{'' if len(chosen) == 1 else 's'}"
        if found:
            text += f", about {fmt_duration(sum(found))}"
            if len(found) < len(times):
                text += f" plus {len(times) - len(found)} not timed before"
        else:
            total = len(chosen) * count_steps(prompts, runs, self.smartness_var.get(), self.long_var.get())
            text += f", {total} requests"
        return text

    def _show_progress(self, on: bool):
        """Swap Run for Stop and a progress bar while testing."""
        ui.show_buttons([self.run_btn, self.stop_btn], {self.stop_btn if on else self.run_btn}, side="left",
                        before=self.progress_label.master)
        self.stop_btn.configure(state="normal")
        if on:
            self.progress.configure(value=0)
            self.progress.pack(fill="x", pady=(self.px(4), 0))
        else:
            self.progress.pack_forget()

    # ---------------- Results page ----------------

    def _build_results(self, page):
        px = self.px
        top = ttk.Frame(page)
        top.pack(fill="x", pady=(0, px(10)))
        ttk.Label(top, text="Benchmark", style="BgMuted.TLabel").pack(side="left", padx=(0, px(8)))
        self.report_picker = ttk.Combobox(top, state="readonly", width=46)
        self.report_picker.pack(side="left")
        self.report_picker.bind("<<ComboboxSelected>>", lambda _e: self._pick_benchmark())
        ttk.Label(top, text="Model", style="BgMuted.TLabel").pack(side="left", padx=px(8))
        self.model_picker = ttk.Combobox(top, state="readonly", width=20)
        self.model_picker.pack(side="left")
        self.model_picker.bind("<<ComboboxSelected>>", lambda _e: self._pick_model())
        self.columns_btn = ttk.Button(top, text="Show all columns", command=self.toggle_columns)
        self.columns_btn.pack(side="right")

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
            labels[2].configure(font=self.fonts["small"])
            ui.wrap(labels[2], box)
            for widget in (box.outer, box, *labels):
                widget.bind("<Button-1>", lambda _e, i=i: self._pick_card(i))
            self.pick_labels.append(labels)

        panes = ttk.Panedwindow(page, orient="vertical")
        panes.pack(fill="both", expand=True)
        board = ui.card(panes, px=px)
        self.board_title = ttk.Label(board, style="Head.TLabel")
        self.board_title.pack(anchor="w", pady=(0, px(6)))
        self.board = ui.Table(board, [
            ("model", "Model", 150, "w", True), ("when", "Tested", 118, "w", False),
            ("settings", "Settings", 150, "w", False),
            ("speed", "Tok/s", 55, "e", False), ("bar", "", 90, "w", False),
            ("change", "Change", 65, "e", False), ("smart", "Smartness", 80, "e", False),
            ("sanity", "Sanity", 60, "e", False), ("size", "Size (GB)", 75, "e", False),
            ("warmup", "Warmup (s)", 85, "e", False), ("released", "Released", 95, "w", False),
            ("country", "Country", 95, "w", False), ("gpu", "On GPU", 62, "e", False),
            ("long", "Long input (s)", 92, "e", False), ("note", "Note", 150, "w", False),
            ("server", "Server settings", 260, "w", False),
            ("good", "Good for", 115, "w", False), ("can", "Can do", 190, "w", False)],
            px, height=7, on_select=self._show_result,
            drop=("server", "warmup", "sanity", "released", "country", "size", "note", "bar", "can", "gpu"))
        # Packed before the table so a small window shrinks the table, not the note.
        self.board_note = ttk.Label(board, style="Muted.TLabel", font=self.fonts["small"], justify="left")
        ui.wrap(self.board_note, board)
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
        self.delete_btn, self.folder_btn, self.copy_btn, self.note_btn = self.result_buttons = [
            ttk.Button(tabs, text=text, command=command, style=style) for text, command, style in (
                ("Delete benchmark…", self.delete_benchmark, "Danger.TButton"),
                ("Open data folder", self.open_folder, "TButton"), ("Copy details", self.copy_details, "TButton"),
                ("Edit note…", self.edit_note, "TButton"))]
        for button in self.result_buttons:
            button.pack(side="right", padx=(px(6), 0))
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

    def _pick_card(self, number: int):
        """Show the runs of the model a card names."""
        model = self.pick_labels[number][1].cget("text")
        if model in self.model_picker["values"]:
            self.model_picker.set(model)
            self._pick_model()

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
            note = "Click a heading to sort, or point at it to see what it means. Select a row for everything about it."
        else:
            self.board_title.configure(text="All runs" if model == ALL_MODELS
                                       else f"All runs of {model}")
            columns = ("model", "when", "settings", "speed", "bar", "change", "smart", "gpu", "long",
                       "good", "can", "note", "server")
            note = "Newest run of each model first. Green = its fastest run. Point at a heading to see what it means."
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
        for button in self.result_buttons:
            button.configure(state=state)
        if self.running:
            self.delete_btn.configure(state="disabled")
        self._draw_chart()
        if not s:
            ui.set_text(self.detail, [("Run a benchmark to see results here.", "muted")])
            return
        name, ctx = s["model"], s["context_length"]
        speed, compared = s["overall_median_tokens_per_sec"], self._change(path, s)
        facts = [s["developer"], s["country"], s["parameter_size"], s["quantization"],
                 f"{fmt_size_gb(s['size_bytes'])} GB" if s["size_bytes"] else None,
                 f"{ctx:,} token context" if isinstance(ctx, int) else None,
                 f"released {s['release_date']}" if s["release_date"] else None]
        uses = [text for text in (catalog.good_for(name), catalog.can_do(name, s["capabilities"])) if text != "—"]
        parts = [(f"{name}   {benchmark_time(path):%Y-%m-%d %H:%M}\n", "head"), (" · ".join(f for f in facts if f) + "\n", "muted"),
                 ("Good for and can do: " + "; ".join(uses) + "\n" if uses else "", "muted")]
        if self.report["note"]:
            parts.append((f"Note: {self.report['note']}\n", None))
        parts.append(("\n", None))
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
                parts.append(("Failed questions:\n", "muted"))
                for t in s["smartness_failed"]:
                    reply = " ".join((t.get("response") or "nothing").split())[-160:]
                    parts.append((f"  {t['id']}: {t['reason']}. It answered: {reply}\n", "muted"))
        elif s["smartness_accuracy"] is not None:
            parts.append((f"Smartness: {s['smartness_accuracy']:.0f}% on the old questions, not "
                          "comparable with new scores\n", "muted"))
        used = tuning.describe(s["tuning"])
        memory = s["memory"]
        server = tuning.describe_server(self.report["server_settings"])
        if s["warmup_ms"]:
            parts.append((f"Loading the model took {fmt_seconds(s['warmup_ms'])} s\n", None))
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

    def toggle_columns(self):
        self.board.fit(not self.board.fitted)
        self.columns_btn.configure(text="Show all columns" if self.board.fitted else "Fit columns to window")

    def copy_details(self):
        self.clipboard_clear()
        self.clipboard_append(self.detail.get("1.0", "end").strip())
        self.notify("Copied the details of the selected run.", "ok")

    def delete_benchmark(self):
        if not self.report or self.running:
            return
        path, count = self.report["dir"], len(self.report["summaries"])
        if not messagebox.askyesno(
                "Delete benchmark", f"Delete the benchmark of {benchmark_time(path):%Y-%m-%d %H:%M} with its results for "
                f"{count} model{'' if count == 1 else 's'}?\n\nThis can't be undone.", icon="warning", default="no",
                parent=self):
            return
        try:
            delete_report(path)
        except OSError as e:
            self.notify(f"Could not delete it. {e}", "error")
            return
        self.reload_reports()
        self._refresh_tuning()
        self.notify("Deleted the benchmark.", "ok")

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
                                  ("help", "Help", self._build_help)):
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
        row = ttk.Frame(edit, style="Plain.TFrame")
        row.grid(row=0, column=0, columnspan=3, sticky="ew")
        self.edit_title = ttk.Label(row, text="", style="Head.TLabel")
        self.edit_title.pack(side="left")
        self.use_box = ttk.Combobox(row, values=[u.name for u in USES.values()], width=15, state="readonly")
        self.use_box.bind("<<ComboboxSelected>>", self._use_chosen)
        self.use_box.pack(side="right")
        ttk.Label(row, text="Used for", style="Card.TLabel").pack(side="right", padx=px(8))
        self.use_about = ttk.Label(row, style="Muted.TLabel", font=self.fonts["small"])
        self.use_about.pack(side="right", padx=px(8))
        self.edit_reason = ttk.Label(edit, text="", style="Muted.TLabel", justify="left")
        ui.wrap(self.edit_reason, edit)
        self.edit_reason.grid(row=1, column=0, columnspan=3, sticky="w", pady=(px(2), px(8)))
        self.tuning_vars, self.tuning_fields, self.tuning_hints, self.tuning_buttons = {}, {}, {}, []
        self.tuning_whys, self.tuning_notes = {}, {}
        edit.columnconfigure(2, weight=1)
        self.edited = None  # model whose settings the fields hold
        self.typed_from = {}  # what they held before anything was typed
        for row, (key, label, _lo, _hi, effect) in enumerate(tuning.OPTIONS, start=2):
            var = self.tuning_vars[key] = tk.StringVar()
            var.trace_add("write", lambda *_: self._draw_tuning_buttons())
            name = ttk.Label(edit, text=label, style="Card.TLabel")
            name.grid(row=row, column=0, sticky="w")
            field = self.tuning_fields[key] = ttk.Combobox(edit, textvariable=var, width=10)
            field.bind("<<ComboboxSelected>>", lambda e: e.widget.selection_clear())
            field.grid(row=row, column=1, padx=px(12), pady=px(4))
            field.bind("<Return>", lambda _e: self.apply_tuning())
            about = ttk.Frame(edit, style="Plain.TFrame")
            about.grid(row=row, column=2, sticky="ew", pady=px(2))
            hint = self.tuning_hints[key] = ttk.Label(about, text=effect, style="Muted.TLabel", font=self.fonts["small"])
            reason = self.tuning_whys[key] = ttk.Label(about, style="Card.TLabel", font=self.fonts["small"], justify="left")
            note = self.tuning_notes[key] = ttk.Label(about, style="Card.TLabel", font=self.fonts["small"],
                                                      foreground=ui.WARN, justify="left")
            for label in (hint, reason, note):
                ui.wrap(label, about)
            hint.pack(anchor="w")
            if key == tuning.DRAFT:
                self.draft_row = (name, field, about)  # only for models that can guess ahead
        self.think_values = []
        self.think_label = ttk.Label(edit, text="Thinking", style="Card.TLabel")
        self.think_label.grid(row=8, column=0, sticky="w")
        self.think_box = ttk.Combobox(edit, width=10, state="readonly")
        self.think_box.bind("<<ComboboxSelected>>", self._think_chosen)
        self.think_box.grid(row=8, column=1, padx=px(12), pady=px(4))
        self.think_row = ttk.Frame(edit, style="Plain.TFrame")
        self.think_row.grid(row=8, column=2, sticky="ew", pady=px(2))
        ttk.Button(self.think_row, text="Compare thinking…", command=self.open_thinking).pack(side="right", padx=(px(8), 0))
        about = ttk.Frame(self.think_row, style="Plain.TFrame")
        about.pack(side="left", fill="x", expand=True)
        self.think_hint, self.think_why, self.think_note = (
            ttk.Label(about, style=style, font=self.fonts["small"], justify="left") for style in ("Muted.TLabel", "Card.TLabel", "Card.TLabel"))
        self.think_note.configure(foreground=ui.WARN)
        for label in (self.think_hint, self.think_why, self.think_note):
            ui.wrap(label, about)
        self.think_hint.pack(anchor="w")
        row = ttk.Frame(edit, style="Plain.TFrame")
        row.grid(row=9, column=0, columnspan=3, sticky="w", pady=(px(10), 0))
        self.tuning_buttons = [ttk.Button(row, text=text, command=command, style=style) for text, command, style in (
            ("Apply", self.apply_tuning, "Accent.TButton"), ("Undo", self.undo_tuning, "TButton"), ("Auto-tune…", self.open_autotune, "TButton"),
            ("Apply recommended", self.use_recommended, "TButton"), ("Why these settings?", self.explain_settings, "TButton"), ("Let Ollama decide", self.reset_tuning, "TButton"),
            ("Save as Ollama model…", self.save_tuned_model, "TButton"))]

        table = ui.card(view, px=px)
        table.outer.pack(fill="both", expand=True)
        top = ttk.Frame(table, style="Plain.TFrame")
        top.pack(fill="x", pady=(0, px(6)))
        ttk.Label(top, text="Settings per model", style="Head.TLabel").pack(side="left")
        self.recommend_all_btn = ttk.Button(top, text="Apply recommended to all…", command=self.use_recommended_all)
        self.undo_all_btn = ttk.Button(top, command=lambda: self.undo_settings(self.last_batch()))
        self.tune_many_btn = ttk.Button(top, text="Auto-tune several…", command=self.open_autotune_many)
        self.full_btn = ttk.Button(top, text="Test full context…", command=lambda: self.open_full_context(self.tuning_table.selected()))
        self.tuning_table = ui.Table(table, [
            ("name", "Model", 165, "w", True),
            ("use", "Used for", 115, "w", False), ("good", "Good for", 115, "w", False), ("can", "Can do", 190, "w", False),
            ("mine", "In use", 205, "w", True), ("rec", "Recommended", 205, "w", True),
            ("basis", "Based on", 145, "w", False)],
            px, height=5, on_select=self._show_tuning, drop=("can", "good"))
        self.tuning_table.pack(fill="both", expand=True)

    def _build_server(self, view):
        px = self.px
        detail = ui.card(view, px=px)
        detail.outer.pack(side="bottom", fill="x", pady=(px(10), 0))
        self.server_title = ttk.Label(detail, text="", style="Head.TLabel")
        self.server_title.pack(anchor="w")
        self.server_effect = ttk.Label(detail, style="Muted.TLabel", justify="left")
        ui.wrap(self.server_effect, detail)
        self.server_effect.pack(anchor="w", pady=(px(2), px(8)))
        row = ttk.Frame(detail, style="Plain.TFrame")
        row.pack(fill="x", pady=(0, px(8)))
        ttk.Label(row, text="New value", style="Card.TLabel").pack(side="left", padx=(0, px(8)))
        self.server_value = tk.StringVar()
        self.server_value.trace_add("write", lambda *_: self._draw_commands())
        self.server_entry = ttk.Entry(row, textvariable=self.server_value, width=12)
        self.server_entry.pack(side="left")
        self.server_commands = ()
        self.server_problem = ttk.Label(row, style="Card.TLabel", foreground=ui.ERR)
        self.server_problem.pack(side="left", padx=px(12))
        self.server_cmd = ui.text_box(detail, self, height=4, mono=True)
        row = self.server_row = ttk.Frame(detail, style="Plain.TFrame")
        row.pack(anchor="w", pady=(px(8), 0))
        self.server_buttons = [
            ttk.Button(row, text="Apply", style="Accent.TButton", command=self.apply_server),
            ttk.Button(row, text="Undo", command=self.undo_server),
            ttk.Button(row, text="Use Ollama's default", command=lambda: self.change_server({self.server_table.selected(): None})),
            ttk.Button(row, text="Copy command", style="Accent.TButton", command=lambda: self._copy_setting(0)),
            ttk.Button(row, text="Copy undo command", command=lambda: self._copy_setting(1))]
        self.server_note = ttk.Label(detail, style="Muted.TLabel", font=self.fonts["small"], justify="left")
        ui.wrap(self.server_note, detail)
        self.server_note.pack(anchor="w", pady=(px(8), 0))
        table = ui.card(view, px=px)
        table.outer.pack(fill="both", expand=True)
        top = ttk.Frame(table, style="Plain.TFrame")
        top.pack(fill="x", pady=(0, px(6)))
        ttk.Label(top, text="Ollama server settings (apply to every model)", style="Head.TLabel").pack(side="left")
        self.server_all_btn = ttk.Button(top, text="Apply suggested", command=lambda: self.change_server(
            server_settings.suggested(list(self.settings_items.values()))))
        self.server_table = ui.Table(table, [
            ("name", "Setting", 235, "w", False), ("value", "Current value", 110, "w", False),
            ("advised", "Suggested", 110, "w", False), ("effect", "What it does", 400, "w", True)], px, height=5,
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
        self.server_system = next(iter(self.settings_items.values()))["system"]
        self.server_manual = ("Ollama runs on another computer, so change its settings there."
                              if not tuning.is_local(self.host) else server_settings.cannot_apply(self.server_system))
        by_service = server_settings.restarts(self.server_system)
        self.server_note.configure(text=(
            f"{self.server_manual} Paste the command into a terminal there. {command_note()}" if self.server_manual else
            "Apply restarts Ollama, which stops any model that is running."
            + (" It asks for your password." if self.server_system == "systemd" else "") if by_service else
            "After Apply, quit Ollama and open it again." + (
                " macOS forgets these settings when the computer restarts." if self.server_system == "macos" else "")))
        wanted = len(server_settings.suggested(list(self.settings_items.values())))
        self.server_all_btn.configure(text=f"Apply {wanted} suggested value{'' if wanted == 1 else 's'}")
        ui.show_buttons([self.server_all_btn], {self.server_all_btn} if wanted and not self.server_manual else set(), side="right")
        self.server_table.set_rows(
            {"id": name, "sort": {}, "tags": () if i["value"] else ("muted",),
             "cells": {"name": name, "value": i["value"] or "default", "effect": i["effect"], "advised": i["advised"]}}
            for name, i in self.settings_items.items())

    def _show_setting(self):
        item = self.settings_items.get(self.server_table.selected())
        if not item:
            return
        self.server_title.configure(text=item["name"])
        self.server_effect.configure(text=f"{item['effect']} {item['advice']} (Advice from Ollama's documentation, "
                                          "not measured here.)" + (
            " It changes how much memory models take, so auto-tune them again afterwards."
            if item["name"] in server_settings.MEMORY else ""))
        self.server_entry.configure(state="normal" if item["example"] else "disabled")
        self.server_value.set(item["value"] or item["example"] or "")
        self._draw_commands()

    def _draw_commands(self):
        """The commands that set the typed value, and undo it."""
        item, self.server_commands = self.settings_items.get(self.server_table.selected()), ()
        if not item:
            return
        text, tag, value = "Set this in Ollama's own configuration.", "muted", self.server_value.get().strip()
        if item["example"]:
            try:
                self.server_commands = setting_commands(item["name"], value, item["system"])
                text, tag = self.server_commands[0], None
            except ValueError as e:
                text = str(e)
        ui.set_text(self.server_cmd, [(text, tag)])
        by_hand = bool(self.server_manual or not item["example"])
        self.server_problem.configure(text="" if by_hand or self.server_commands else text)
        if not by_hand:
            self.server_cmd.outer.pack_forget()
        elif not self.server_cmd.outer.winfo_manager():
            self.server_cmd.outer.pack(fill="x", before=self.server_row)
        direct = not by_hand and bool(self.server_commands)
        useful = (direct and value != item["value"], not by_hand and self._server_before(item["name"]) is not NOTHING,
                  not by_hand and server_settings.own_value(item["name"], self.server_system),
                  by_hand and self.server_commands, by_hand and self.server_commands and item["value"])
        ui.show_buttons(self.server_buttons, {button for button, on in zip(self.server_buttons, useful) if on},
                        side="left", padx=(0, self.px(6)))

    def _server_before(self, name):
        """What this app's value for a server setting was before the last change, or NOTHING if that can't be undone."""
        saved = self.models_page.settings.get("server_undo")
        change = saved.get(name) if isinstance(saved, dict) else None
        if not isinstance(change, dict) or change.get("after") != server_settings.own_value(name, self.server_system):
            return NOTHING  # changed by something else since
        return change.get("before")

    def apply_server(self):
        if self.server_commands:
            self.change_server({self.server_table.selected(): self.server_value.get().strip()})

    def undo_server(self):
        name = self.server_table.selected()
        before = self._server_before(name)
        if before is not NOTHING:
            self.change_server({name: before}, undo=True)

    def change_server(self, changes: dict, undo=False):
        """Change Ollama's own settings (None: this app's value goes away) and restart it where possible."""
        system, host = self.server_system, self.host
        problem = self.busy_reason()
        if problem or not changes:
            self.notify(problem or "Nothing to change.", "warn")
            return

        def job(progress):
            try:
                loaded = list(loaded_models(host, {}))
            except (OllamaError, ValueError, TypeError, AttributeError):
                loaded = []
            progress("Changing Ollama's settings." + (" Enter your password when asked." if system == "systemd" else "") + (
                f" This stops {', '.join(loaded)}." if loaded and server_settings.restarts(system) else ""))
            before = server_settings.apply_settings(changes, system)
            if server_settings.restarts(system) and not programs.wait_until_ready(host):
                raise OllamaError("The settings are stored, but Ollama does not answer after the restart. Undo may help.")
            return before

        def done(before):
            saved = self.models_page.settings.get("server_undo")
            saved = dict(saved) if isinstance(saved, dict) else {}
            for name, value in before.items():
                saved.pop(name, None)
                if not undo and value != changes[name]:
                    saved[name] = {"before": value, "after": changes[name]}
            self.models_page._save_setting("server_undo", saved)
            chosen = self.server_table.selected()
            self.load_server_settings()
            self.server_table.select(chosen)
            self._show_setting()
            again = server_settings.MEMORY & set(changes)
            text = ("Undone." if undo else "Applied.") + (
                "" if server_settings.restarts(system) else " Quit Ollama and open it again to use it.") + (
                " Models take another amount of memory now, so auto-tune them again." if again else "")
            self.after(100, lambda: self.refresh_models(text))
            return text
        self.pi_page._work("Changing Ollama's settings…", job, done, "Server settings")

    def _copy_setting(self, which: int):
        if self.server_commands:
            self.clipboard_clear()
            self.clipboard_append(self.server_commands[which])
            self.notify("Copied. Paste it into a terminal while this app is open.", "ok")

    def _refresh_tuning(self, reread=True):
        """Work out recommendations again and redraw everything that shows them. `reread`: also ask Ollama and Pi."""
        local = tuning.is_local(self.host)
        self.recommended = tuning.recommend_all(
            [(m.name, m.size_bytes, m.context_length) for m in self.models],
            self.hardware, self.out_dir, self.measured,
            needs={m.name: self.need_of(m) for m in self.models},
            drafts={name: used[tuning.DRAFT] for name, used in self.tuning.items() if tuning.DRAFT in used}) if local else {
            m.name: tuning.Recommendation(
                {}, "No recommendation: Ollama is running on another computer.")
            for m in self.models}
        rows = []
        for m in self.models:
            mine, advice = self.tuning.get(m.name) or {}, self.recommended[m.name]
            rec = advice.options
            rows.append({"id": m.name, "sort": {}, "cells": {
                "name": m.name, "mine": tuning.describe(mine),
                "rec": "✓ same" if rec and mine == rec else tuning.describe(rec) if rec else "—",
                "basis": (f"Measured, {advice.speed:.1f} tok/s" if advice.speed
                          else "Estimate" if rec else "—"),
                "use": USES[self.use_of(m.name)].name, "good": catalog.good_for(m.name),
                "can": catalog.can_do(m.name, m.capabilities)}})
        self.tuning_table.set_rows(rows)
        differs = any(rec.options and rec.options != (self.tuning.get(name) or {})
                      for name, rec in self.recommended.items())
        batch = self.last_batch()
        self.undo_all_btn.configure(text=f"Undo for {len(batch)} models")
        ui.show_buttons([self.full_btn, self.tune_many_btn, self.recommend_all_btn, self.undo_all_btn], {
            button for button, useful in ((self.full_btn, local and self.models),
                                          (self.tune_many_btn, local and self.models),
                                          (self.recommend_all_btn, differs), (self.undo_all_btn, len(batch) > 1)) if useful},
            side="right", padx=(self.px(6), 0))
        self.models_page.refresh()
        if reread:
            self.pi_page.refresh()
        self._draw_picks()
        self._draw_models()
        self.draw_home()

    def _show_tuning(self):
        name = self.tuning_table.selected()
        if name != self.edited or not self._unsaved():  # a redrawn list must not undo what is being typed
            self.edited = name
            for key, var in self.tuning_vars.items():
                var.set(self.tuning.get(name, {}).get(key, ""))
            self.typed_from = self._typed()
        rec = self.recommended.get(name, NO_RECOMMENDATION)
        self.edit_title.configure(text=name or "No models found")
        self.use_box.set(USES[self.use_of(name)].name if name else "")
        self.use_about.configure(text=turn_text(self.use_of(name)) if name else "")
        self.edit_reason.configure(
            text=f"Recommended: {tuning.describe(rec.options)}. {rec.reason}{self._full_note(name)}" if name else "")
        self._draw_tuning_buttons()
        self._show_hints()

    def _full_note(self, name) -> str:
        """What the test with a full context said about the user's settings for a model."""
        model, mine = next((m for m in self.models if m.name == name), None), self.tuning.get(name)
        if not (model and mine):
            return ""
        result = full_context.find(self.full_results, model, mine)
        return (f"\nThe settings in use with a full context: {full_context.verdict(result)[0]}." if result
                else "\nThe settings in use were not tested with a full context yet.")

    def _typed(self) -> dict:
        return {key: var.get().strip() for key, var in self.tuning_vars.items()}

    def _unsaved(self) -> bool:
        return self._typed() != self.typed_from

    def _draw_tuning_buttons(self):
        """Show what can be done with the selected model."""
        if not self.tuning_buttons:
            return
        name = self.edited
        mine, rec = self.tuning.get(name) or {}, self.recommended.get(name, NO_RECOMMENDATION).options
        useful = (self._unsaved(), self.undoable(name), tuning.is_local(self.host), rec and (rec != mine or self._unsaved()), True,
                  "num_thread" in mine or "num_gpu" in mine, any(self._typed().values()))
        ui.show_buttons(self.tuning_buttons, {b for b, on in zip(self.tuning_buttons, useful) if on and name},
                        side="left", padx=(0, self.px(6)))

    def _show_hints(self):
        """Say for each field what it does and why the recommended value is what it is."""
        model = next((m for m in self.models if m.name == self.tuning_table.selected()), None)
        local = tuning.is_local(self.host)
        shown = self.description(model.name, self._show_hints) if model else None
        texts = tuning.hints(shown, self.hardware if local else None, model.context_length) if model else {}
        common = tuning.choices(self.hardware if local else None, model and model.context_length)
        found = {r.key: r for r in self.reasons(model)} if model else {}
        for widget in self.draft_row:
            (widget.grid if tuning.DRAFT in found else widget.grid_remove)()
        self._show_thinking(model, shown)
        for option, _label, _lo, _hi, effect in tuning.OPTIONS:
            self.tuning_hints[option].configure(text=f"{effect} {texts.get(option, '')}")
            self.tuning_fields[option].configure(values=["", *common[option]])
            reason, why_label, note = found.get(option), self.tuning_whys[option], self.tuning_notes[option]
            why_label.configure(text=(
                f"{reason.basis}. {reason.why}" if reason.basis == why.MEASURED else
                f"{reason.basis}: {reason.best}. {reason.why}") if reason and reason.why else "")
            note.configure(text=f"⚠ {reason.note}" if reason and reason.note else "")
            ui.show_buttons([why_label, note], {label for label in (why_label, note) if label.cget("text")}, anchor="w")

    def reasons(self, model) -> list:
        """Why the recommended settings of a model are what they are: a why.Reason for each."""
        page = self.pi_page
        return why.reasons(self.tuning.get(model.name), self.recommended.get(model.name, NO_RECOMMENDATION),
                           self.measured.get(model.name), self.hardware, model.size_bytes, model.context_length,
                           page.usage, model.name in page.in_pi, self.use_of(model.name))

    def _chosen(self, what: str) -> dict:
        """The "uses" or "contexts" the user chose, by model name."""
        saved = self.models_page.settings.get(what)
        return saved if isinstance(saved, dict) else {}

    def use_of(self, name) -> str:
        """What a model is used for: a key of USES. Unless chosen, Pi if it has the model."""
        chosen = self._chosen("uses").get(name)
        return chosen if chosen in USES else "pi" if name in self.pi_page.in_pi else "chat"

    def need_of(self, model) -> tuple[int, str]:
        """(context a model needs, its use). Until a use is chosen, or while Pi's needs are not known, the context it has now is kept.
        A context chosen for auto-tune comes first."""
        use, chosen = self.use_of(model.name), self._chosen("uses").get(model.name)
        size = self._chosen("contexts").get(model.name)
        if isinstance(size, int) and size > 0:
            return min(size, model.context_length or size), use
        known = chosen and (use != "pi" or self.pi_page.usage)
        now = None if known else (self.tuning.get(model.name) or {}).get("num_ctx")
        return pi_context.needed(use, self.pi_page.usage, now, model.context_length), use

    def set_use(self, name, use):
        if use != self.use_of(name):
            self.models_page._save_setting("uses", {**self._chosen("uses"), name: use})
            self._forget_contexts([name])  # it was meant for the other use
            self.needs_changed()
            if use == "pi":
                self.pi_page.measure()

    def _forget_contexts(self, names):
        kept = {name: size for name, size in self._chosen("contexts").items() if name not in names}
        if kept != self._chosen("contexts"):
            self.models_page._save_setting("contexts", kept)

    def set_need(self, name, use, context):
        """Remember what a model should be tuned for."""
        self.set_use(name, use)
        model = next((m for m in self.models if m.name == name), None)
        if model and self.need_of(model)[0] != context:
            self.models_page._save_setting("contexts", {**self._chosen("contexts"), name: context})
            self.needs_changed()

    def needs_changed(self):
        """Recommend again, because a model has another use or it is known now what Pi needs."""
        self._refresh_tuning(reread=False)

    def _use_chosen(self, _event):
        name = self.tuning_table.selected()
        self.use_box.selection_clear()
        if name:
            self.set_use(name, next(key for key, use in USES.items() if use.name == self.use_box.get()))

    def description(self, name, then) -> dict | None:
        """What Ollama says about a model. If that is not known yet, None, and then() follows once it is."""
        host, key = self.host, (self.host, self.refresh_id, name)
        if key in self.shown:
            return self.shown[key]
        self.shown[key] = None  # being asked

        def work():
            try:
                shown = show_model(host, name)
            except (OllamaError, ValueError):
                return  # the texts just say less
            self.call(lambda: (self.shown.update({key: shown}), then()))
        threading.Thread(target=work, daemon=True).start()
        return None

    def explain_settings(self, name=None):
        """Show why a model's settings are what they are, by default for the one selected on the Tuning page."""
        model = next((m for m in self.models if m.name == (name or self.tuning_table.selected())), None)
        if model:
            WhyDialog(self, model)

    def set_in_use(self, used: dict):
        """Ollama told which settings its models have."""
        if used != self.tuning:
            self.tuning = used
            if tuning.is_local(self.host) and tuning.fill_drafts(self.measured, self.full_results, used):
                self._save_results()
            self._refresh_tuning(reread=False)

    def settings_changed(self, changes: dict):
        """These models have new settings now: model name -> all options, None for what Ollama decides."""
        if not changes:
            return
        used = {**self.tuning, **{name: {k: v for k, v in options.items() if v is not None}
                                  for name, options in changes.items()}}
        self.shown = {key: value for key, value in self.shown.items() if key[2] not in changes}  # ask again
        if self.edited in changes:
            self.edited = None  # fill the fields again
        self._forget_contexts([name for name in changes if used[name].get("num_ctx") != self._chosen("contexts").get(name)])
        self.pi_page.used = used
        self.set_in_use(used)

    def keep_change(self, change: dict):
        """Remember a change so that it can be undone. Called from worker threads."""
        self.changes = [c for c in self.changes if c is not change] + [change]
        self._save_changes()

    def _save_changes(self):
        try:
            applied.save(self.applied_path, self.changes)
        except OSError as e:
            error = str(e)
            self.call(lambda: self.notify(f"Undo will only work until you close the app. {error}", "warn"))

    def undoable(self, name) -> dict | None:
        return applied.last(self.changes, self.host, name, self.tuning.get(name))

    def last_batch(self) -> list[str]:
        """Models that were changed together last, and can still be undone."""
        found = [c for c in map(self.undoable, [m.name for m in self.models]) if c]
        newest = max((c["batch"] for c in found), default="")
        return [c["model"] for c in found if c["batch"] == newest]

    def apply_settings(self, changes: dict, then=None):
        """Store settings in models, and give Pi the same context for those it has. then(names) follows if it worked.

        Asks first if there are several, or if the context is small for Pi.
        """
        page, host = self.pi_page, self.host
        models = {m.name: m for m in self.models if m.name in changes}
        problem = self.busy_reason()
        if problem or not models:
            self.notify(problem or "These models are no longer installed.", "warn")
            return

        def go(names):
            def done(made):
                self.settings_changed({c["model"]: c["after"] for c in made})
                if then:
                    then(names)
                if not made:
                    return "These settings were already in use."
                both = " and Pi" if any(c["pi"] for c in made) else ""
                return f"Applied to {', '.join(c['model'] for c in made)} in Ollama{both}. Undo puts the old settings back."
            jobs, in_pi = [(models[name], changes[name]) for name in names], set(page.in_pi)
            page._work("Applying settings…", lambda progress: applied.apply(
                host, jobs, page.usage, in_pi, self.keep_change, progress, page.stop_event.is_set), done, "Apply settings")

        def ask():
            rows = []
            for name in models:
                now = self.tuning.get(name) or {}
                size = changes[name].get("num_ctx") or now.get("num_ctx")
                rows.append((name, now, {**changes[name], "num_ctx": size},
                             applied.room_in_pi(size, page.usage)[1] if name in page.in_pi else ""))
            if len(rows) > 1 or rows[0][3]:
                ApplyDialog(self, rows, go)
            else:
                go(list(models))
        if set(models) & set(page.in_pi):
            self.notify("Checking how much context your Pi needs…")
            page.measure(ask)
        else:
            ask()

    def undo_settings(self, names):
        """Put back what these models had before their last change."""
        changes = [c for c in map(self.undoable, names) if c]
        problem = self.busy_reason()
        if problem or not changes:
            self.notify(problem or "There is nothing to undo for this model.", "warn")
            return

        def job(progress):
            for change in changes:
                progress(f"Putting back the settings of {change['model']}…")
                applied.undo(change)
                self.changes = [c for c in self.changes if c is not change]
                self._save_changes()

        def done(_result):
            self.settings_changed({c["model"]: c["before"] for c in changes})
            return "Undone: " + "; ".join(f"{c['model']} has {tuning.describe(c['before'])} again" for c in changes) + "."
        self.pi_page._work("Undoing…", job, done, "Undo")

    def _save_results(self):
        try:
            tuning.save_measured(self.measured_path, self.measured)
            full_context.save(self.full_path, self.full_results)
        except OSError as e:
            self.notify(f"Could not save the test results. {e}", "error")

    def store_thinking(self, model, result):
        self.thinking[model.name] = result
        try:
            thinking.save(self.thinking_path, self.thinking)
        except OSError as e:
            self.notify(f"Could not save the comparison. {e}", "error")
        self._show_hints()

    def set_thinking(self, name, value):
        """Let Pi start a model with this level; None is Pi's own choice."""
        level, host = "" if value is None else pi.level_name(value), self.host
        if level is None:
            self.notify(f"Pi has no level called {value}.", "warn")
            return
        text = thinking.label(value).lower() if value is not None else "as Pi decides"
        self.pi_page._work("Changing Pi…", lambda _progress: pi.set_thinking(host, name, level), lambda _result: (
            self._show_hints(), f"Pi starts {name} with thinking {text} from its next session on.")[1], "Thinking")

    def open_thinking(self):
        model = next((m for m in self.models if m.name == self.tuning_table.selected()), None)
        problem = self.busy_reason()
        if problem or not model:
            self.notify(problem or "Select a model first.", "warn")
            return
        ThinkingDialog(self, model, self.think_values)

    def _think_chosen(self, _event):
        self.think_box.selection_clear()
        name, index = self.tuning_table.selected(), self.think_box.current()
        if name and index >= 0:
            self.set_thinking(name, [None, *self.think_values][index])

    def _show_thinking(self, model, shown):
        """The row about thinking, for models that let you choose."""
        self.think_values = thinking.levels(shown) if model else []
        if not self.think_values:
            self.think_row.grid_remove()
            self.think_label.grid_remove()
            self.think_box.grid_remove()
            return
        name, use = model.name, self.use_of(model.name)
        rec = self.recommended.get(name, NO_RECOMMENDATION)
        level, why_text, measured = thinking.advise(self.think_values, use, thinking.find(self.thinking, model), rec.speed)
        usual = thinking.label(thinking.usual(shown)).lower()
        in_pi, note = name in self.pi_page.in_pi, ""
        if in_pi:
            try:
                now, off_works = pi.thinking_level(self.host, name)
            except pi.PiError as e:
                now, off_works, note = "", True, str(e)
            names = [pi.level_name(v) for v in self.think_values]
            self.think_box.configure(values=["Pi decides", *map(thinking.label, self.think_values)])
            self.think_box.set(thinking.label(self.think_values[names.index(now)]) if now in names else now.capitalize() or "Pi decides")
            if now == "off" and not off_works:
                note = "Pi does not tell Ollama to stop thinking yet. Choose Off here once more to fix that."
        self.think_label.grid()
        self.think_row.grid()
        (self.think_box.grid if in_pi else self.think_box.grid_remove)()
        self.think_hint.configure(text=(
            "How Pi starts this model; /thinking changes it in a session. " if in_pi else "") +
            f"Programs choose this, it can't be stored in the model. Without a choice: {usual}."
            + (f" In a terminal: ollama run {name} --think={str(level).lower()}" if not in_pi or use != "pi" else ""))
        self.think_why.configure(text=f"{why.MEASURED if measured else why.ESTIMATE}: {thinking.label(level)}. {why_text}")
        self.think_note.configure(text=f"⚠ {note}" if note else "")
        ui.show_buttons([self.think_why, self.think_note], {self.think_why, self.think_note} if note else {self.think_why}, anchor="w")

    def store_measurement(self, model, result: dict):
        """Make an auto-tune result the recommendation for its model."""
        self.measured[model.name] = tuning.measurement(result, model.size_bytes, self.hardware)
        try:
            tuning.save_measured(self.measured_path, self.measured)
            for checked in result.get("full") or ():
                full_context.add(self.full_results, model.name, checked)
            if result.get("full"):
                full_context.save(self.full_path, self.full_results)
        except OSError as e:
            self.notify(f"Could not save the auto-tune result. {e}", "error")
        self._refresh_tuning()

    def store_full_result(self, name: str, result: dict):
        full_context.add(self.full_results, name, result)
        try:
            full_context.save(self.full_path, self.full_results)
        except OSError as e:
            self.notify(f"Could not save the test result. {e}", "error")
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
            self.apply_settings({name: options})

    def undo_tuning(self):
        self.undo_settings([self.tuning_table.selected()])

    def use_recommended(self):
        name = self.tuning_table.selected()
        if name:
            self.apply_settings({name: self.recommended[name].options})

    def use_recommended_all(self):
        self.apply_settings({name: rec.options for name, rec in self.recommended.items()
                             if rec.options and rec.options != self.tuning.get(name)})

    def open_autotune(self, context=None):
        """For the model selected on the Tuning page; `context` is the size to start with."""
        model = next((m for m in self.models if m.name == self.tuning_table.selected()), None)
        problem = self.busy_reason()
        if not model:
            return
        if not tuning.is_local(self.host):
            problem = "Auto-tune needs Ollama on this computer."
        if problem:
            self.notify(problem, "warn")
            return
        self.pi_page.measure()
        AutoTuneDialog(self, model, context)

    def open_setup(self):
        problem = self.busy_reason()
        if problem:
            self.notify(problem, "warn")
        else:
            GuidedDialog(self)

    def open_autotune_many(self):
        problem = self.busy_reason()
        if problem:
            self.notify(problem, "warn")
        else:
            self.pi_page.measure()
            AutoTuneManyDialog(self)

    def open_full_context(self, name=None):
        self._open_context_test(FullContextDialog, name)

    def open_max_context(self, name=None):
        self._open_context_test(MaxContextDialog, name)

    def _open_context_test(self, dialog, name):
        problem = self.busy_reason()
        if not self.models:
            problem = "There are no models to test. Install one on the Models page."
        elif not tuning.is_local(self.host):
            problem = "This test needs Ollama on this computer."
        if problem:
            self.notify(problem, "warn")
        else:
            dialog(self, name)

    def reset_tuning(self):
        name = self.tuning_table.selected()
        if name:
            self.apply_settings({name: {}})  # the context stays: Ollama can't forget one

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
        self.connected = None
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
        moved, self.host, self.models = host != self.host, host, models
        if moved:
            self.load_server_settings()  # they can only be changed for Ollama on this computer
        self.live = {}
        self.connected = True
        self.dot.configure(foreground=ui.OK)
        self._refresh_tuning()
        self.home_page.look()
        if models:
            self.notify(message or f"Connected. {len(models)} models installed.",
                        "ok" if message else "info")
        else:
            self.notify("Connected, but no models are installed. Install one on the Models page", "warn")

    def _on_models_failed(self, payload):
        ticket, host, error = payload
        if ticket == self.refresh_id:
            self.connected = False
            self.dot.configure(foreground=ui.ERR)
            self.draw_home()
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
            "tuning": self._benchmark_settings(),
        }
        self.models_page._save_setting("benchmark", {
            **{name: var.get() for name, var in self._option_vars().items()},
            "skipped": [name for name, on in self.included.items() if not on]})
        self.set_running(True)
        self._show_progress(True)
        self.refresh_id += 1  # ignore any model list still on its way
        self.stop_event.clear()
        self.steps_per_model = count_steps(prompts, runs, params["smartness"],
                                           params["long_input"])
        self.benchmark_size = len(chosen)
        self.current = (0, "")
        self.steps_done = 0
        self.started = time.monotonic()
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
            log(f"\nCould not save the results: {e}")
            put(("finished", (None, stopped, str(e))))

    def _on_finished(self, payload):
        folder, stopped, error = payload
        self.set_running(False)
        self._show_progress(False)
        self.note_var.set("")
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
        took = fmt_duration(time.monotonic() - self.started)
        if error:
            self.notify(f"The benchmark ran, but the results could not be saved. {error}", "error")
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
