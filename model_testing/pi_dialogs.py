"""Windows of the Pi page: edit a server, set a context size, and choose Pi's folders."""
from __future__ import annotations

import os
import re
import threading
import tkinter as tk
from tkinter import filedialog, ttk
from urllib.parse import urlsplit

from . import pi, pi_context, pi_places, tuning, ui

KEYS = {pi.NO_TOKEN: "No token", pi.TOKEN: "Token", pi.VARIABLE: "Environment variable",
        pi.WRITTEN: "Exact text in models.json"}
HINTS = {pi.NO_TOKEN: "For servers that don't ask for one.",
         pi.TOKEN: "Saved as plain text in models.json, which only you can then read.",
         pi.VARIABLE: "Only the variable's name is saved. Pi reads the token from it.",
         pi.WRITTEN: "For example !command, which Pi runs to get the token."}


class Dialog(tk.Toplevel):
    def __init__(self, app, title, size, large=False):
        super().__init__(app)
        self.app = app
        px = self.px = app.px
        self.title(title)
        self.configure(background=ui.BG)
        self.geometry(f"{px(size[0])}x{px(size[1])}")
        if not large:
            self.transient(app)  # which takes away the button to enlarge the window
        self.box = ui.card(self, title, px)
        self.box.outer.pack(fill="both", expand=True, padx=px(12), pady=px(12))
        bottom = ttk.Frame(self.box, style="Plain.TFrame")
        bottom.pack(side="bottom", fill="x", pady=(px(8), 0))
        self.save_btn = ttk.Button(bottom, text="Save", style="Accent.TButton", command=self.save)
        self.save_btn.pack(side="left")
        self.close_btn = ttk.Button(bottom, text="Cancel", command=self.destroy)
        self.close_btn.pack(side="left", padx=px(8))
        if large:
            ui.full_screen_key(self)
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
        ui.tip(entry, "A short name of your choice, for example llama-cpp. It can't be changed later.")
        row(0, "Name in Pi", entry)
        address = ttk.Entry(form, textvariable=self.url_var, width=56)
        ui.tip(address, "Address of the server, often ending in /v1, for example http://localhost:8080/v1.")
        row(1, "Address", address)
        (address if name else entry).focus_set()
        row(2, "API", ui.tip(ttk.Combobox(form, textvariable=self.api_var, values=pi.APIS, width=26),
                             "The language the server speaks. Most local servers use openai-completions."))
        keys = ttk.Frame(form, style="Plain.TFrame")
        choice = ttk.Combobox(keys, textvariable=self.kind_var, values=list(KEYS.values()), width=24, state="readonly")
        ui.tip(choice, "Whether the server needs a token, and where Pi finds it.").pack(side="left")
        choice.bind("<<ComboboxSelected>>", lambda _e: (choice.selection_clear(), self._draw_key()))
        self.key_entry = ttk.Entry(keys, textvariable=self.key_var, width=34)
        ui.tip(self.key_entry, "The token, or the name of the environment variable that holds it.")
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
        ui.tip(self.id_box, "Name of the model, exactly as the server calls it.").pack(side="left")
        self.id_box.bind("<<ComboboxSelected>>", lambda _e: self._fill(self.offered.get(self.id_var.get())))
        ttk.Label(edit, text="Context", style="Muted.TLabel").pack(side="left", padx=px(6))
        ui.tip(ttk.Combobox(edit, textvariable=self.context_var, width=9, values=tuning.CONTEXTS),
               "Tokens Pi may send to this model at once. No more than the server allows.").pack(side="left")
        ttk.Checkbutton(edit, text="Images", variable=self.images_var).pack(side="left", padx=px(8))
        ttk.Checkbutton(edit, text="Thinking", variable=self.thinking_var).pack(side="left")
        ttk.Button(edit, text="Remove", style="Danger.TButton", command=self.remove).pack(side="right")
        ttk.Button(edit, text="Add / change", command=self.add).pack(side="right", padx=px(6))
        self.table = ui.Table(self.box, [
            ("id", "Model", 330, "w", True), ("context", "Context", 100, "e", False),
            ("images", "Images", 90, "w", False), ("thinking", "Thinking", 90, "w", False)], px, height=5,
            on_select=lambda: self._fill(self.models.get(self.table.selected())))
        self.table.pack(fill="both", expand=True)
        self.filled = self._details()
        self._draw_key()
        self._draw_models()

    def _details(self) -> tuple:
        """What is in the boxes about a model, besides its name."""
        return self.context_var.get().strip(), self.images_var.get(), self.thinking_var.get()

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
            self.filled = self._details()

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
        self.filled = self._details()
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
            if typed and (typed not in self.models or self._details() != self.filled) and not self.add():
                return  # typed or changed but not added yet: the user means it to be saved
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


EACH = "Suggested for each"


