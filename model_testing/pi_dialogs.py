"""Windows of the Pi page: edit a server, set a context size, and choose Pi's folders."""
from __future__ import annotations

import os
import re
import threading
import tkinter as tk
from tkinter import filedialog, ttk
from urllib.parse import urlsplit

from . import pi, pi_places, ui

CONTEXTS = (8192, 16384, 32768, 65536, 131072)
KEYS = {pi.NO_TOKEN: "No token", pi.TOKEN: "Token", pi.VARIABLE: "Environment variable",
        pi.WRITTEN: "Exact text in models.json"}
HINTS = {pi.NO_TOKEN: "For servers that don't ask for one.",
         pi.TOKEN: "Saved as plain text in models.json, which only you can then read.",
         pi.VARIABLE: "Only the variable's name is saved. Pi reads the token from it.",
         pi.WRITTEN: "For example !command, which Pi runs to get the token."}


class Dialog(tk.Toplevel):
    def __init__(self, app, title, size):
        super().__init__(app)
        self.app = app
        px = self.px = app.px
        self.title(title)
        self.configure(background=ui.BG)
        self.geometry(f"{px(size[0])}x{px(size[1])}")
        self.transient(app)
        self.box = ui.card(self, title, px)
        self.box.outer.pack(fill="both", expand=True, padx=px(12), pady=px(12))
        bottom = ttk.Frame(self.box, style="Plain.TFrame")
        bottom.pack(side="bottom", fill="x", pady=(px(8), 0))
        self.save_btn = ttk.Button(bottom, text="Save", style="Accent.TButton", command=self.save)
        self.save_btn.pack(side="left")
        ttk.Button(bottom, text="Cancel", command=self.destroy).pack(side="left", padx=px(8))
        self.message = ttk.Label(self.box, style="Muted.TLabel", wraplength=px(size[0] - 60), justify="left")
        self.message.pack(side="bottom", anchor="w", pady=(px(8), 0))
        self.bind("<Escape>", lambda _e: self.destroy())
        self.wait_visibility()
        self.grab_set()

    def say(self, text, kind="error"):
        self.message.configure(text=text, foreground={"error": ui.ERR, "ok": ui.OK, "info": ui.MUTED}[kind])


