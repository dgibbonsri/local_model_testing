#!/usr/bin/env python
"""Local Model Manager: desktop app to install and tune local models.

Run with:  python launcher.py   (or double-click launch.bat / run ./launch.sh)
"""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from model_testing import applied, catalog, full_context, home, pi, pi_context, programs, server_settings, thinking, tuning, ui, why
from model_testing.apply_dialog import ApplyDialog
from model_testing.autotune_dialog import AutoTuneDialog
from model_testing.autotune_many import AutoTuneManyDialog
from model_testing.delete_results_dialog import DeleteResultsDialog
from model_testing.full_context_dialog import FullContextDialog
from model_testing.guided_dialog import GuidedDialog
from model_testing.home_page import HomePage
from model_testing.max_context_dialog import MaxContextDialog
from model_testing.models_page import ModelsPage
from model_testing.pi_page import PiPage
from model_testing.ollama_client import list_models, loaded_models, OllamaError, show_model
from model_testing.server_settings import collect_ollama_settings, command_note, setting_commands
from model_testing.thinking_dialog import ThinkingDialog
from model_testing.uses import turn_text, USES
from model_testing.why_dialog import WhyDialog

DEFAULT_HOST = "http://localhost:11434"


def open_path(path: str) -> None:
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa: S606 - intentional, local file
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])


APP_NAME = "Local Model Manager"
NO_RECOMMENDATION = tuning.Recommendation({}, "")
NOTHING = object()  # no earlier value, as None is one


FIELD_TIPS = {  # for the fields on the Tuning page
    "num_ctx": "Tokens the model can read at once: your text, its replies and everything before. 1,000 tokens are about 750 words. "
               "More needs more memory and can be slower. Empty = stays as it is.",
    "num_gpu": "How many layers of the model run on the GPU. 99 = all, the fastest if they fit in its memory; 0 = none. "
               "Empty = Ollama decides.",
    "num_thread": "CPU threads for the part that is not on the GPU. The number of main cores is often best; more can be slower. "
                  "Empty = Ollama decides.",
    tuning.DRAFT: "Tokens guessed ahead by a small helper inside the model. Good guesses make it faster. Empty = Ollama decides.",
}


