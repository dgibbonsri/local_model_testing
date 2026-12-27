#!/usr/bin/env python
"""Graphical launcher for the local-model performance sweep.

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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from model_testing.metrics import fmt_seconds, fmt_size_gb
from model_testing.ollama_client import list_models, OllamaError
from model_testing.prompts import PROMPTS
from model_testing.runner import run_model
from model_testing.report import list_reports, load_report, write_reports
from model_testing.html_report import collect_ollama_settings, settings_help
from model_testing import tuning


class LauncherApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Model Performance Sweep")
        # Fonts follow the display's DPI, so sizes given in pixels have to as well.
        self.ui_scale = max(1.0, self.winfo_fpixels("1i") / 96.0)
        width = min(self._px(1000), int(self.winfo_screenwidth() * 0.95))
        height = min(self._px(860), int(self.winfo_screenheight() * 0.88))
        self.geometry(f"{width}x{height}")
        self.minsize(min(self._px(680), width), min(self._px(480), height))
        self.resizable(True, True)

        self._queue: queue.Queue = queue.Queue()
        self.models = []           # list of model dataclasses (or dicts)
        self.model_var = {}        # name -> BooleanVar for the checklist
        self.prompt_var = {}       # prompt id -> BooleanVar
        self.out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
        self.last_report = None    # report shown on the Report tab
        self.finished_dir = None   # folder of the sweep that just finished
        self.report_paths = {}     # picker label -> sweep folder
        self.running = False
        self.tuning_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tuning.json")
        self.tuning = {}           # model name -> {option: value}
        self.recommended = {}      # model name -> (options, reason)
        self.hardware = tuning.detect_hardware()

        self._build_ui()
        try:
            self.tuning = tuning.load_tuning(self.tuning_path)
        except ValueError as e:
            messagebox.showwarning("Tuning settings ignored", str(e))
        self.refresh_reports()
        self.after(100, self.refresh_models)
        self._poll_queue()

    # ---------------- UI ----------------

    def _px(self, size: int) -> int:
        return int(size * self.ui_scale)

    def _scrollable(self, parent):
        """Return a frame inside `parent` that scrolls when the window is too short for it."""
        canvas = tk.Canvas(parent, highlightthickness=0, borderwidth=0,
                           background=ttk.Style().lookup("TFrame", "background") or "#d9d9d9")
        sb = ttk.Scrollbar(parent, command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = ttk.Frame(canvas)
        window = canvas.create_window(0, 0, anchor="nw", window=inner)

        def fit(_event=None):
            height = max(inner.winfo_reqheight(), canvas.winfo_height())
            canvas.itemconfigure(window, width=canvas.winfo_width(), height=height)
            canvas.configure(scrollregion=(0, 0, canvas.winfo_width(), height))
        inner.bind("<Configure>", fit)
        canvas.bind("<Configure>", fit)

        def wheel(event, step=None):
            # Lists and text boxes scroll themselves.
            if (str(event.widget).startswith(str(canvas))
                    and event.widget.winfo_class() not in ("Text", "Treeview", "TSpinbox")):
                canvas.yview_scroll(step or (-1 if event.delta > 0 else 1), "units")
        canvas.configure(yscrollincrement=self._px(30))
        self.bind_all("<MouseWheel>", wheel, add="+")
        if self.tk.call("tk", "windowingsystem") == "x11":
            self.bind_all("<Button-4>", lambda e: wheel(e, -1), add="+")
            self.bind_all("<Button-5>", lambda e: wheel(e, 1), add="+")
        return inner

    def _build_ui(self):
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=10, pady=(10, 0))

        self.run_tab = ttk.Frame(self.notebook)
        self.report_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.run_tab, text="▶  Run sweep")
        self.tuning_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.tuning_tab, text="⚙  Tuning")
        self.notebook.add(self.report_tab, text="📊  Report")

        self._build_run_tab()
        self._build_tuning_tab()
        self._build_report_tab()

        status_bar = ttk.Frame(self)
        status_bar.pack(fill="x", padx=10, pady=0)
        self.status_label = ttk.Label(status_bar, text="Ready", foreground="#555")
        self.status_label.pack(side="left")
        ttk.Label(status_bar, text="Reports auto-populate when a sweep finishes",
                  foreground="#888").pack(side="right")

    # ---------- run tab ----------

    def _build_run_tab(self):
        tab = self._scrollable(self.run_tab)
        pad = {"padx": 10, "pady": 4}

        # ---- connection ----
        conn = ttk.LabelFrame(tab, text="Connection")
        conn.pack(fill="x", **pad)
        ttk.Label(conn, text="Host").grid(row=0, column=0, sticky="w", padx=8, pady=6)
        self.host_var = tk.StringVar(value="http://localhost:11434")
        ttk.Entry(conn, textvariable=self.host_var).grid(row=0, column=1, sticky="ew", padx=8, pady=6)
        conn.columnconfigure(1, weight=1)
        ttk.Button(conn, text="Refresh", command=self.refresh_models).grid(
            row=0, column=2, padx=8, pady=6)

        # ---- options ----
        opts = ttk.LabelFrame(tab, text="Options")
        opts.pack(fill="x", **pad)
        ttk.Label(opts, text="Runs per prompt").grid(row=0, column=0, sticky="w", padx=8, pady=6)
        self.runs_var = tk.IntVar(value=3)
        ttk.Spinbox(opts, from_=1, to=10, textvariable=self.runs_var, width=5).grid(
            row=0, column=1, sticky="w", pady=6)
        ttk.Label(opts, text="Timeout (s)").grid(row=0, column=2, sticky="w", padx=(16, 2), pady=6)
        self.timeout_var = tk.DoubleVar(value=180.0)
        ttk.Spinbox(opts, from_=10, to=600, increment=10, textvariable=self.timeout_var, width=6).grid(
            row=0, column=3, sticky="w", pady=6)
        self.verbose_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(opts, text="Verbose output", variable=self.verbose_var).grid(
            row=0, column=4, sticky="w", padx=(16, 0), pady=6)
        self.stop_on_error_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Stop on first error", variable=self.stop_on_error_var).grid(
            row=0, column=5, sticky="w", padx=(16, 8), pady=6)
        self.smartness_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Run smartness tests", variable=self.smartness_var).grid(
            row=0, column=6, sticky="w", padx=(16, 0), pady=6)
        self.use_tuning_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(opts, text="Use tuning settings (see Tuning tab)",
                        variable=self.use_tuning_var).grid(
            row=1, column=0, columnspan=4, sticky="w", padx=8, pady=(0, 6))


        # ---- prompts ----
        pf = ttk.LabelFrame(tab, text="Prompt suite")
        pf.pack(fill="x", **pad)
        for i, p in enumerate(PROMPTS):
            var = tk.BooleanVar(value=True)
            self.prompt_var[p["id"]] = var
            ttk.Checkbutton(pf, text=f"{p['label']}  (max {p['max_tokens']} tokens)",
                            variable=var).grid(row=0, column=i, sticky="w", padx=8, pady=6)

        # ---- models ----
        mf = ttk.LabelFrame(tab, text="Models  (check to include)")
        mf.pack(fill="both", expand=True, **pad)
        self.model_list_frame = mf

        btns = ttk.Frame(tab)
        btns.pack(fill="x", padx=10, pady=4)
        ttk.Button(btns, text="Select all", command=self.select_all).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text="Select none", command=self.select_none).pack(side="left")
        ttk.Button(btns, text="Refresh list", command=self.refresh_models).pack(side="right")

        # ---- actions ----
        action = ttk.Frame(tab)
        action.pack(fill="x", padx=10, pady=(2, 8))
        self.run_btn = ttk.Button(action, text="▶  Run sweep", command=self.start_run)
        self.run_btn.pack(side="left")
        self.open_btn = ttk.Button(action, text="Open HTML report",
                                   command=self.open_report, state="disabled")
        self.open_btn.pack(side="left", padx=8)
        ttk.Button(action, text="Quit", command=self.destroy).pack(side="right")

        # ---- log ----
        log_frame = ttk.LabelFrame(tab, text="Progress")
        log_frame.pack(fill="both", expand=True, padx=10, pady=(0, 8))
        self.log = tk.Text(log_frame, height=10, state="disabled",
                           font=("Consolas", 10), wrap="word", bg="#0d1117", fg="#c9d1d9",
                           insertbackground="#c9d1d9", borderwidth=0, highlightthickness=0)
        sb = ttk.Scrollbar(log_frame, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        self.log.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    # ---------- tuning tab ----------

    def _build_tuning_tab(self):
        tab = self._scrollable(self.tuning_tab)
        pad = {"padx": 10, "pady": 4}
        ttk.Label(tab, text=self.hardware.describe()).pack(fill="x", padx=10, pady=(10, 4))

        table = ttk.LabelFrame(tab, text="Settings per model  (click one to edit)")
        table.pack(fill="x", **pad)
        cols = [("Model", 230), ("Your settings", 250), ("Recommended", 250)]
        self.tuning_table = ttk.Treeview(table, columns=[c for c, _ in cols], show="headings",
                                         height=7, selectmode="browse")
        for col, width in cols:
            self.tuning_table.heading(col, text=col, anchor="w")
            self.tuning_table.column(col, width=self._px(width), anchor="w")
        sb = ttk.Scrollbar(table, command=self.tuning_table.yview)
        self.tuning_table.configure(yscrollcommand=sb.set)
        self.tuning_table.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tuning_table.bind("<<TreeviewSelect>>", lambda _e: self._show_tuning())

        edit = ttk.LabelFrame(tab, text="Edit  (blank = Ollama's default)")
        edit.pack(fill="x", **pad)
        self.tuning_vars = {}
        for row, (key, label, _lo, _hi, effect) in enumerate(tuning.OPTIONS):
            var = tk.StringVar()
            self.tuning_vars[key] = var
            ttk.Label(edit, text=label).grid(row=row, column=0, sticky="nw", padx=8, pady=4)
            ttk.Entry(edit, textvariable=var, width=10).grid(row=row, column=1, sticky="nw", pady=4)
            ttk.Label(edit, text=effect, wraplength=self._px(660), foreground="#555").grid(
                row=row, column=2, sticky="w", padx=12, pady=4)
        self.tuning_reason = ttk.Label(edit, text="", wraplength=self._px(880))
        self.tuning_reason.grid(row=3, column=0, columnspan=3, sticky="w", padx=8, pady=(4, 6))

        btns = ttk.Frame(tab)
        btns.pack(fill="x", **pad)
        for text, command in (("Apply", self.apply_tuning),
                              ("Use recommended", self.use_recommended),
                              ("Use recommended for all", self.use_recommended_all),
                              ("Reset to default", self.reset_tuning),
                              ("Save as Ollama model…", self.save_tuned_model)):
            ttk.Button(btns, text=text, command=command).pack(side="left", padx=(0, 6))

        how = ttk.LabelFrame(tab, text="How to set these")
        how.pack(fill="both", expand=True, **pad)
        text = tk.Text(how, height=8, wrap="word", font=("Consolas", 10), bg="#ffffff",
                       fg="#1a1a1a", borderwidth=0, highlightthickness=0)
        text.insert("end", tuning.HOW_TO)
        text.configure(state="disabled")
        sb = ttk.Scrollbar(how, command=text.yview)
        text.configure(yscrollcommand=sb.set)
        text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    def _current_host(self) -> str:
        return self.host_var.get().strip().rstrip("/") or "http://localhost:11434"

    def _refresh_tuning(self):
        """Recompute recommendations and redraw the table, keeping the selection."""
        selected = self._selected_tuning_model()
        local = tuning.is_local(self._current_host())
        oom = tuning.find_oom(self.out_dir) if local else {}
        self.recommended = {
            m.name: tuning.recommend(m.name, m.size_bytes, m.context_length, self.hardware, oom)
            if local else ({}, "No recommendation: Ollama is running on another computer.")
            for m in self.models}
        self.tuning_table.delete(*self.tuning_table.get_children())
        for m in self.models:
            self.tuning_table.insert("", "end", iid=m.name, values=(
                m.name, tuning.describe(self.tuning.get(m.name)),
                tuning.describe(self.recommended[m.name][0])))
        names = [m.name for m in self.models]
        if names:
            self.tuning_table.selection_set(selected if selected in names else names[0])
        self._show_tuning()

    def _selected_tuning_model(self):
        selection = self.tuning_table.selection()
        return selection[0] if selection else None

    def _show_tuning(self):
        name = self._selected_tuning_model()
        for key, var in self.tuning_vars.items():
            var.set(self.tuning.get(name, {}).get(key, ""))
        options, reason = self.recommended.get(name, ({}, ""))
        self.tuning_reason.configure(
            text=f"Recommended for {name}: {tuning.describe(options)}. {reason}" if name else "")

    def _store_tuning(self, changes: dict):
        updated = {**self.tuning, **changes}
        try:
            tuning.save_tuning(self.tuning_path, updated)
        except OSError as e:
            messagebox.showerror("Could not save settings", str(e))
            return
        self.tuning = updated
        self._refresh_tuning()
        self.status_label.configure(text="Tuning settings saved", foreground="#2e7d32")

    def _read_tuning_fields(self):
        try:
            return tuning.clean({k: v.get() for k, v in self.tuning_vars.items()})
        except ValueError as e:
            messagebox.showwarning("Check the settings", str(e))
            return None

    def apply_tuning(self):
        name, options = self._selected_tuning_model(), self._read_tuning_fields()
        if name and options is not None:
            self._store_tuning({name: options})

    def use_recommended(self):
        name = self._selected_tuning_model()
        if name:
            self._store_tuning({name: self.recommended[name][0]})

    def use_recommended_all(self):
        self._store_tuning({name: options for name, (options, _) in self.recommended.items()})

    def reset_tuning(self):
        name = self._selected_tuning_model()
        if name:
            self._store_tuning({name: {}})

    def save_tuned_model(self):
        source, options = self._selected_tuning_model(), self._read_tuning_fields()
        if not source or options is None:
            return
        if not options:
            messagebox.showwarning("Nothing to save", "Enter at least one setting first.")
            return
        new_name = simpledialog.askstring(
            "Save as Ollama model", f"Creates a copy of {source} with {tuning.describe(options)}.\n"
            "The original is not changed. Name for the copy:",
            initialvalue=f"{source}-tuned", parent=self)
        new_name = (new_name or "").strip()
        if not new_name:
            return
        host = self._current_host()

        def work():
            try:
                full = new_name if ":" in new_name.rsplit("/", 1)[-1] else f"{new_name}:latest"
                if full.lower() in {m.name.lower() for m in list_models(host)}:
                    raise OllamaError(f"A model called {full} already exists. Choose another name.")
                tuning.create_tuned_model(host, source, new_name, options)
                self._queue.put(("model_saved", (new_name, None)))
            except Exception as e:
                self._queue.put(("model_saved", (new_name, str(e))))
        threading.Thread(target=work, daemon=True).start()

    # ---------- report tab ----------

    def _build_report_tab(self):
        tab = self.report_tab
        pad = {"padx": 10, "pady": 4}

        hdr = ttk.Frame(tab)
        hdr.pack(fill="x", **pad)
        ttk.Label(hdr, text="Report", font=("Segoe UI", 12, "bold")).pack(side="left")
        self.report_picker = ttk.Combobox(hdr, state="readonly", width=44)
        self.report_picker.pack(side="left", padx=(10, 0))
        self.report_picker.bind("<<ComboboxSelected>>", lambda _e: self._open_picked_report())
        self.report_hint = ttk.Label(hdr, text="No report yet — run a sweep first.",
                                     foreground="#888")
        self.report_hint.pack(side="left", padx=10)
        self.report_open_btn = ttk.Button(hdr, text="Open HTML in browser",
                                          command=self.open_report, state="disabled")
        self.report_open_btn.pack(side="right", padx=(6, 0))
        ttk.Button(hdr, text="Refresh", command=self.refresh_reports).pack(side="right")

        # Empty-state label
        self.report_empty = ttk.Label(tab, text="No report yet — run a sweep from the ▶  Run sweep tab.",
                                      foreground="#888")
        self.report_empty.pack(pady=40)

        lb_frame = ttk.LabelFrame(tab, text="Leaderboard  (sorted by overall median tok/s)")
        lb_cols = ["Model", "Released", "Country", "Family", "Params", "Quant", "Size (GB)", "Ctx", "Tok/s", "Warmup (s)", "Sanity", "Settings", "Error"]
        lb_widths = [190, 90, 90, 90, 70, 80, 80, 90, 60, 90, 70, 190, 160]
        self.leaderboard = ttk.Treeview(lb_frame, columns=lb_cols, show="headings", height=7)
        for col, w in zip(lb_cols, lb_widths):
            self.leaderboard.heading(col, text=col, anchor="w")
            self.leaderboard.column(col, width=self._px(w), anchor="w", stretch=False)
        lb_sb = ttk.Scrollbar(lb_frame, command=self.leaderboard.yview)
        lb_xsb = ttk.Scrollbar(lb_frame, orient="horizontal", command=self.leaderboard.xview)
        self.leaderboard.configure(yscrollcommand=lb_sb.set, xscrollcommand=lb_xsb.set)
        lb_xsb.pack(side="bottom", fill="x")
        lb_sb.pack(side="right", fill="y")
        self.leaderboard.pack(side="left", fill="both", expand=True)
        lb_frame.pack(fill="both", expand=True, **pad)

        det_frame = ttk.LabelFrame(tab, text="Per-model detail")
        det_frame.pack(fill="both", expand=True, **pad)
        self.detail_text = tk.Text(det_frame, height=8, wrap="word", state="disabled",
                                   font=("Consolas", 10), bg="#ffffff", fg="#1a1a1a",
                                   borderwidth=0, highlightthickness=0)
        det_sb = ttk.Scrollbar(det_frame, command=self.detail_text.yview)
        self.detail_text.configure(yscrollcommand=det_sb.set)
        self.detail_text.pack(side="left", fill="both", expand=True)
        det_sb.pack(side="right", fill="y")

        st_frame = ttk.LabelFrame(tab, text="Ollama server settings (apply to every model)")
        st_frame.pack(fill="both", expand=True, **pad)
        self.settings_text = tk.Text(st_frame, height=6, wrap="word", state="disabled",
                                     font=("Consolas", 9), bg="#ffffff", fg="#1a1a1a",
                                     borderwidth=0, highlightthickness=0)
        st_sb = ttk.Scrollbar(st_frame, command=self.settings_text.yview)
        self.settings_text.configure(yscrollcommand=st_sb.set)
        self.settings_text.pack(side="left", fill="both", expand=True)
        st_sb.pack(side="right", fill="y")

        self.report_body_frames = (lb_frame, det_frame, st_frame)
        self._set_report_empty(True)

    # ---------- report rendering ----------

    def _set_report_empty(self, empty: bool):
        if empty:
            self.report_empty.pack(pady=40)
            for f in self.report_body_frames:
                f.pack_forget()
        else:
            self.report_empty.pack_forget()
            for f in self.report_body_frames:
                # re-pack preserving order
                f.pack(fill="both", expand=True, padx=10, pady=4)

    def refresh_reports(self, select: str | None = None):
        """Reload the list of saved sweeps; show `select`, else the current one, else the newest."""
        reports = list_reports(self.out_dir)
        self.report_paths = dict(reports)
        labels = [label for label, _ in reports]
        self.report_picker.configure(values=labels)
        if not labels:
            self.report_picker.set("")
            self.last_report = None
            self.report_open_btn.configure(state="disabled")
            self.open_btn.configure(state="disabled")
            self.render_report()
            return
        wanted = select or (self.last_report or {}).get("dir")
        self.report_picker.set(next((lb for lb, path in reports if path == wanted), labels[0]))
        self._open_picked_report()

    def _open_picked_report(self):
        path = self.report_paths.get(self.report_picker.get())
        if not path:
            return
        try:
            self.last_report = load_report(path)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            messagebox.showerror("Could not open results", f"{path}\n\n{e}")
            return
        self.open_btn.configure(state="normal")
        self.render_report()

    def render_report(self):
        """Main thread: populate the native report tab from self.last_report."""
        if not self.last_report:
            self._set_report_empty(True)
            self.report_hint.configure(text="No report yet — run a sweep first.")
            return

        self._set_report_empty(False)
        self.report_hint.configure(
            text=f"Folder: results/{os.path.basename(self.last_report['dir'])}")
        self.report_open_btn.configure(state="normal")

        # leaderboard
        for item in self.leaderboard.get_children():
            self.leaderboard.delete(item)
        summaries = self.last_report["summaries"]
        for s in summaries:
            err = (s.get("error") or "")[:60]
            tok = s["overall_median_tokens_per_sec"]
            self.leaderboard.insert("", "end", values=(
                s["model"], s["release_date"] or "—", s["country"] or "—", s["family"] or "?", s["parameter_size"] or "?", s["quantization"] or "?",
                fmt_size_gb(s["size_bytes"]),
                f"{s['context_length']:,}" if isinstance(s["context_length"], int) else (s["context_length"] or "not reported"),
                f"{tok:.1f}" if isinstance(tok, (int, float)) else "—",
                fmt_seconds(s["warmup_ms"]),
                f"{s['sanity_pass_count']}/{s['total_runs']}",
                tuning.describe(s["tuning"]), err if err else "—"))

        # per-model detail
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        lines = []
        for s in summaries:
            lines.append(f"── {s['model']} ──")
            lines.append(f"   released={s['release_date'] or '—'}  by={s['developer'] or '—'} ({s['country'] or '—'})  family={s['family'] or '?'}  params={s['parameter_size'] or '?'}  "
                         f"quant={s['quantization'] or '?'}  size={fmt_size_gb(s['size_bytes'])} GB  ctx={s['context_length'] or 'not reported'}")
            if s.get("error"):
                lines.append(f"   ERROR: {s['error']}")
            elif not s.get("prompts"):
                lines.append("   (no prompt results)")
            else:
                for p in s["prompts"]:
                    md_tok = p["median_eval_tokens_per_sec"]
                    md_ttft = p["median_ttft_ms"]
                    md_lat = p["median_latency_ms"]
                    lines.append(
                        f"   {p['label']:<22} runs={p['runs_completed']}  "
                        f"tok/s={md_tok if md_tok is not None else '—'}  "
                        f"ttft={fmt_seconds(md_ttft)} s  "
                        f"latency={fmt_seconds(md_lat)} s  "
                        f"sanity={p['sanity_pass_count']}/{p['runs_completed']}"
                    )
                    if p.get("error"):
                        lines.append(f"      error: {p['error']}")
            lines.append(f"   settings used: {tuning.describe(s['tuning'])}")
            if s["recommended"]:
                lines.append(f"   recommended:   {tuning.describe(s['recommended']['options'])}")
                lines.append(f"      {s['recommended']['reason']}")
            if s.get("warmup_ms") is not None:
                lines.append(f"   warmup: {fmt_seconds(s['warmup_ms'])} s")
            lines.append("")
        self.detail_text.insert("end", "\n".join(lines))
        self.detail_text.configure(state="disabled")

        # settings
        self.settings_text.configure(state="normal")
        self.settings_text.delete("1.0", "end")
        out = [settings_help(), ""]
        for item in collect_ollama_settings():
            val = item["value"] if item["value"] else "not set — using server default"
            out.append(f"{item['name']:<34} {val}")
            out.append(f"    {item['effect']}")
            if item["set_via"]:
                out.append(f"    example: {item['set_via']}")
            out.append("")
        self.settings_text.insert("end", "\n".join(out))
        self.settings_text.configure(state="disabled")

    # ---------- model list ----------

    def refresh_models(self):
        host = self.host_var.get().strip().rstrip("/") or "http://localhost:11434"
        try:
            self.models = list_models(host)
        except OllamaError as e:
            self.status_label.configure(text=f"Error: {e}", foreground="#c62828")
            messagebox.showerror("Ollama unreachable",
                                 f"Could not reach Ollama at {host}\n\n{e}")
            return
        except Exception as e:
            self.status_label.configure(text=f"Error: {e}", foreground="#c62828")
            messagebox.showerror("Unexpected error", str(e))
            return

        self.status_label.configure(
            text=f"Found {len(self.models)} model(s) at {host}", foreground="#555")
        old = {name: self.model_var[name].get() for name in self.model_var}
        for w in self.model_list_frame.winfo_children():
            w.destroy()
        self.model_var = {}
        for i, m in enumerate(self.models):
            var = tk.BooleanVar(value=old.get(m.name, True))
            self.model_var[m.name] = var
            label = f"{m.name}   —  {m.family or '?'}, {m.parameter_size or '?'}, {m.quantization or '?'}"
            ttk.Checkbutton(self.model_list_frame, text=label, variable=var).grid(
                row=i, column=0, sticky="w", padx=8, pady=2)
        self.model_list_frame.columnconfigure(0, weight=1)
        self._refresh_tuning()

    def select_all(self):
        for v in self.model_var.values():
            v.set(True)

    def select_none(self):
        for v in self.model_var.values():
            v.set(False)

    # ---------- run ----------

    def log_write(self, text: str):
        # Safe to call from the worker thread: just enqueues a message.
        self._queue.put(("log", text))

    def _poll_queue(self):
        # Main-thread consumer — scheduled recurring via after().
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "log":
                    self.log.configure(state="normal")
                    self.log.insert("end", payload + "\n")
                    self.log.see("end")
                    self.log.configure(state="disabled")
                elif kind == "model_saved":
                    name, error = payload
                    if error:
                        messagebox.showerror("Could not save the model", error)
                    else:
                        self.refresh_models()
                        messagebox.showinfo("Model saved", f"Created {name}.\n\n"
                                            f"Use it with:  ollama run {name}\n"
                                            f"Remove it with:  ollama rm {name}")
                elif kind == "done":
                    self._refresh_tuning()
                    self.running = False
                    self.run_btn.configure(state="normal", text="▶  Run sweep")
                    if payload in ("ok", "errors"):
                        self.refresh_reports(select=self.finished_dir)
                        self.status_label.configure(
                            text="Sweep complete — view report" if payload == "ok"
                            else "Sweep finished with errors — see log",
                            foreground="#2e7d32" if payload == "ok" else "#b26a00")
                        self.notebook.select(self.report_tab)
                    else:
                        self.status_label.configure(text="Sweep failed — see log", foreground="#c62828")
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    def start_run(self):
        if self.running:
            return
        # Snapshot everything on the main thread — tkinter vars are not
        # thread-safe, so the worker only sees plain values.
        selected = [m for m in self.models if self.model_var.get(m.name) and self.model_var[m.name].get()]
        if not selected:
            messagebox.showwarning("Nothing selected", "Check at least one model to run.")
            return
        prompt_ids = [p["id"] for p in PROMPTS if self.prompt_var[p["id"]].get()]
        if not prompt_ids:
            messagebox.showwarning("No prompts", "Check at least one prompt.")
            return

        params = {
            "host": self.host_var.get().strip().rstrip("/") or "http://localhost:11434",
            "runs": int(self.runs_var.get()),
            "timeout": float(self.timeout_var.get()),
            "verbose": bool(self.verbose_var.get()),
            "stop_on_error": bool(self.stop_on_error_var.get()),
            "tuning": dict(self.tuning) if self.use_tuning_var.get() else {},
            "smartness": bool(self.smartness_var.get()),
            "prompt_filter": set(prompt_ids) if len(prompt_ids) < len(PROMPTS) else None,
        }

        self.running = True
        self.run_btn.configure(state="disabled", text="Running…")
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

        thread = threading.Thread(target=self._run_thread, args=(selected, prompt_ids, params), daemon=True)
        thread.start()

    def _run_thread(self, selected, prompt_ids, params):
        host = params["host"]
        runs = params["runs"]
        timeout = params["timeout"]
        verbose = params["verbose"]
        stop_on_error = params["stop_on_error"]
        smartness = params["smartness"]
        prompt_filter = params["prompt_filter"]

        self.log_write(f"Host: {host}")
        self.log_write(f"Models: {len(selected)}  |  runs per prompt: {runs}  |  timeout: {timeout:.0f}s")
        self.log_write(f"Prompts: {', '.join(prompt_ids)}")
        self.log_write("")

        results = []
        stop = False
        for m in selected:
            if stop:
                break
            self.log_write(f"=== {m.name} ===")
            options = params["tuning"].get(m.name) or {}
            self.log_write(f"  settings: {tuning.describe(options)}")
            t0 = time.perf_counter()
            try:
                res = run_model(host, m, runs=runs, timeout=timeout,
                                prompt_filter=prompt_filter, verbose=verbose,
                                smartness=smartness, tuning=options)
            except Exception as e:
                res = {"model": m.name, "family": m.family, "parameter_size": m.parameter_size,
                       "quantization": m.quantization, "context_length": m.context_length,
                       "runner": m.runner, "size_bytes": m.size_bytes,
                       "capabilities": m.capabilities, "tuning": options, "warmup_ms": None,
                       "prompts": [], "error": f"unexpected: {e}"}
            results.append(res)

            dt = time.perf_counter() - t0
            status = "OK" if not res.get("error") else f"ERROR: {res['error']}"
            self.log_write(f"  {status}  ({dt:.1f}s, warmup {fmt_seconds(res.get('warmup_ms'))} s)")
            if not res.get("error"):
                sanity = sum(1 for p in res["prompts"] for r in p.get("runs", []) if r.get("sanity_pass"))
                total = sum(len(p.get("runs", [])) for p in res["prompts"])
                self.log_write(f"  sanity {sanity}/{total} runs passed")
            self.log_write("")

            if res.get("error") and stop_on_error:
                self.log_write("Stopping after first error.")
                stop = True

        try:
            os.makedirs(self.out_dir, exist_ok=True)
            self.log_write("Writing reports…")
            report = write_reports(results, self.out_dir, host, runs)
            self.finished_dir = report["dir"]
            self.log_write(f"Done. Saved: {report['dir']}")
            self.log_write(f"  HTML: {report['html']}")
            any_errors = any(r.get("error") for r in results)
            self._queue.put(("done", "ok" if not any_errors else "errors"))
        except Exception as e:
            self.log_write(f"Failed to write reports: {e}")
            self._queue.put(("done", None))

    def open_report(self):
        if not self.last_report:
            return
        path = self.last_report["html"]
        if not os.path.exists(path):
            messagebox.showerror("Missing file", f"Report not found:\n{path}")
            return
        try:
            if sys.platform.startswith("win"):
                os.startfile(path)  # noqa: S606 — intentional, local report
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception as e:
            messagebox.showerror("Could not open report", f"{e}\n\nPath: {path}")


def main():
    app = LauncherApp()
    app.mainloop()


if __name__ == "__main__":
    main()