class ServerDialog(Dialog):
    """Add a server, or change one: `name` and `server` are empty for a new one."""

    def __init__(self, app, name, server, save):
        super().__init__(app, f"Change {name}" if name else "Add a server to Pi", (820, 620))
        self.name, self.server, self.on_save = name, server, save
        self.offered = {}  # model id -> entry, from the server
        self.models = {str(m.get("id")): m for m in pi.chat_models(server)}
        px = self.px
        form = ttk.Frame(self.box, style="Plain.TFrame")
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)

        def row(number, label, widget, **place):
            ttk.Label(form, text=label, style="Card.TLabel").grid(row=number, column=0, sticky="w", padx=(0, px(12)))
            widget.grid(row=number, column=1, sticky="w", pady=px(3), **place)
        kind, text = pi.read_key(server.get("apiKey"))
        self.name_var = tk.StringVar(value=name)
        self.url_var = tk.StringVar(value=server.get("baseUrl") or "")
        self.api_var = tk.StringVar(value=server.get("api") or ("" if name else pi.APIS[0]))
        self.kind_var, self.key_var = tk.StringVar(value=KEYS[kind]), tk.StringVar(value=text)
        entry = ttk.Entry(form, textvariable=self.name_var, width=28, state="disabled" if name else "normal")
        row(0, "Name in Pi", entry)
        address = ttk.Entry(form, textvariable=self.url_var, width=56)
        row(1, "Address", address)
        (address if name else entry).focus_set()
        row(2, "API", ttk.Combobox(form, textvariable=self.api_var, values=pi.APIS, width=26))
        keys = ttk.Frame(form, style="Plain.TFrame")
        choice = ttk.Combobox(keys, textvariable=self.kind_var, values=list(KEYS.values()), width=24, state="readonly")
        choice.pack(side="left")
        choice.bind("<<ComboboxSelected>>", lambda _e: (choice.selection_clear(), self._draw_key()))
        self.key_entry = ttk.Entry(keys, textvariable=self.key_var, width=34)
        self.key_entry.pack(side="left", padx=px(8))
        self.show_var = tk.BooleanVar()
        self.show_box = ttk.Checkbutton(keys, text="Show", variable=self.show_var, command=self._draw_key)
        self.show_box.pack(side="left")
        row(3, "Token", keys)
        self.hint = ttk.Label(form, style="Muted.TLabel")
        self.hint.grid(row=4, column=1, sticky="w")

        top = ttk.Frame(self.box, style="Plain.TFrame")
        top.pack(fill="x", pady=(px(12), px(4)))
        ttk.Label(top, text="Models", style="Head.TLabel").pack(side="left")
        self.ask_btn = ttk.Button(top, text="Get list from server", command=self.ask)
        self.ask_btn.pack(side="right")
        edit = ttk.Frame(self.box, style="Plain.TFrame")
        edit.pack(side="bottom", fill="x", pady=(px(8), 0))
        self.id_var, self.context_var = tk.StringVar(), tk.StringVar()
        self.images_var, self.thinking_var = tk.BooleanVar(), tk.BooleanVar()
        self.id_box = ttk.Combobox(edit, textvariable=self.id_var, width=23)
        self.id_box.pack(side="left")
        self.id_box.bind("<<ComboboxSelected>>", lambda _e: self._fill(self.offered.get(self.id_var.get())))
        ttk.Label(edit, text="Context", style="Muted.TLabel").pack(side="left", padx=px(6))
        ttk.Entry(edit, textvariable=self.context_var, width=9).pack(side="left")
        ttk.Checkbutton(edit, text="Images", variable=self.images_var).pack(side="left", padx=px(8))
        ttk.Checkbutton(edit, text="Thinking", variable=self.thinking_var).pack(side="left")
        ttk.Button(edit, text="Remove", style="Danger.TButton", command=self.remove).pack(side="right")
        ttk.Button(edit, text="Add / change", command=self.add).pack(side="right", padx=px(6))
        self.table = ui.Table(self.box, [
            ("id", "Model", 330, "w", True), ("context", "Context", 100, "e", False),
            ("images", "Images", 90, "w", False), ("thinking", "Thinking", 90, "w", False)], px, height=5,
            on_select=lambda: self._fill(self.models.get(self.table.selected())))
        self.table.pack(fill="both", expand=True)
        self._draw_key()
        self._draw_models()

    def _kind(self):
        return next(k for k, label in KEYS.items() if label == self.kind_var.get())

    def _draw_key(self):
        kind = self._kind()
        self.key_entry.configure(state="disabled" if kind == pi.NO_TOKEN else "normal",
                                 show="•" if kind == pi.TOKEN and not self.show_var.get() else "")
        self.show_box.configure(state="normal" if kind == pi.TOKEN else "disabled")
        self.hint.configure(text=HINTS[kind])

    def _draw_models(self):
        self.table.set_rows({"id": name, "sort": {"context": m.get("contextWindow")}, "cells": {
            "id": name, "context": f"{m['contextWindow']:,}" if isinstance(m.get("contextWindow"), int) else "—",
            "images": "yes" if "image" in (m.get("input") or []) else "—",
            "thinking": "yes" if m.get("reasoning") else "—"}} for name, m in self.models.items())

    def _fill(self, model):
        if model:
            self.id_var.set(model["id"])
            self.context_var.set(model.get("contextWindow") or "")
            self.images_var.set("image" in (model.get("input") or []))
            self.thinking_var.set(bool(model.get("reasoning")))

    def add(self) -> bool:
        name, size = self.id_var.get().strip(), re.sub(r"[\s,._]", "", self.context_var.get())
        if not name:
            self.say("Type or pick the model's name first.")
            return False
        if size and not (size.isdecimal() and int(size) > 0):
            self.say("Context must be a whole number of tokens, or empty if you don't know it.")
            return False
        old = self.models.get(name, {})
        inputs = ["text", "image"] if self.images_var.get() else ["text"]
        entry = {**old, "id": name, "contextWindow": int(size) if size else None}  # None removes it
        if inputs != (old.get("input") or ["text"]) or not old:
            entry["input"] = inputs
        if self.thinking_var.get() != bool(old.get("reasoning")):
            entry["reasoning"] = self.thinking_var.get()
        self.models[name] = entry
        self._draw_models()
        self.say("" if size else "Without a context size, Pi assumes 128,000 tokens.", "info")
        return True

    def remove(self):
        if self.models.pop(self.table.selected(), None):
            self.id_var.set("")
            self._draw_models()

    def _address(self):
        """The address, or None after saying what is wrong with it."""
        url = self.url_var.get().strip().rstrip("/")
        try:
            parts = urlsplit(url)
            good = parts.scheme in ("http", "https") and parts.hostname and (parts.port or True)
        except ValueError:
            good = False
        if not good or re.search(r"\s", url):
            self.say("Type the address in full, such as http://localhost:8080/v1.")
        elif parts.username or parts.password:
            self.say("Leave the password out of the address. Put it under Token.")
        else:
            return url
        return None

    def ask(self):
        """Fill the list of names with what the server has."""
        url, kind, text = self._address(), self._kind(), self.key_var.get().strip()
        if not url:
            return
        if not self.api_var.get().startswith("openai"):
            self.say("Only servers with an OpenAI-style API can be asked. Type the names instead.")
            return
        token = pi.key_value(kind, text)
        if kind in (pi.VARIABLE, pi.WRITTEN) and not token:
            self.say("This app doesn't know the token, so it can't ask. Type the names instead.")
            return
        self.ask_btn.configure(state="disabled")
        self.say("Asking the server…", "info")

        def work():
            try:
                found, error = pi.server_models(url, token), ""
            except Exception as e:
                found, error = [], str(e)
            self.app.call(lambda: self._asked(found, error))
        threading.Thread(target=work, daemon=True).start()

    def _asked(self, found, error):
        if not self.winfo_exists():
            return
        self.ask_btn.configure(state="normal")
        if error or not found:
            self.say(error or "The server has no models.")
            return
        self.offered = {m["id"]: m for m in found}
        self.id_box.configure(values=list(self.offered))
        self._fill(next((m for m in found if m["id"] not in self.models), found[0]))
        self.say(f"Found {len(found)} model{'' if len(found) == 1 else 's'}. Pick one in the box below the "
                 "list, then press Add / change.", "ok")

    def save(self):
        name, kind, text = self.name_var.get().strip(), self._kind(), self.key_var.get().strip()
        api, url = self.api_var.get().strip(), self.url_var.get().strip()
        # An existing entry may leave these out, for example to change one of Pi's own servers.
        if url or not self.name or self.server.get("baseUrl"):
            url = self._address()
            if not url:
                return
        if not re.fullmatch(r"\w[\w.-]*", name, re.A):
            self.say("Give it a short name without spaces, such as llama-server.")
        elif not api and (not self.name or self.server.get("api")):
            self.say("Choose the kind of API. Most servers use openai-completions.")
        elif kind != pi.NO_TOKEN and not text:
            self.say("Type the token, or choose No token.")
        elif kind == pi.VARIABLE and not re.fullmatch(pi.VARIABLE_NAME, text):
            self.say("Type only the variable's name, such as MY_SERVER_TOKEN.")
        elif re.search(r"[\x00-\x1f]", text):
            self.say("The token has a line break in it. Paste it again.")
        else:
            typed = self.id_var.get().strip()
            if typed and typed not in self.models and typed != self.table.selected() and not self.add():
                return  # typed but not added yet: the user means it to be saved
            if not self.name and not self.models:
                self.say("Add at least one model, or Pi has nothing to choose.")
                return
            same = (kind, text if kind != pi.NO_TOKEN else "") == pi.read_key(self.server.get("apiKey"))
            key = None if self.name and same else pi.write_key(kind, text)
            error = self.on_save(name, url, api, key, list(self.models.values()), not self.name)
            if error:
                self.say(error)
            else:
                self.destroy()


