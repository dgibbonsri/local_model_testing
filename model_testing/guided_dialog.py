"""Window that sets up a model from start to end: programs, download, best settings, and Pi."""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox, ttk

from . import applied, guided, pi, pi_context, pi_places, programs, tuning, ui
from .metrics import fmt_duration
from .ollama_client import full_name, list_models, OllamaError, pull_model
from .uses import USES

STATES = {"running": ("Working…", "active"), "done": ("✓", "best"), "failed": ("✗", "error"), "stopped": ("–", "warn")}


class GuidedDialog(tk.Toplevel):
    def __init__(self, app, use=None):
        super().__init__(app)
        self.app, self.host = app, app.host
        self.use = use or ("pi" if app.pi_page.version else "chat")
        self.busy = False
        self.progress = {}  # step key -> (state, text) of this run
        self.todo = None    # the steps of this run
        self.doing = None   # and its model
        self.stop_event = threading.Event()
        px = app.px
        self.title("Set up a model")
        self.configure(background=ui.BG)
        ui.size_window(self, px, 980, 780, (880, 640))
        self.protocol("WM_DELETE_WINDOW", self.close)
        box = ui.card(self, "Set up a model, with the best settings for this computer", px)
        box.outer.pack(fill="both", expand=True, padx=px(12), pady=px(12))

        ttk.Label(box, text="1   What will you use it for?", style="Head.TLabel").pack(anchor="w")
        row = ttk.Frame(box, style="Plain.TFrame")
        row.pack(fill="x", pady=(px(4), 0))
        self.use_buttons = {}
        for key, u in USES.items():
            self.use_buttons[key] = ttk.Button(row, text=u.name, command=lambda k=key: self.choose_use(k))
            self.use_buttons[key].pack(side="left", padx=(0, px(6)))
        self.use_about = ttk.Label(box, style="Muted.TLabel", justify="left")
        ui.wrap(self.use_about, box)
        self.use_about.pack(anchor="w", pady=(px(4), px(8)))

        bottom = ttk.Frame(box, style="Plain.TFrame")
        bottom.pack(side="bottom", fill="x", pady=(px(8), 0))
        ttk.Button(bottom, text="Close", command=self.close).pack(side="right")
        ui.full_screen(self, bottom).pack(side="right", padx=px(6))
        self.start_btn = ttk.Button(bottom, text="Set up", style="Accent.TButton", command=self.start)
        self.stop_btn = ttk.Button(bottom, text="Stop", style="Danger.TButton", command=self.stop)
        self.message = ttk.Label(box, style="Card.TLabel", justify="left")
        ui.wrap(self.message, box)
        self.message.pack(side="bottom", anchor="w", pady=(px(8), 0))
        self.bar = ttk.Progressbar(box, maximum=1.0)
        self.steps = ui.Table(box, [("text", "Step", 230, "w", True), ("detail", "About", 380, "w", True),
                                    ("state", "Status", 260, "w", True)], px, height=5)
        self.steps.pack(side="bottom", fill="x")
        row = ttk.Frame(box, style="Plain.TFrame")
        row.pack(side="bottom", fill="x", pady=(px(10), px(4)))
        ttk.Label(row, text="3   What will be done", style="Head.TLabel").pack(side="left")
        self.tune = tk.BooleanVar(value=True)
        self.tune_box = ttk.Checkbutton(row, text="Test settings to find the best (otherwise they are estimated)",
                                        variable=self.tune, command=self.draw)
        self.tune_box.pack(side="right")

        ttk.Label(box, text="2   Which model?", style="Head.TLabel").pack(anchor="w", pady=(0, px(4)))
        self.models = ui.Table(box, [
            ("name", "Model", 190, "w", True), ("good", "Good for", 150, "w", False), ("size", "Size (GB)", 80, "e", False),
            ("speed", "Expected speed", 190, "w", True), ("status", "Status", 200, "w", True)],
            px, height=6, on_select=self._picked)
        self.models.pack(fill="both", expand=True)
        self.choose_use(self.use)
        if app.pi_page.version:
            app.pi_page.measure(self._measured)

    # ---- choosing ----

    def _picked(self):
        if self.todo and not self.busy and self.models.selected() != self.doing:
            self._forget_run()  # show what this model needs
        self.draw()

    def _forget_run(self):
        self.todo, self.progress = None, {}
        self.start_btn.configure(text="Set up")

    def _measured(self):
        if self.winfo_exists() and not self.busy:
            self.choose_use(self.use)

    def choose_use(self, use):
        if self.busy:
            return
        self._forget_run()
        changed, self.use = use != self.use, use
        for key, button in self.use_buttons.items():
            button.configure(style="NavOn.TButton" if key == use else "Nav.TButton")
        page = self.app.pi_page
        size = pi_context.needed(use, page.usage)
        self.use_about.configure(text=f"{guided.use_text(use)} {pi_context.explain(use, page.usage, size)[0]}")
        self.found = {c.name: c for c in guided.choices(
            use, self.app.hardware, self.app.models, size, self.app.models_page.hide_chinese)}
        best = next((c.name for c in self.found.values()), "")
        self.models.set_rows([{
            "id": c.name, "sort": {"size": c.gb}, "tags": () if c.suits else ("muted",),
            "cells": {"name": c.name, "good": c.good_for, "size": f"{c.gb:.1f}", "speed": c.speed,
                      "status": ", ".join(t for t in ("Suggested" if c.name == best else "", "Installed" if c.installed else "") if t)}}
            for c in self.found.values()])
        if changed or not self.models.selected():
            self.models.select(best)
        self.draw()

    def _model(self, name):
        return next((m for m in self.app.models if m.name.lower() == full_name(name).lower()), None)

    def _best(self, name) -> dict | None:
        """The measured settings for this model and use, if there are any."""
        model = self._model(name)
        if not model:
            return None
        usage = self.app.pi_page.usage
        need = pi_context.needed(self.use, usage, None if usage or self.use != "pi" else
                                 (self.app.tuning.get(model.name) or {}).get("num_ctx"), model.context_length)
        rec = self._recommend(model, need)
        return rec.options if rec.speed else None

    def _recommend(self, model, need):
        app = self.app
        return tuning.recommend_all([(model.name, model.size_bytes, model.context_length)], app.hardware, app.out_dir,
                                    app.measured, needs={model.name: (need, self.use)}, drafts={
                                        k: v[tuning.DRAFT] for k, v in app.tuning.items() if tuning.DRAFT in v})[model.name]

    def _plan(self, choice) -> list:
        app, page = self.app, self.app.models_page
        versions = {name: (page.installed.get(name) and page.installed[name].version) or "" for name in ("ollama", "pi")}
        if app.connected:
            versions["ollama"] = versions["ollama"] or page.version or "?"
        best, model = self._best(choice.name), self._model(choice.name)
        return guided.steps(choice, self.use, versions, page.version, self.tune.get(),
                            tuning.describe(best) if best else "", bool(model and model.name in app.pi_page.in_pi))

    def _problem(self, choice, plan) -> str:
        """Why it can't be done, or ""."""
        app = self.app
        if not tuning.is_local(self.host):
            return "This needs Ollama on this computer. Change the address at the top of the main window."
        if not all(app.models_page.installed.get(name) for name in ("ollama", "pi")):
            return "Looking at what is installed…"
        for step in plan:
            if step.key in programs.PROGRAMS and not step.done and programs.cannot_install(step.key):
                return programs.cannot_install(step.key)
        if plan[0].done and not app.connected:
            return "Ollama is installed but does not answer. Start it, press Refresh in the main window, then come back."
        return "" if choice.installed else guided.no_room(choice.gb, guided.disk_free())

    def draw(self):
        if not hasattr(self, "found") or not self.winfo_exists():
            return
        choice = self.found.get(self.models.selected())
        if self.busy or self.todo:  # the steps being done, or just done
            plan = self.todo
        else:
            plan = self._plan(choice) if choice else []
        self.steps.set_rows([self._row(step) for step in plan])
        problem = "" if self.busy or self.todo else self._problem(choice, plan) if choice else "No model suits this."
        if not self.busy and not self.todo:
            notes = []
            if choice and any(s.key == "ollama" and not s.done for s in plan) and programs.needs_admin("ollama"):
                notes.append("You will be asked for an admin password to update Ollama.")
            if choice and any(s.key == "pi" and not s.done for s in plan) and pi_places.installing_skips_certificates():
                notes.append("Installing Pi also sets NODE_TLS_REJECT_UNAUTHORIZED to 0, so Node.js programs stop checking "
                             "certificates. You can change that under Models > Programs.")
            self.say(problem or " ".join(notes), ui.WARN)
        self.start_btn.configure(state="disabled" if problem or not choice else "normal")
        ui.show_buttons([self.start_btn, self.stop_btn], {self.stop_btn if self.busy else self.start_btn}, side="left")
        for widget in (*self.use_buttons.values(), self.tune_box):
            widget.configure(state="disabled" if self.busy else "normal")

    def _row(self, step) -> dict:
        state, text = self.progress.get(step.key, ("", ""))
        mark, tag = STATES.get(state, ("✓ Already done", "muted") if step.done else ("", ""))
        return {"id": step.key, "sort": {}, "tags": (tag,) if tag else (), "cells": {
            "text": step.text, "detail": step.detail, "state": f"{mark} {text}".strip() if state != "running" or not text else text}}

    def say(self, text, color=ui.MUTED):
        if self.winfo_exists():
            self.message.configure(text=text, foreground=color)

    # ---- doing ----

    def start(self):
        app, choice = self.app, self.found.get(self.models.selected())
        problem = app.busy_reason()
        if problem or not choice:
            self.say(problem or "Choose a model first.", ui.WARN)
            return
        self.todo, self.progress = None, {}
        plan = self._plan(choice)
        problem = self._problem(choice, plan)
        if problem:
            self.draw()
            return
        self.todo, self.doing, self.busy = plan, choice.name, True
        self.stop_event.clear()
        app.set_running(True)
        self.draw()
        self.say("You can keep using the computer, but heavy work makes the tests less exact.")
        job = _Job(self, choice, self._best(choice.name))
        threading.Thread(target=self._work, args=(job, plan), daemon=True).start()

    def _work(self, job, plan):
        call = self.app.call
        try:
            ok = guided.run(plan, {"ollama": lambda: job.program("ollama"), "pi": lambda: job.program("pi"),
                                   "model": job.download, "tune": job.tune, "apply": job.apply},
                            lambda *step: call(lambda: self._step(*step)), self.stop_event.is_set)
        except Exception as e:
            ok, error = False, str(e)
            call(lambda: self.say(error, ui.ERR))
        call(lambda: self._finished(ok, job))

    def _step(self, key, state, text):
        if not self.winfo_exists():
            return
        self.progress[key] = (state, text)
        self.bar.pack_forget()
        self.draw()
        if state == "failed":  # the table has room for a few words only
            self.say(text, ui.ERR)

    def show_progress(self, key, text, part=None):
        """Called from the worker."""
        def show():
            if not self.winfo_exists() or not self.busy:
                return
            self.progress[key] = ("running", text)
            self.steps.update_cells(key, state=text)
            if part is None:
                self.bar.pack_forget()
            else:
                self.bar.configure(value=part)
                self.bar.pack(side="bottom", fill="x", pady=(self.app.px(6), 0), before=self.steps)
        self.app.call(show)

    def _finished(self, ok, job):
        app = self.app
        self.busy = False
        app.set_running(False)
        if job.changes:
            app.settings_changed({c["model"]: c["after"] for c in job.changes})
        text = f"{job.name} is ready. {guided.next_step(job.name, self.use)}" if ok else ""
        app.refresh_models(text or None)
        app.models_page.look_for_programs(online=False)
        if not self.winfo_exists():
            return
        self.bar.pack_forget()
        self.start_btn.configure(text="Set up again" if ok else "Try again")
        self.stop_btn.configure(state="normal")
        self.draw()
        if ok:
            self.say(text + ("\nUndo on the Home page puts the old settings back." if job.changes else ""), ui.OK)
        elif not any(state == "failed" for state, _ in self.progress.values()):
            self.say("Stopped. What was done is kept, and Try again goes on from there.", ui.WARN)
        self.after(1500, self._refreshed)

    def _refreshed(self):
        """The main window has read again what is installed."""
        if self.winfo_exists() and not self.busy:
            message, color, todo, progress = self.message.cget("text"), str(self.message.cget("foreground")), self.todo, self.progress
            chosen, label = self.models.selected(), self.start_btn.cget("text")
            if chosen != self.doing or not todo:
                return  # looking at another model already
            self.choose_use(self.use)
            self.start_btn.configure(text=label)
            self.models.select(chosen)
            self.todo, self.progress = todo, progress  # still show what was done
            self.draw()
            self.say(message, color)

    def stop(self):
        self.stop_event.set()
        self.stop_btn.configure(state="disabled")
        self.say("Stopping. If a model is still loading, this waits for it.", ui.WARN)

    def close(self):
        if self.busy and not self.stop_event.is_set() and not messagebox.askyesno(
                "Setup running", "Stop and close? What is done already is kept.", parent=self):
            return
        self.stop_event.set()
        self.destroy()


