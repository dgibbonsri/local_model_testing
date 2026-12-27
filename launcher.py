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
from tkinter import messagebox, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from model_testing.ollama_client import list_models, OllamaError
from model_testing.prompts import PROMPTS
from model_testing.runner import run_model
from model_testing.report import write_reports
from model_testing.html_report import collect_ollama_settings


class LauncherApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Model Performance Sweep")
        self.geometry("960x860")
        self.minsize(680, 640)
        self.resizable(True, True)

        self._queue: queue.Queue = queue.Queue()
        self.models = []           # list of model dataclasses (or dicts)
        self.model_var = {}        # name -> BooleanVar for the checklist
        self.prompt_var = {}       # prompt id -> BooleanVar
        self.out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
        self.last_report = None
        self.running = False

        self._build_ui()
        self.after(100, self.refresh_models)
        self._poll_queue()

    # ---------------- UI ----------------

    def _build_ui(self):
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=10, pady=(10, 0))

        self.run_tab = ttk.Frame(self.notebook)
        self.report_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.run_tab, text="▶  Run sweep")
        self.notebook.add(self.report_tab, text="📊  Report")

        self._build_run_tab()
        self._build_report_tab()

        status_bar = ttk.Frame(self)
        status_bar.pack(fill="x", padx=10, pady=0)
        self.status_label = ttk.Label(status_bar, text="Ready", foreground="#555")
        self.status_label.pack(side="left")
        ttk.Label(status_bar, text="Reports auto-populate when a sweep finishes",
                  foreground="#888").pack(side="right")

    # ---------- run tab ----------

    def _build_run_tab(self):
        tab = self.run_tab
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

    # ---------- report tab ----------

    def _build_report_tab(self):
        tab = self.report_tab
        pad = {"padx": 10, "pady": 4}

        hdr = ttk.Frame(tab)
        hdr.pack(fill="x", **pad)
        ttk.Label(hdr, text="Report", font=("Segoe UI", 12, "bold")).pack(side="left")
        self.report_hint = ttk.Label(hdr, text="No report yet — run a sweep first.",
                                     foreground="#888")
        self.report_hint.pack(side="left", padx=10)
        self.report_open_btn = ttk.Button(hdr, text="Open HTML in browser",
                                          command=self.open_report, state="disabled")
        self.report_open_btn.pack(side="right", padx=(6, 0))
        ttk.Button(hdr, text="Refresh", command=self.render_report).pack(side="right")

        # Empty-state label
        self.report_empty = ttk.Label(tab, text="No report yet — run a sweep from the ▶  Run sweep tab.",
                                      foreground="#888")
        self.report_empty.pack(pady=40)

        lb_frame = ttk.LabelFrame(tab, text="Leaderboard  (sorted by overall median tok/s)")
        lb_cols = ["Model", "Family", "Params", "Quant", "Ctx", "Tok/s", "Warmup(ms)", "Sanity", "Error"]
        lb_widths = [260, 90, 70, 90, 90, 90, 100, 90, 160]
        self.leaderboard = ttk.Treeview(lb_frame, columns=lb_cols, show="headings", height=7)
        for col, w in zip(lb_cols, lb_widths):
            self.leaderboard.heading(col, text=col, anchor="w")
            self.leaderboard.column(col, width=w, anchor="w", stretch=(col != "Error"))
        lb_sb = ttk.Scrollbar(lb_frame, command=self.leaderboard.yview)
        self.leaderboard.configure(yscrollcommand=lb_sb.set)
        self.leaderboard.pack(side="left", fill="both", expand=True)
        lb_sb.pack(side="right", fill="y")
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

        st_frame = ttk.LabelFrame(tab, text="Ollama performance settings (current environment)")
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

    def render_report(self):
        """Main thread: populate the native report tab from the latest sweep."""
        if not self.last_report:
            self._set_report_empty(True)
            self.report_hint.configure(text="No report yet — run a sweep first.")
            return

        self._set_report_empty(False)
        self.report_hint.configure(
            text=f"Last sweep: {os.path.basename(self.last_report['dir'])}   (saved to {self.last_report['dir']})")
        self.report_open_btn.configure(state="normal")

        # leaderboard
        for item in self.leaderboard.get_children():
            self.leaderboard.delete(item)
        summaries = self.last_report["summaries"]
        for s in summaries:
            err = (s.get("error") or "")[:60]
            tok = s["overall_median_tokens_per_sec"]
            warmup = s["warmup_ms"]
            self.leaderboard.insert("", "end", values=(
                s["model"], s["family"] or "?", s["parameter_size"] or "?", s["quantization"] or "?",
                f"{s['context_length']:,}" if isinstance(s["context_length"], int) else (s["context_length"] or "not reported"),
                f"{tok:.1f}" if isinstance(tok, (int, float)) else "—",
                f"{warmup:.0f}" if isinstance(warmup, (int, float)) else "—",
                f"{s['sanity_pass_count']}/{s['total_runs']}",
                err if err else "—"))

        # per-model detail
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        lines = []
        for s in summaries:
            lines.append(f"── {s['model']} ──")
            lines.append(f"   family={s['family'] or '?'}  params={s['parameter_size'] or '?'}  "
                         f"quant={s['quantization'] or '?'}  ctx={s['context_length'] or 'not reported'}")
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
                        f"ttft={md_ttft if md_ttft is not None else '—'} ms  "
                        f"latency={md_lat if md_lat is not None else '—'} ms  "
                        f"sanity={p['sanity_pass_count']}/{p['runs_completed']}"
                    )
                    if p.get("error"):
                        lines.append(f"      error: {p['error']}")
            if s.get("warmup_ms") is not None:
                lines.append(f"   warmup: {s['warmup_ms']:.0f} ms")
            lines.append("")
        self.detail_text.insert("end", "\n".join(lines))
        self.detail_text.configure(state="disabled")

        # settings
        self.settings_text.configure(state="normal")
        self.settings_text.delete("1.0", "end")
        out = []
        for item in collect_ollama_settings():
            val = item["value"] if item["value"] else "not set — using server default"
            out.append(f"{item['name']:<34} {val}")
            out.append(f"    {item['effect']}")
            if item["set_via"]:
                out.append(f"    fix: {item['set_via']}")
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
                elif kind == "done":
                    self.running = False
                    self.run_btn.configure(state="normal", text="▶  Run sweep")
                    if payload in ("ok", "errors"):
                        self.open_btn.configure(state="normal")
                        self.status_label.configure(
                            text="Sweep complete — view report" if payload == "ok"
                            else "Sweep finished with errors — see log",
                            foreground="#2e7d32" if payload == "ok" else "#b26a00")
                        self.render_report()
                        self.notebook.select(self.report_tab)
                    else:
                        self.open_btn.configure(state="disabled")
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
            "smartness": bool(self.smartness_var.get()),
            "prompt_filter": set(prompt_ids) if len(prompt_ids) < len(PROMPTS) else None,
        }

        self.running = True
        self.run_btn.configure(state="disabled", text="Running…")
        self.open_btn.configure(state="disabled")
        self.last_report = None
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
            t0 = time.perf_counter()
            try:
                res = run_model(host, m, runs=runs, timeout=timeout,
                                prompt_filter=prompt_filter, verbose=verbose,
                                smartness=smartness)
            except Exception as e:
                res = {"model": m.name, "family": m.family, "parameter_size": m.parameter_size,
                       "quantization": m.quantization, "context_length": m.context_length,
                       "runner": m.runner, "size_bytes": m.size_bytes,
                       "capabilities": m.capabilities, "warmup_ms": None,
                       "prompts": [], "error": f"unexpected: {e}"}
            results.append(res)

            dt = time.perf_counter() - t0
            status = "OK" if not res.get("error") else f"ERROR: {res['error']}"
            warmup = res.get("warmup_ms")
            self.log_write(f"  {status}  ({dt:.1f}s, warmup {warmup} ms)")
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
            self.last_report = report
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