class ContextDialog(Dialog):
    """Ask how much models may read at once, for Pi and Ollama together.

    models: ModelInfo list. facts(model) -> {"now": in Pi, "tuned": context of its settings, "suggested": size,
    "speeds": {size: tok/s}}. usage: what Pi sends by itself, None if not known.
    """

    def __init__(self, app, title, models, facts, usage, save):
        super().__init__(app, title, (760, 560))
        self.on_save, self.models, self.usage, px = save, models, usage, self.px
        self.facts = {m.name: facts(m) for m in models}
        self.one = models[0] if len(models) == 1 else None
        text = ("How much of a conversation the model can read at once. More takes more memory, so the model can get "
                "slower. ")
        text += (f"Your Pi sends about {usage.total:,} tokens before you type anything: {usage.total - usage.own - usage.pi:,} "
                 f"for packages, {usage.own:,} for your skills and files, {usage.pi:,} for Pi itself." if usage
                 else "What your Pi needs by itself could not be measured.")
        about = ttk.Label(self.box, style="Muted.TLabel", justify="left", text=text)
        ui.wrap(about, self.box)
        about.pack(anchor="w", pady=(0, px(10)))
        row = ttk.Frame(self.box, style="Plain.TFrame")
        row.pack(fill="x", pady=(0, px(8)))
        ttk.Label(row, text="Context", style="Card.TLabel").pack(side="left", padx=(0, px(8)))
        limits = [m.context_length for m in models]
        self.sizes = [size for size in tuning.CONTEXTS if not all(limits) or size <= max(limits)]
        if self.one:
            known = self.facts[self.one.name]
            self.sizes = sorted({*self.sizes, known["suggested"], *filter(None, (known["now"], known["tuned"]))})
        self.size = tk.StringVar(value=EACH if not self.one else f"{known['suggested']:,}")
        box = ttk.Combobox(row, textvariable=self.size, width=18,
                           values=[*([] if self.one else [EACH]), *(f"{size:,}" for size in self.sizes)])
        box.bind("<<ComboboxSelected>>", lambda _e: box.selection_clear())
        ui.tip(box, "Tokens the model may read at once. More room for files and long chats, but slower.").pack(side="left")
        ttk.Label(row, text="tokens. Choose one, or type a number.", style="Muted.TLabel").pack(side="left", padx=px(8))
        self.both = tk.BooleanVar(value=True)
        below = ttk.Label(self.box, style="Muted.TLabel", justify="left", text=(
            "Otherwise Ollama may silently drop what doesn't fit, and Pi runs without your tuned settings. It applies to "
            "every program that uses the model, until the model is updated or installed again."))
        ui.wrap(below, self.box)
        below.pack(side="bottom", anchor="w")
        ttk.Checkbutton(self.box, variable=self.both, text="Store it in Ollama too, with the best known threads and "
                        "GPU layers (recommended)").pack(side="bottom", anchor="w", pady=(px(10), px(2)))
        self.table = ui.Table(self.box, [
            ("name", "Context" if self.one else "Model", 110 if self.one else 180, "w", False),
            *([] if self.one else [("size", "Context", 90, "e", False)]),
            ("room", "Left for the chat", 130, "e", False), ("speed", "Tok/s", 80, "e", False),
            ("note", "", 190, "w", True)], px, height=6, on_select=self._picked)
        self.table.pack(fill="both", expand=True)
        self.size.trace_add("write", lambda *_: self._draw())
        self._draw()

    def _picked(self):
        chosen = self.table.selected()
        if self.one and chosen and int(chosen) != self._number():  # drawing the table selects a row too
            self.size.set(f"{int(self.table.selected()):,}")

    def _number(self) -> int | None:
        text = re.sub(r"[\s,._]", "", self.size.get())
        return int(text) if text.isdigit() else None

    def _size_of(self, model) -> int | None:
        size = self.facts[model.name]["suggested"] if self.size.get() == EACH else self._number()
        return min(size, model.context_length or size) if size else None

    def _row(self, row_id, name, size, model, notes):
        room = size - self.usage.total if self.usage and size else None
        if room is not None and room <= 0:
            notes = ["too small for your Pi", *notes]
        elif room is not None and room < pi_context.ROOM:
            notes = ["tight", *notes]
        speed = self.facts[model.name]["speeds"].get(size)
        return {"id": row_id, "tags": ("error",) if room is not None and room <= 0 else ("best",) if "suggested" in notes else (),
                "sort": {"room": room, "speed": speed, "size": size, "name": size if self.one else name},
                "cells": {"name": name, "size": f"{size:,}" if size else "—", "speed": f"{speed:.1f}" if speed else "not tested",
                          "room": f"{max(room, 0):,}" if room is not None else "—", "note": ", ".join(notes)}}

    def _draw(self):
        rows = []
        for model in self.models:
            known = self.facts[model.name]
            for size in self.sizes if self.one else [self._size_of(model)]:
                notes = [text for text, value in (("suggested", known["suggested"]), ("tuned size", known["tuned"]),
                                                  ("now in Pi", known["now"])) if size and value == size]
                if not self.one and known["now"] and known["now"] != size:
                    notes.append(f"now {known['now']:,}")
                rows.append(self._row(str(size) if self.one else model.name, f"{size:,}" if self.one else model.name,
                                      size, model, notes))
        self.table.set_rows(rows)
        if self.one:
            chosen = str(self._number())
            if self.table.tree.exists(chosen):
                self.table.select(chosen)
            else:
                self.table.tree.selection_set(())

    def save(self):
        sizes = {m.name: self._size_of(m) for m in self.models}
        if any(not size or not 512 <= size <= 1048576 for size in sizes.values()):
            self.say("Choose a context size, or type a whole number of at least 512.")
            return
        both = self.both.get()
        self.destroy()
        self.on_save(sizes, both)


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
            ui.tip(ttk.Entry(row, textvariable=var), "Full path of the folder. Empty = Pi's default.").pack(side="left", fill="x", expand=True)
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