class ContextDialog(Dialog):
    """Ask how much a model may read at once, for Pi and Ollama together.

    now, reads: what Pi and Ollama use at the moment, limit: the most the model can. None if not known.
    """

    def __init__(self, app, title, now, reads, limit, save):
        super().__init__(app, title, (640, 360))
        self.on_save, px = save, self.px
        suggested = min(pi.CONTEXT, limit or pi.CONTEXT)
        sizes = sorted({size for size in CONTEXTS if not limit or size <= limit} | {suggested, now or suggested})
        ttk.Label(self.box, style="Muted.TLabel", wraplength=px(580), justify="left", text=(
            "How much of a conversation the model can read at once. Pi's own instructions already take a lot, "
            "so less than about 16,000 is tight. More takes more memory, so the model can get slower.")
        ).pack(anchor="w", pady=(0, px(10)))
        row = ttk.Frame(self.box, style="Plain.TFrame")
        row.pack(anchor="w")
        self.size = ttk.Combobox(row, values=[f"{size:,}" for size in sizes], width=10, state="readonly")
        self.size.set(f"{now or suggested:,}")
        self.size.bind("<<ComboboxSelected>>", lambda _e: self.size.selection_clear())
        self.size.pack(side="left")
        ttk.Label(row, text=f"tokens   ·   suggested: {suggested:,}", style="Muted.TLabel").pack(side="left", padx=px(8))
        self.both = tk.BooleanVar(value=True)
        ttk.Checkbutton(self.box, variable=self.both, text="Set it in Ollama too (recommended)").pack(
            anchor="w", pady=(px(12), px(2)))
        facts = [f"{who} {size:,}" for who, size in (("Pi sends up to", now), ("Ollama reads", reads)) if size]
        ttk.Label(self.box, style="Muted.TLabel", wraplength=px(580), justify="left", text=(
            "Otherwise Ollama may silently drop what doesn't fit. It then applies to every program that uses the "
            "model, until the model is updated or installed again.")
            + (f"\nNow: {', '.join(facts)}." if facts else "")).pack(anchor="w")

    def save(self):
        size, both = int(self.size.get().replace(",", "")), self.both.get()
        self.destroy()
        self.on_save(size, both)