class _Job:
    """The work of one setup. Runs in a worker thread, so it touches the app only through app.call."""

    def __init__(self, window, choice, best):
        app = window.app
        self.window, self.app, self.host, self.use = window, app, window.host, window.use
        self.name, self.options = choice.name, best
        self.hw, self.folder = app.hardware, app.models_page.folder
        self.current, self.usage = dict(app.tuning), app.pi_page.usage
        self.in_pi, self.changes = set(app.pi_page.in_pi), []
        self.stopped = window.stop_event.is_set
        self.model = None

    def _show(self, key, text, part=None):
        self.window.show_progress(key, text, part)

    def _transfer(self, key):
        def progress(status, done, total):
            if total:
                self._show(key, f"{'Checking' if status == 'checking' else 'Downloading'}: {done / 1e9:.2f} of {total / 1e9:.2f} GB",
                           done / total)
            else:
                self._show(key, status[:1].upper() + status[1:])
        return progress

    def program(self, program):
        """Install the newest version, through the offline folder like the Models page does."""
        progress, computer = self._transfer(program), programs.this_computer()
        self._show(program, "Looking for the newest version")
        release = programs.latest(program)
        copy = programs.saved(self.folder).get((program, computer))
        if not (copy and copy.complete and copy.version == release.version):
            programs.download(program, computer, self.folder, release, progress, self.stopped)
            copy = programs.saved(self.folder)[program, computer]
        remark = programs.install(program, copy, progress, self.stopped)
        if program == "ollama" and not programs.wait_until_ready(self.host):
            raise OllamaError("Ollama was installed but does not answer yet. Start it, then try again.")
        return f"{release.version}. {remark}".strip()

    def download(self):
        pull_model(self.host, self.name, self._transfer("model"), self.stopped)
        return "Installed"

    def _find(self):
        if not self.model:
            self.model = next((m for m in list_models(self.host) if m.name.lower() == full_name(self.name).lower()), None)
            if not self.model:
                raise OllamaError(f"{self.name} is not installed.")
        return self.model

    def _need(self) -> int:
        """The context for this use. Pi may have been installed just now, so what it needs is measured here."""
        model = self._find()
        if self.use == "pi" and not self.usage:
            try:
                self.usage = pi_context.measure(self.stopped)
            except pi.PiStopped:
                raise
            except pi.PiError:
                pass  # a common size is used then
        return pi_context.needed(self.use, self.usage, None if self.usage or self.use != "pi" else
                                 (self.current.get(model.name) or {}).get("num_ctx"), model.context_length)

    def tune(self):
        model, seen = self._find(), []
        self._show("tune", "Checking how much context is needed")
        need = self._need()

        def on_step(step_id, state, detail):
            if state == "running":
                seen.append(step_id)
                self._show("tune", f"Test {len(seen)}: {tuning.describe(detail)}")
        result = tuning.autotune(self.host, model, self.hw, need, self.current.get(model.name), on_step=on_step,
                                 should_stop=self.stopped, use=self.use)
        best = result["best"]
        if not best:
            raise OllamaError("None of the settings worked. Choose a smaller model.")
        self.options = best["options"]
        self.app.call(lambda: self.app.store_measurement(model, result))
        return f"{best['speed']:.1f} tok/s with {tuning.describe(best['options'])}"

    def apply(self):
        model = self._find()
        options = self.options
        if not options:
            need = self._need()
            options = tuning.recommend_all([(model.name, model.size_bytes, model.context_length)], self.hw, self.app.out_dir,
                                           {}, needs={model.name: (need, self.use)})[model.name].options
            if not options:
                raise OllamaError("This model is too big for this computer.")
        in_pi = self.in_pi | ({model.name} if self.use == "pi" else set())

        def keep(change):
            if all(c is not change for c in self.changes):
                self.changes.append(change)
            self.app.keep_change(change)
        applied.apply(self.host, [(model, options)], self.usage, in_pi, keep,
                      lambda text: self._show("apply", text), self.stopped)
        self.app.call(lambda: self.app.set_need(model.name, self.use, options["num_ctx"]))
        return tuning.describe(options)