class LauncherApp(tk.Tk):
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
        self.host = DEFAULT_HOST   # host the model list came from
        self.shown = {}            # (host, refresh, model) -> Ollama's description of the model
        self.refresh_id = 0        # so a slow, outdated reply is ignored
        self.connected = None      # does Ollama answer? None while asking
        self.running = False
        self.hardware = tuning.detect_hardware()
        self.tuning = {}           # model name -> {option: value} stored in it, as Ollama told
        self.changes = applied.load(self.applied_path)  # settings applied earlier, for Undo
        self.measured = tuning.load_measured(self.measured_path)  # model name -> auto-tune result
        self.full_results = full_context.load(self.full_path)  # model name -> tests with a full context
        self.thinking = thinking.load(self.thinking_path)  # model name -> comparison of its thinking levels
        self.recommended = {}      # model name -> tuning.Recommendation
        self.settings_items = {}   # server setting name -> details

        self._build_ui()
        self.load_server_settings()
        self.refresh_models()
        self.models_page.look_for_programs(online=False)
        self.protocol("WM_DELETE_WINDOW", self.quit_app)
        ui.full_screen_key(self)
        self.bind("<F5>", lambda _e: self.refresh_models())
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
        for key, label in (("home", "Home"), ("models", "Models"), ("tuning", "Tuning"), ("pi", "Pi")):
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
        ui.tip(entry, "Address of the Ollama server. Change it to use one on another computer, then press Enter.")
        self.dot = ui.tip(ttk.Label(header, text="●", foreground=ui.MUTED), "Green: Ollama answers. Orange: waiting for an answer. Red: no answer.")
        self.dot.pack(side="right", padx=(0, px(6)))

        self.status = ttk.Label(self, text="", style="BgMuted.TLabel",
                                padding=(px(16), px(4), px(16), px(8)))
        self.status.pack(side="bottom", fill="x")

        body = ttk.Frame(self, padding=(px(16), px(4), px(16), 0))
        body.pack(fill="both", expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.pages = {}
        for key, build in (("tuning", self._build_tuning), ("models", self._build_models),
                           ("pi", self._build_pi), ("home", self._build_home)):  # home shows what the others know
            page = ttk.Frame(body)
            page.grid(row=0, column=0, sticky="nsew")
            build(page)
            self.pages[key] = page
        self.show_page("home")

    def show_page(self, key: str):
        self.page = key
        self.pages[key].tkraise()
        for name, btn in self.nav.items():
            btn.configure(style="NavOn.TButton" if name == key else "Nav.TButton")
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
            self._draw_statuses()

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
        self.refresh_btn.configure(state="disabled" if on else "normal")
        self.draw_home()

    def notify(self, text: str, kind: str = "info"):
        """Show a message in the status bar."""
        colors = {"info": ui.MUTED, "ok": ui.OK, "warn": ui.WARN, "error": ui.ERR}
        self.status.configure(text=" ".join(text.split())[:220], foreground=colors[kind])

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
        self.delete_btn = ttk.Button(tabs, text="Delete tuning results…", style="Danger.TButton", command=self.open_delete_results)
        self.show_tuning("models")

    def show_tuning(self, key: str):
        self.tuning_views[key].tkraise()
        for name, btn in self.tuning_nav.items():
            btn.configure(style="NavOn.TButton" if name == key else "Nav.TButton")
        self.tuning_view = key
        self._draw_delete_button()

    def _draw_delete_button(self):
        """Only where the results are shown, and if there are any."""
        useful = self.tuning_view == "models" and self.names_with_results()
        ui.show_buttons([self.delete_btn], {self.delete_btn} if useful else set(), side="right", padx=(0, self.px(12)))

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
        ui.tip(self.use_box, "What you use this model for. It decides how much context is recommended and which speed counts most.")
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
            ui.tip(name, ui.tip(field, FIELD_TIPS[key]).tip_text)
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
        ui.tip(self.think_box, "How long the model thinks before it answers in Pi. More can give better answers, but takes longer.")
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
        self.tuned_label = ui.tip(ttk.Label(top, text="Settings per model", style="Head.TLabel"),
                                  "Tuned: auto-tune timed the model on this computer, and it uses the fastest settings found for its "
                                  "context. Select a model and press Why these settings? to see more.")
        self.tuned_label.pack(side="left")
        self.recommend_all_btn = ttk.Button(top, text="Apply recommended to all…", command=self.use_recommended_all)
        self.undo_all_btn = ttk.Button(top, command=lambda: self.undo_settings(self.last_batch()))
        self.tune_many_btn = ttk.Button(top, text="Auto-tune several…", command=self.open_autotune_many)
        self.max_btn = ttk.Button(top, text="Find max context…", command=lambda: self.open_max_context(self.tuning_table.selected()))
        self.full_btn = ttk.Button(top, text="Test full context…", command=lambda: self.open_full_context(self.tuning_table.selected()))
        self.tuning_table = ui.Table(table, [
            ("name", "Model", 160, "w", True), ("status", "Status", 135, "w", False),
            ("use", "Used for", 105, "w", False), ("good", "Good for", 115, "w", False), ("can", "Can do", 190, "w", False),
            ("mine", "In use", 175, "w", True), ("rec", "Recommended", 175, "w", True),
            ("basis", "Based on", 140, "w", False)],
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
        ui.tip(self.server_entry, "The new value for the selected setting. What to choose is explained above.")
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
        for button, about in zip(self.server_buttons, (
                "Changes the selected setting and restarts Ollama where possible.",
                "Puts back the value from before the last change and restarts Ollama where possible.",
                "Removes the value stored by this app, so Ollama decides itself.",
                "Copies a command that changes the setting. Run it in a terminal on the computer with Ollama.",
                "Copies a command that puts the old value back.")):
            ui.tip(button, about)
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
            self.hardware, self.measured, self.full_results,
            needs={m.name: self.need_of(m) for m in self.models},
            drafts={name: used[tuning.DRAFT] for name, used in self.tuning.items() if tuning.DRAFT in used}) if local else {
            m.name: tuning.Recommendation(
                {}, "No recommendation: Ollama is running on another computer.")
            for m in self.models}
        rows = []
        for m in self.models:
            mine, advice = self.tuning.get(m.name) or {}, self.recommended[m.name]
            rec = advice.options
            status = self.status_of(m)
            rows.append({"id": m.name, "sort": {}, "tags": self._status_tags(status), "cells": {
                "name": m.name, "status": status.text, "mine": tuning.describe(mine),
                "rec": "✓ same" if rec and mine == rec else tuning.describe(rec) if rec else "—",
                "basis": (f"Measured, {advice.speed:.1f} tok/s" if advice.speed
                          else "Estimate" if rec else "—"),
                "use": USES[self.use_of(m.name)].name, "good": catalog.good_for(m.name, self.models),
                "can": catalog.can_do(m.name, m.capabilities)}})
        self.tuning_table.set_rows(rows)
        differs = any(rec.options and rec.options != (self.tuning.get(name) or {})
                      for name, rec in self.recommended.items())
        batch = self.last_batch()
        self._draw_delete_button()
        self.undo_all_btn.configure(text=f"Undo for {len(batch)} models")
        ui.show_buttons([self.max_btn, self.full_btn, self.tune_many_btn, self.recommend_all_btn, self.undo_all_btn], {
            button for button, useful in ((self.max_btn, local and self.models), (self.full_btn, local and self.models),
                                          (self.tune_many_btn, local and self.models),
                                          (self.recommend_all_btn, differs), (self.undo_all_btn, len(batch) > 1)) if useful},
            side="right", padx=(self.px(6), 0))
        self.models_page.refresh()
        if reread:
            self.pi_page.refresh()
        self.draw_home()

    def status_of(self, model) -> home.Status:
        """Whether a model uses the best settings, for the Home and Tuning pages."""
        page = self.pi_page
        if model.name not in page.used and not page.used_known:
            return home.Status("Looking…", "muted", "")
        if not tuning.is_local(self.host):
            return home.Status("—", "muted", "Settings can only be measured for Ollama on this computer.")
        need, use = self.need_of(model)
        return home.model_status(page.used.get(model.name), self.measured.get(model.name),
                                 self.recommended.get(model.name, NO_RECOMMENDATION).counts, use, need)

    @staticmethod
    def _status_tags(status) -> tuple:
        return (status.tag,) if status.tag in ("warn", "error") else ()

    def _draw_statuses(self):
        """Update what the Tuning page says about being tuned, without touching the selection or what is being typed."""
        found = {m.name: self.status_of(m) for m in self.models}
        for row in self.tuning_table.rows:
            status = found.get(row["id"])
            if status and status.text != row["cells"]["status"]:
                self.tuning_table.update_cells(row["id"], tags=self._status_tags(status), status=status.text)
        self.tuned_label.configure(text=home.tuned_line(list(found.values())) or "Settings per model")
        rest = any(status.tag in ("warn", "error") for status in found.values()) and any(
            found[m.name].tag != "best" and tuning.fit_label(m.size_bytes, self.hardware) != "Too big" and home.needs_tuning(
                self.recommended.get(m.name, NO_RECOMMENDATION).counts, self.measured.get(m.name), self.need_of(m)[0])
            for m in self.models)
        self.tune_many_btn.configure(text="Tune the rest…" if rest else "Auto-tune several…",
                                     style="Accent.TButton" if rest else "TButton")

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

    def speed_of(self, name) -> float | None:
        """What auto-tune measured with a model's best settings, if that still counts."""
        return self.recommended.get(name, NO_RECOMMENDATION).speed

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

    def names_with_results(self) -> list[str]:
        """Models something was measured for, also those that are no longer installed."""
        return sorted({*self.measured, *self.full_results, *self.thinking}, key=str.lower)

    def open_delete_results(self):
        if self.running:
            self.notify("A test is running. Wait for it or stop it first.", "warn")
        else:
            DeleteResultsDialog(self, self.delete_results)

    def delete_results(self, names):
        """Forget everything measured for these models. The settings stored in them stay."""
        try:
            for path, results, write in ((self.measured_path, self.measured, tuning.save_measured),
                                         (self.full_path, self.full_results, full_context.save),
                                         (self.thinking_path, self.thinking, thinking.save)):
                kept = {name: result for name, result in results.items() if name not in names}
                if len(kept) < len(results):
                    write(path, kept)
                    for name in names:
                        results.pop(name, None)
        except OSError as e:
            self.notify(f"Could not delete all results. {e}", "error")
        else:
            self.notify(f"Deleted the tuning results of {len(names)} model{'' if len(names) == 1 else 's'}.", "ok")
        self._refresh_tuning(reread=False)

    def store_thinking(self, model, result):
        self.thinking[model.name] = result
        try:
            thinking.save(self.thinking_path, self.thinking)
        except OSError as e:
            self.notify(f"Could not save the comparison. {e}", "error")
        self._show_hints()
        self._draw_delete_button()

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
            self.notify("The model list can be refreshed when the test finishes.", "warn")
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

    # ================ events from worker threads ================

    def _poll_events(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                getattr(self, f"_on_{kind}")(payload)
        except queue.Empty:
            pass
        self.after(80, self._poll_events)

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
        self.models_page.stop_event.set()
        self.pi_page.stop_event.set()
        if self.pi_page.worker:
            self.pi_page.worker.join(12)  # let it stop Pi before the app is gone
        self.destroy()


def main():
    LauncherApp().mainloop()


if __name__ == "__main__":
    main()