class FoldersDialog(Dialog):
    def __init__(self, app, save):
        super().__init__(app, "Pi's folders", (820, 400))
        self.on_save, self.vars = save, {}
        px = self.px
        ttk.Label(self.box, style="Muted.TLabel", wraplength=px(760), justify="left", text=(
            "Pi finds these folders through environment variables. Saving changes "
            f"{pi_places.will_change()}, so it applies to every new terminal. Leave a box empty to use "
            "Pi's default.")).pack(anchor="w", pady=(0, px(10)))
        for name, title, about in (
                (pi_places.AGENT, "Settings", f"Models, packages, skills and logins. Default: {pi_places.default(pi_places.AGENT)}"),
                (pi_places.SESSIONS, "Chats", "Saved conversations. Default: sessions, inside the settings folder")):
            value, where = pi_places.current(name)
            var = self.vars[name] = tk.StringVar(value=value)
            ttk.Label(self.box, text=title, style="Head.TLabel").pack(anchor="w")
            row = ttk.Frame(self.box, style="Plain.TFrame")
            row.pack(fill="x", pady=px(4))
            ttk.Button(row, text="Use default", command=lambda v=var: v.set("")).pack(side="right")
            ttk.Button(row, text="Browse…", command=lambda v=var: self.browse(v)).pack(side="right", padx=px(6))
            ttk.Entry(row, textvariable=var).pack(side="left", fill="x", expand=True)
            ttk.Label(self.box, style="Muted.TLabel", text=f"{about}\n{name}: " + (
                f"set in {where}" if where else "not set")).pack(anchor="w", pady=(0, px(10)))

    def browse(self, var):
        start = os.path.expanduser(var.get() or "~")
        chosen = filedialog.askdirectory(parent=self, initialdir=start if os.path.isdir(start) else None)
        if chosen:
            var.set(os.path.normpath(chosen))

    def save(self):
        values = {}
        for name, var in self.vars.items():
            text = var.get().strip().strip('"')
            path = os.path.normpath(os.path.expanduser(os.path.expandvars(text))) if text else ""
            if path and not os.path.isabs(path):
                self.say(f"{text} is not a full path.")
                return
            if os.path.exists(path) and not os.path.isdir(path):
                self.say(f"{path} is a file, not a folder.")
                return
            values[name] = "" if path == pi_places.default(name) else path
        if self.on_save(values):
            self.destroy()
