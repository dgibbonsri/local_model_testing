"""Server settings page of the desktop app: Ollama's own settings, where Pi keeps its files, and Node.js' certificates."""
from __future__ import annotations

import os
import tkinter as tk
from tkinter import ttk

from . import pi_places, programs, server_settings, tuning, ui
from .ollama_client import loaded_models, OllamaError
from .server_settings import collect_ollama_settings, command_note, setting_commands

NOTHING = object()  # no earlier value, as None is one
CERTIFICATES = "Let Node.js, Pi and npm accept any certificate (NODE_TLS_REJECT_UNAUTHORIZED=0). Less safe."


class ServerPage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.items = {}  # setting name -> details
        self._build_places()
        px = app.px
        detail = ui.card(self, px=px)
        detail.outer.pack(side="bottom", fill="x", pady=(px(10), 0))
        self.title = ttk.Label(detail, text="", style="Head.TLabel")
        self.title.pack(anchor="w")
        self.effect = ttk.Label(detail, style="Muted.TLabel", justify="left")
        ui.wrap(self.effect, detail)
        self.effect.pack(anchor="w", pady=(px(2), px(8)))
        row = ttk.Frame(detail, style="Plain.TFrame")
        row.pack(fill="x", pady=(0, px(8)))
        ttk.Label(row, text="New value", style="Card.TLabel").pack(side="left", padx=(0, px(8)))
        self.value = tk.StringVar()
        self.value.trace_add("write", lambda *_: self._draw_commands())
        self.entry = ttk.Entry(row, textvariable=self.value, width=12)
        ui.tip(self.entry, "The new value for the selected setting. What to choose is explained above.")
        self.entry.pack(side="left")
        self.commands = ()
        self.problem = ttk.Label(row, style="Card.TLabel", foreground=ui.ERR)
        self.problem.pack(side="left", padx=px(12))
        self.cmd = ui.text_box(detail, app, height=3, mono=True)
        row = self.row = ttk.Frame(detail, style="Plain.TFrame")
        row.pack(anchor="w", pady=(px(8), 0))
        self.buttons = [
            ttk.Button(row, text="Apply", style="Accent.TButton", command=self.apply),
            ttk.Button(row, text="Undo", command=self.undo),
            ttk.Button(row, text="Use Ollama's default", command=lambda: self.change({self.table.selected(): None})),
            ttk.Button(row, text="Copy command", style="Accent.TButton", command=lambda: self._copy_setting(0)),
            ttk.Button(row, text="Copy undo command", command=lambda: self._copy_setting(1))]
        for button, about in zip(self.buttons, (
                "Changes the selected setting and restarts Ollama where possible.",
                "Puts back the value from before the last change and restarts Ollama where possible.",
                "Removes the value stored by this app, so Ollama decides itself.",
                "Copies a command that changes the setting. Run it in a terminal on the computer with Ollama.",
                "Copies a command that puts the old value back.")):
            ui.tip(button, about)
        self.note = ttk.Label(detail, style="Muted.TLabel", font=app.fonts["small"], justify="left")
        ui.wrap(self.note, detail)
        self.note.pack(anchor="w", pady=(px(8), 0))
        table = ui.card(self, px=px)
        table.outer.pack(fill="both", expand=True)
        top = ttk.Frame(table, style="Plain.TFrame")
        top.pack(fill="x", pady=(0, px(6)))
        ttk.Label(top, text="Ollama (these apply to every model)", style="Head.TLabel").pack(side="left", padx=(0, px(12)))
        self.all_btn = ttk.Button(top, text="Apply suggested", command=lambda: self.change(
            server_settings.suggested(list(self.items.values()))))
        self.table = ui.Table(table, [
            ("name", "Setting", 235, "w", False), ("value", "Current value", 110, "w", False),
            ("advised", "Suggested", 110, "w", False), ("effect", "What it does", 400, "w", True)], px, height=5,
            on_select=self._show_setting)
        self.table.pack(fill="both", expand=True)

    def load(self):
        """Read Ollama's settings again and show them."""
        self.items = {i["name"]: i for i in collect_ollama_settings()}
        self.system = next(iter(self.items.values()))["system"]
        self.manual = ("Ollama runs on another computer, so change its settings there."
                       if not tuning.is_local(self.app.host) else server_settings.cannot_apply(self.system))
        by_service = server_settings.restarts(self.system)
        self.note.configure(text=(
            f"{self.manual} Paste the command into a terminal there. {command_note()}" if self.manual else
            "Apply restarts Ollama, which stops any model that is running."
            + (" It asks for your password." if self.system == "systemd" else "") if by_service else
            "After Apply, quit Ollama and open it again." + (
                " macOS forgets these settings when the computer restarts." if self.system == "macos" else "")))
        wanted = len(server_settings.suggested(list(self.items.values())))
        self.all_btn.configure(text=f"Apply {wanted} suggested value{'' if wanted == 1 else 's'}")
        ui.show_buttons([self.all_btn], {self.all_btn} if wanted and not self.manual else set(), side="left")
        self.table.set_rows(
            {"id": name, "sort": {}, "tags": () if i["value"] else ("muted",),
             "cells": {"name": name, "value": i["value"] or "default", "effect": i["effect"], "advised": i["advised"]}}
            for name, i in self.items.items())

    def _show_setting(self):
        item = self.items.get(self.table.selected())
        if not item:
            return
        self.title.configure(text=item["name"])
        self.effect.configure(text=f"{item['effect']} {item['advice']} (Advice from Ollama's documentation, "
                                   "not measured here.)" + (
            " It changes how much memory models take, so auto-tune them again afterwards."
            if item["name"] in server_settings.MEMORY else ""))
        self.entry.configure(state="normal" if item["example"] else "disabled")
        self.value.set(item["value"] or item["example"] or "")
        self._draw_commands()

    def _draw_commands(self):
        """The commands that set the typed value, and undo it."""
        item, self.commands = self.items.get(self.table.selected()), ()
        if not item:
            return
        text, tag, value = "Set this in Ollama's own configuration.", "muted", self.value.get().strip()
        if item["example"]:
            try:
                self.commands = setting_commands(item["name"], value, item["system"])
                text, tag = self.commands[0], None
            except ValueError as e:
                text = str(e)
        ui.set_text(self.cmd, [(text, tag)])
        by_hand = bool(self.manual or not item["example"])
        self.problem.configure(text="" if by_hand or self.commands else text)
        if not by_hand:
            self.cmd.outer.pack_forget()
        elif not self.cmd.outer.winfo_manager():
            self.cmd.outer.pack(fill="x", before=self.row)
        direct = not by_hand and bool(self.commands)
        useful = (direct and value != item["value"], not by_hand and self._before(item["name"]) is not NOTHING,
                  not by_hand and server_settings.own_value(item["name"], self.system),
                  by_hand and self.commands, by_hand and self.commands and item["value"])
        ui.show_buttons(self.buttons, {button for button, on in zip(self.buttons, useful) if on},
                        side="left", padx=(0, self.app.px(6)))

    def _before(self, name):
        """What this app's value for a server setting was before the last change, or NOTHING if that can't be undone."""
        saved = self.app.models_page.settings.get("server_undo")
        change = saved.get(name) if isinstance(saved, dict) else None
        if not isinstance(change, dict) or change.get("after") != server_settings.own_value(name, self.system):
            return NOTHING  # changed by something else since
        return change.get("before")

    def apply(self):
        if self.commands:
            self.change({self.table.selected(): self.value.get().strip()})

    def undo(self):
        name = self.table.selected()
        before = self._before(name)
        if before is not NOTHING:
            self.change({name: before}, undo=True)

    def change(self, changes: dict, undo=False):
        """Change Ollama's own settings (None: this app's value goes away) and restart it where possible."""
        app, system, host = self.app, self.system, self.app.host
        problem = app.busy_reason()
        if problem or not changes:
            app.notify(problem or "Nothing to change.", "warn")
            return

        def job(progress):
            try:
                loaded = list(loaded_models(host, {}))
            except (OllamaError, ValueError, TypeError, AttributeError):
                loaded = []
            progress("Changing Ollama's settings." + (" Enter your password when asked." if system == "systemd" else "") + (
                f" This stops {', '.join(loaded)}." if loaded and server_settings.restarts(system) else ""))
            server_settings.apply_settings(changes, system, lambda before: app.call(lambda: remember(before)))
            if server_settings.restarts(system) and not programs.wait_until_ready(host):
                raise OllamaError("The settings are stored, but Ollama does not answer after the restart. Undo may help.")

        def remember(before):
            """Keep what was stored before as soon as it is replaced: Ollama may not start with the new value."""
            saved = app.models_page.settings.get("server_undo")
            saved = dict(saved) if isinstance(saved, dict) else {}
            for name, value in before.items():
                saved.pop(name, None)
                if not undo and value != changes[name]:
                    saved[name] = {"before": value, "after": changes[name]}
            app.models_page._save_setting("server_undo", saved)
            show()

        def show():
            chosen = self.table.selected()
            self.load()
            self.table.select(chosen)
            self._show_setting()

        def done(_result):
            show()
            again = server_settings.MEMORY & set(changes)
            text = ("Undone." if undo else "Applied.") + (
                "" if server_settings.restarts(system) else " Quit Ollama and open it again to use it.") + (
                " Models take another amount of memory now, so auto-tune them again." if again else "")
            app.after(100, lambda: app.refresh_models(text))
            return text
        app.pi_page._work("Changing Ollama's settings…", job, done, "Server settings")

    def _copy_setting(self, which: int):
        if self.commands:
            self.clipboard_clear()
            self.clipboard_append(self.commands[which])
            self.app.notify("Copied. Paste it into a terminal while this app is open.", "ok")

    # ---- Pi and Node.js ----

    def _build_places(self):
        px = self.app.px
        box = ui.card(self, "Pi and Node.js", px)
        box.outer.pack(side="bottom", fill="x", pady=(px(10), 0))
        box.columnconfigure(2, weight=1)
        self.places = {}
        for row, (name, title) in enumerate(((pi_places.AGENT, "Pi's settings folder"), (pi_places.SESSIONS, "Pi's chats"))):
            ttk.Label(box, text=title, style="Card.TLabel").grid(row=row, column=0, sticky="w", padx=(0, px(14)), pady=px(2))
            self.places[name] = ttk.Label(box, style="Muted.TLabel")
            self.places[name].grid(row=row, column=1, sticky="w", pady=px(2))
        ttk.Button(box, text="Change Pi's folders…", command=self.change_folders).grid(
            row=0, column=2, rowspan=2, sticky="w", padx=px(14))
        self.certificates_var = tk.BooleanVar()
        if pi_places.WINDOWS:
            ttk.Checkbutton(box, variable=self.certificates_var, command=self.set_certificates, text=CERTIFICATES).grid(
                row=2, column=0, columnspan=3, sticky="w", pady=(px(8), 0))
        self.draw_places()

    def change_folders(self):
        self.app.pi_page.change_folders()

    def draw_places(self):
        folder = pi_places.current(pi_places.AGENT)[0] or pi_places.default(pi_places.AGENT)
        self.places[pi_places.AGENT].configure(text=os.path.normpath(os.path.expanduser(folder)))
        self.places[pi_places.SESSIONS].configure(
            text=pi_places.current(pi_places.SESSIONS)[0] or "sessions, inside the settings folder")
        if pi_places.WINDOWS:
            self.certificates_var.set(pi_places.accepts_any_certificate())

    def opened(self):
        """The page came to the front. Settings may have been changed elsewhere."""
        self.load()
        self.draw_places()

    def set_certificates(self):
        on = self.certificates_var.get()
        try:
            pi_places.accept_any_certificate(on)
        except pi_places.PiError as e:
            self.certificates_var.set(not on)
            self.app.notify(str(e), "error")
            return
        self.app.notify(("Node.js programs now accept any certificate." if on else
                         "Node.js programs check certificates again.") + " Reopen terminals and Pi to use this.",
                        "warn" if on else "ok")
