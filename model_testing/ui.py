"""Look and feel for the desktop app: dark ttk theme and reusable widgets."""
from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont, ttk

BG, CARD, CARD2, LINE = "#0f1216", "#171c23", "#222a34", "#2f3946"
TEXT, MUTED = "#e6e9ee", "#9aa5b3"
ACCENT, ACCENT_HOVER, ON_ACCENT = "#4cc2a5", "#63d6b9", "#07211b"
BLUE, WARN, ERR, OK = "#6aa9ff", "#ffb454", "#ff7b7b", "#57d98a"
SELECT = "#24443f"


def _tick_image(root, size: int, fill: str, border: str, tick: str | None, dash=False) -> tk.PhotoImage:
    """A checkbox drawn pixel by pixel (the built-in one shows an X, which reads as 'off').

    dash: a line instead of a tick, for "some are ticked".
    """
    line = max(1, size // 10)
    # The tick is two strokes, given as fractions of the box.
    strokes = [((0.27, 0.5), (0.73, 0.5))] if dash else [((0.24, 0.52), (0.43, 0.71)), ((0.43, 0.71), (0.78, 0.30))]
    thick = size * 0.075

    def on_tick(x, y):
        for (x1, y1), (x2, y2) in strokes:
            x1, y1, x2, y2 = x1 * size, y1 * size, x2 * size, y2 * size
            dx, dy = x2 - x1, y2 - y1
            t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
            if (x - x1 - t * dx) ** 2 + (y - y1 - t * dy) ** 2 <= thick * thick:
                return True
        return False

    image = tk.PhotoImage(master=root, width=size, height=size)
    rows = []
    for y in range(size):
        edge_y = y < line or y >= size - line
        rows.append("{" + " ".join(
            tick if tick and on_tick(x + 0.5, y + 0.5)
            else border if edge_y or x < line or x >= size - line else fill
            for x in range(size)) + "}")
    image.put(" ".join(rows))
    return image


def apply_theme(root: tk.Tk, scale: float) -> None:
    def px(n):
        return int(n * scale)

    base = tkfont.nametofont("TkDefaultFont")
    mono = tkfont.nametofont("TkFixedFont")
    family, size = base.actual("family"), abs(base.actual("size"))
    root.fonts = {
        "title": tkfont.Font(root, family=family, size=size + 5, weight="bold"),
        "head": tkfont.Font(root, family=family, size=size + 1, weight="bold"),
        "bold": tkfont.Font(root, family=family, size=size, weight="bold"),
        "small": tkfont.Font(root, family=family, size=max(size - 1, 7)),
        "mono": mono,
    }
    root.configure(background=BG)
    # The drop-down list of a Combobox is a classic Tk widget.
    for key, value in (("background", CARD2), ("foreground", TEXT),
                       ("selectBackground", SELECT), ("selectForeground", TEXT)):
        root.option_add(f"*TCombobox*Listbox.{key}", value)

    st = ttk.Style(root)
    st.theme_use("clam")
    st.configure(".", background=BG, foreground=TEXT, bordercolor=LINE, lightcolor=CARD,
                 darkcolor=CARD, troughcolor=BG, focuscolor=ACCENT, insertcolor=TEXT,
                 selectbackground=SELECT, selectforeground=TEXT, fieldbackground=CARD2)
    st.map(".", foreground=[("disabled", "#5d6875")])

    st.configure("Card.TFrame", background=CARD, bordercolor=LINE, borderwidth=1, relief="solid")
    st.configure("Plain.TFrame", background=CARD)
    st.configure("Card.TLabel", background=CARD)
    st.configure("Muted.TLabel", background=CARD, foreground=MUTED)
    st.configure("Head.TLabel", background=CARD, font=root.fonts["head"])
    st.configure("BgMuted.TLabel", foreground=MUTED)
    st.configure("Title.TLabel", font=root.fonts["title"])

    pad = (px(12), px(6))
    st.configure("TButton", background=CARD2, bordercolor=LINE, lightcolor=CARD2,
                 darkcolor=CARD2, padding=pad, relief="flat")
    st.map("TButton", background=[("disabled", CARD), ("active", "#2e3845")],
           bordercolor=[("focus", ACCENT)])
    st.configure("Accent.TButton", background=ACCENT, foreground=ON_ACCENT, bordercolor=ACCENT,
                 lightcolor=ACCENT, darkcolor=ACCENT, font=root.fonts["bold"])
    st.map("Accent.TButton", background=[("disabled", CARD2), ("active", ACCENT_HOVER)],
           foreground=[("disabled", "#5d6875")], bordercolor=[("disabled", LINE)],
           lightcolor=[("disabled", CARD2)], darkcolor=[("disabled", CARD2)])
    st.configure("Danger.TButton", foreground=ERR)
    st.configure("Link.TButton", background=CARD, foreground=BLUE, bordercolor=CARD, lightcolor=CARD,
                 darkcolor=CARD, padding=(px(6), px(1)), width=0)
    st.map("Link.TButton", background=[("disabled", CARD), ("active", CARD2)], bordercolor=[("focus", ACCENT)])
    for name, fg in (("Nav.TButton", MUTED), ("NavOn.TButton", TEXT)):
        on = name == "NavOn.TButton"
        color = CARD2 if on else BG
        st.configure(name, background=color, foreground=fg, bordercolor=color, lightcolor=color,
                     darkcolor=color, padding=(px(8), px(7)),
                     font=root.fonts["bold"] if on else base)
        st.map(name, background=[("active", CARD2)], bordercolor=[("focus", ACCENT)])

    box = px(20)
    root.tick_images = [_tick_image(root, box, CARD2, "#c3ccd7", None),  # kept so Tk can use them
                        _tick_image(root, box, ACCENT, ACCENT, ON_ACCENT)]
    root.some_image = _tick_image(root, box, ACCENT, ACCENT, ON_ACCENT, dash=True)
    st.element_create("Tick.indicator", "image", root.tick_images[0],
                      ("selected", root.tick_images[1]), width=box + px(6), sticky="w")
    st.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nswe", "children": [
        ("Tick.indicator", {"side": "left", "sticky": ""}),
        ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
            ("Checkbutton.label", {"sticky": "nswe"})]})]})])
    st.configure("TCheckbutton", background=CARD, padding=px(2))
    st.map("TCheckbutton", background=[("active", CARD)])
    for name in ("TEntry", "TSpinbox", "TCombobox"):
        st.configure(name, fieldbackground=CARD2, foreground=TEXT, background=CARD2,
                     arrowcolor=TEXT, bordercolor=LINE, lightcolor=CARD2, darkcolor=CARD2,
                     padding=px(4), arrowsize=px(12))
        st.map(name, bordercolor=[("focus", ACCENT)], lightcolor=[("focus", CARD2)],
               fieldbackground=[("readonly", CARD2)], background=[("active", LINE)])
    for name in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        st.configure(name, background=LINE, troughcolor=CARD, bordercolor=CARD, lightcolor=LINE,
                     darkcolor=LINE, arrowcolor=MUTED, gripsize=0, arrowsize=px(11))
        st.map(name, background=[("disabled", CARD), ("active", "#435062")],
               lightcolor=[("disabled", CARD)], darkcolor=[("disabled", CARD)],
               arrowcolor=[("disabled", CARD)])
    st.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=TEXT,
                 bordercolor=CARD, lightcolor=CARD, darkcolor=CARD, borderwidth=0,
                 rowheight=base.metrics("linespace") + px(10))
    # Rows with a checkbox: only the picture, without the arrow that opens sub-rows.
    st.layout("Ticks.Treeview.Item", [("Treeitem.padding", {"sticky": "nswe", "children": [
        ("Treeitem.image", {"side": "left", "sticky": ""})]})])
    st.configure("Ticks.Treeview", indent=0, rowheight=base.metrics("linespace") + px(14))
    st.configure("Ticks.Treeview.Item", padding=(px(8), 0, 0, 0))
    # The checkbox in the heading is on the left, right above those of the rows.
    st.layout("Ticks.Treeview.Heading", [("Treeheading.cell", {"sticky": "nswe"}), (
        "Treeheading.border", {"sticky": "nswe", "children": [("Treeheading.padding", {"sticky": "nswe", "children": [
            ("Treeheading.image", {"side": "left", "sticky": ""}), ("Treeheading.text", {"sticky": "we"})]})]})])
    st.map("Treeview", background=[("selected", SELECT)], foreground=[("selected", TEXT)])
    st.configure("Treeview.Heading", background=CARD, foreground=MUTED, relief="flat",
                 font=root.fonts["small"], padding=(px(4), px(6)), bordercolor=CARD,
                 lightcolor=CARD, darkcolor=CARD)
    st.map("Treeview.Heading", background=[("active", CARD2)], foreground=[("active", TEXT)])
    st.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=CARD2,
                 bordercolor=CARD2, lightcolor=ACCENT, darkcolor=ACCENT, thickness=px(10))
    st.configure("TPanedwindow", background=BG)
    st.configure("Sash", sashthickness=px(8), gripcount=0, background=BG)


def size_window(window, px, width: int, height: int, least: tuple[int, int]) -> None:
    """Open a window at this size, or as high as the screen allows, and no smaller than `least`."""
    room = max(px(least[1]), window.winfo_screenheight() - px(90))
    window.geometry(f"{px(width)}x{min(px(height), room)}")
    window.minsize(px(least[0]), px(least[1]))


def full_screen_key(window) -> None:
    """F11 makes a window fill the screen, and small again."""
    window.bind("<F11>", lambda _e: window.attributes("-fullscreen", not window.attributes("-fullscreen")))


def button_width(root, label: str) -> int:
    """Width for a page button, in ttk's unit (digits), that fits its label in bold too."""
    fonts = (root.fonts["bold"], tkfont.nametofont("TkDefaultFont"))
    return max(4, *(-(-font.measure(label) // font.measure("0")) for font in fonts))


def card(parent, title: str | None = None, px=int) -> ttk.Frame:
    """A bordered panel. Pack or grid the returned frame's `.outer`; fill the frame itself."""
    outer = ttk.Frame(parent, style="Card.TFrame", padding=px(12))
    if title:
        ttk.Label(outer, text=title, style="Head.TLabel").pack(anchor="w", pady=(0, px(6)))
    inner = ttk.Frame(outer, style="Plain.TFrame")
    inner.pack(fill="both", expand=True)
    inner.outer = outer
    return inner


def wrap(label: ttk.Label, container) -> None:
    """Break the label's lines where the container ends."""
    def fit(event):
        width = max(100, event.width - 12)
        # The label's own size can move the container by a pixel, so following that would never end.
        if abs(width - int(str(label.cget("wraplength")) or 0)) > 6:
            label.configure(wraplength=width)
    container.bind("<Configure>", fit, add="+")


def show_buttons(buttons, wanted, **place) -> None:
    """Pack only the wanted ones of these buttons, in this order."""
    wanted = [b for b in buttons if b in wanted]
    if wanted != [b for b in buttons if b.winfo_manager()]:
        for b in buttons:
            b.pack_forget()
        for b in wanted:
            b.pack(**place)


class Tip:
    """A small explanation that follows the pointer."""

    def __init__(self, widget):
        self.widget, self.text, self.window, self.waiting = widget, "", None, None
        widget.bind("<Leave>", lambda _e: self.show(""), add="+")
        widget.bind("<ButtonPress>", lambda _e: self.show(""), add="+")
        widget.bind("<Destroy>", lambda _e: self.show(""), add="+")

    def show(self, text: str) -> None:
        if text == self.text:
            return
        self.text = text
        if self.waiting:
            self.widget.after_cancel(self.waiting)
        if self.window:
            self.window.destroy()
        self.window = None
        self.waiting = self.widget.after(450, self._open) if text else None

    def _open(self):
        self.waiting = None
        root = self.widget.winfo_toplevel()
        self.window = tk.Toplevel(root)
        self.window.overrideredirect(True)
        label = tk.Label(self.window, text=self.text, background=CARD2, foreground=TEXT, justify="left", padx=8, pady=6,
                         wraplength=int(root.winfo_width() * 0.35), highlightthickness=1, highlightbackground=LINE)
        label.pack()
        x = min(self.widget.winfo_pointerx(), root.winfo_rootx() + root.winfo_width() - label.winfo_reqwidth() - 8)
        self.window.geometry(f"+{x}+{self.widget.winfo_pointery() + 18}")


# Heading of a column -> what it means.
TIPS = {
    "Good for": "What the model is best used for, from this app's own list. — means it isn't on the list.",
    "Can do": "What it handles besides text: calling tools, reading images, hearing audio, thinking before it answers.",
    "Released": "When the model came out. ~ means about: when its Hugging Face page was made.",
    "Country": "Where the maker of the original model is based.",
    "Size (b)": "Billions of parameters. More usually means better answers, but slower.",
    "Params": "Number of parameters. More usually means better answers, but slower.",
    "Quantization": "How far the weights were compressed. Fewer bits are smaller and faster, but less exact.",
    "Size (GB)": "Size on disk. It needs at least this much memory to run.",
    "Tok/s": "Tokens written per second, about 3/4 of a word each: the middle run of each prompt, averaged.",
    "Tokens/sec": "Tokens written per second, about 3/4 of a word each. In Pi: at its context size if auto-tune "
                  "tried that, or else in the newest benchmark.",
    "Last tok/s": "Tokens written per second, about 3/4 of a word each, in the newest benchmark.",
    "Change": "Compared with the model's run before it with the same prompts. ≈ means it could be chance.",
    "Smartness": "Right answers to the 27 questions. \"old\" scores used easier questions and don't compare.",
    "On GPU": "Share of the model in GPU memory. The rest runs on the CPU, which is slower.",
    "Long input (s)": "Seconds to read about 3,000 tokens and answer a question about them.",
    "Warmup (s)": "Seconds to load the model into memory.",
    "Sanity": "Replies that answered the prompt, out of all runs.",
    "Runs on": "Where the model is expected to run on this computer.",
    "Settings": "ctx = context size, gpu = layers on the GPU, threads = CPU threads. default = Ollama decides.",
    "In use": "Stored in the model, for every program: ctx = context size, gpu = layers on the GPU, threads = CPU "
              "threads. What is not listed, Ollama decides.",
    "Server settings": "Settings of the Ollama server during the run. They apply to every model.",
    "Based on": "Measured by auto-tune, or estimated from the model's size and this computer.",
    "Context used": "Estimated tokens this package adds to every request, before you type anything.",
    "Left for the chat": "Context minus what Pi, your packages and skills use by themselves (estimate).",
    "Context": "Tokens Pi may send to the model at once.",
    "Context in use": "Tokens the model reads at most when a program doesn't ask for another number, as Pi doesn't.",
    "CPU threads": "Stored in the model, for every program. auto = Ollama decides.",
    "GPU layers": "Layers of the model on the GPU, stored in the model, for every program. auto = Ollama decides.",
}


def text_box(parent, root, height=6, mono=False) -> tk.Text:
    """Read-only dark text area with a scrollbar and a few text styles."""
    frame = ttk.Frame(parent, style="Plain.TFrame")
    text = tk.Text(frame, height=height, wrap="word", state="disabled", background=CARD,
                   foreground=TEXT, borderwidth=0, highlightthickness=0, insertbackground=TEXT,
                   selectbackground=SELECT, selectforeground=TEXT,
                   font=root.fonts["mono"] if mono else "TkDefaultFont")
    sb = ttk.Scrollbar(frame, command=text.yview)
    text.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y")
    text.pack(side="left", fill="both", expand=True)
    text.tag_configure("head", font=root.fonts["head"], spacing1=8, spacing3=4)
    text.tag_configure("muted", foreground=MUTED)
    text.tag_configure("error", foreground=ERR)
    text.tag_configure("warn", foreground=WARN)
    text.tag_configure("ok", foreground=OK)
    text.tag_configure("mono", font=root.fonts["mono"])
    text.outer = frame
    return text


def set_text(widget: tk.Text, parts) -> None:
    """Replace the contents with (text, tag) pairs."""
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    for text, tag in parts:
        widget.insert("end", text, tag or ())
    widget.configure(state="disabled")


class Table(ttk.Frame):
    """Treeview with click-to-sort headings and scrollbars that keeps its selection.

    columns: (key, heading, width, anchor, stretch). Rows: {"id", "cells": {key: text},
    "sort": {key: raw value}, "tags"}. Missing sort values always go last.
    drop: columns to leave out, in this order, while the table is too narrow for all.
    on_tick: gives every row a checkbox showing row["on"], and is called with the id of a row
    when it is clicked, or chosen with Space. tick_box_only: only clicks on the checkbox itself count.
    A row with "on" None has no checkbox.
    on_tick_all: gives the heading a checkbox too, and is called with whether to tick all rows or none.
    """

    def __init__(self, parent, columns, px, height=6, on_select=None, drop=(), on_tick=None,
                 tick_box_only=False, on_tick_all=None):
        super().__init__(parent, style="Plain.TFrame")
        self.columns, self.rows, self.on_select = columns, [], on_select
        self.sort_key, self.sort_desc = None, False
        self.keys, self.drop, self.fitted = [c[0] for c in columns], drop, True
        self.widths = {c[0]: px(c[2]) for c in columns}
        self.indent = {}
        self.tree = ttk.Treeview(self, columns=[c[0] for c in columns], show="headings",
                                 height=height, selectmode="browse")
        self.on_tick, self.tick_width = on_tick, px(38) if on_tick else 0
        self.tick_regions = ("tree",) if tick_box_only else ("tree", "cell")
        if on_tick:
            self.tree.configure(show="tree headings", style="Ticks.Treeview")
            self.tree.column("#0", width=self.tick_width, minwidth=self.tick_width, stretch=False)
            self.tree.bind("<ButtonRelease-1>", self._click)
            self.tree.bind("<space>", lambda _e: self.selected() and on_tick(self.selected()))
        self.on_tick_all = on_tick_all
        if on_tick_all:
            self.tree.heading("#0", command=lambda: self.ticks() and on_tick_all(not all(self.ticks())))
        for key, heading, width, anchor, stretch in columns:
            self.tree.heading(key, text=self.indent.get(key, "") + heading, anchor=anchor,
                              command=lambda k=key: self.sort_by(k))
            self.tree.column(key, width=px(width), minwidth=px(min(width, 50)),
                             anchor=anchor, stretch=stretch)
        ysb = ttk.Scrollbar(self, command=self.tree.yview)
        xsb = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=lambda *a: self._auto(ysb, *a),
                            xscrollcommand=lambda *a: xsb.set(*a) if self.drop else self._auto(xsb, *a))
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")
        xsb.grid(row=1, column=0, sticky="ew")
        self.tree.tag_configure("error", foreground=ERR)
        self.tree.tag_configure("warn", foreground=WARN)
        self.tree.tag_configure("muted", foreground=MUTED)
        self.tree.tag_configure("best", foreground=ACCENT)
        self.tree.tag_configure("active", foreground=BLUE)
        if on_select:
            self.tree.bind("<<TreeviewSelect>>", lambda _e: on_select())
        self.bar_width = ysb.winfo_reqwidth()
        self.xsb = xsb
        self.bind("<Configure>", lambda _e: self._fit())
        self.tip = Tip(self.tree)
        self.tree.bind("<Motion>", self._explain)

    def _click(self, event):
        if self.tree.identify_region(event.x, event.y) in self.tick_regions:
            self.on_tick(self.tree.identify_row(event.y))

    def _explain(self, event):
        text = ""
        if self.tree.identify_region(event.x, event.y) == "heading":
            column = self.tree.identify_column(event.x)
            key = self.tree.column(column, "id")
            text = TIPS.get(next((c[1] for c in self.columns if c[0] == key), ""), "")
            if column == "#0" and self.on_tick_all and self.ticks():
                text = "Untick all" if all(self.ticks()) else "Tick all"
        self.tip.show(text)

    def _fit(self):
        """Show the columns there is room for.

        Depends only on the width of the whole table. Reacting to the scrollbars, which come and go
        with the columns, could go on forever.
        """
        keys, room = list(self.keys), self.winfo_width() - self.bar_width - self.tick_width
        if room <= 1:
            return
        for key in self.drop if self.fitted else ():
            if sum(self.widths[k] for k in keys) <= room:
                break
            if key in keys:
                keys.remove(key)
        if tuple(keys) != tuple(self.tree.cget("displaycolumns")):
            self.tree.configure(displaycolumns=keys)
            for key in keys:
                self.tree.column(key, width=self.widths[key])
        self._space_out(keys)
        if self.drop:
            if sum(self.widths[k] for k in keys) <= room:
                self.xsb.grid_remove()
            else:
                self.xsb.grid()

    def _space_out(self, keys):
        """Left-aligned text right after a right-aligned number needs a gap."""
        anchor = {c[0]: c[3] for c in self.columns}
        indent = {b: "    " for a, b in zip(keys, keys[1:]) if anchor[a] == "e" and anchor[b] == "w"}
        if indent != self.indent:
            self.indent = indent
            self._draw_headings()
            for row in self.rows:
                self.tree.item(row["id"], values=self._values(row))

    def fit(self, on: bool) -> None:
        """Leave out columns that don't fit, or show all and scroll sideways."""
        self.fitted = on
        self._fit()

    @staticmethod
    def _auto(sb, first, last):
        """Hide a scrollbar while everything fits."""
        sb.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            sb.grid_remove()
        else:
            sb.grid()

    def selected(self) -> str | None:
        chosen = self.tree.selection()
        return chosen[0] if chosen else None

    def show_columns(self, keys) -> None:
        """Show only these columns, in this order."""
        self.keys = list(keys)
        self.tree.configure(displaycolumns=self.keys)
        self._fit()
        if self.sort_key not in keys:
            self.sort_key = None

    def select(self, row_id: str) -> None:
        if self.tree.exists(row_id):
            self.tree.selection_set(row_id)
            self.tree.see(row_id)

    def set_rows(self, rows) -> None:
        self.rows = list(rows)
        self._draw()

    def update_cells(self, row_id: str, tags=None, **cells) -> None:
        for row in self.rows:
            if row["id"] == row_id:
                row["cells"].update(cells)
                if tags is not None:
                    row["tags"] = tags
                self.tree.item(row_id, values=self._values(row), tags=row.get("tags") or ())

    def sort_by(self, key: str) -> None:
        # Numbers start with the biggest first, text from A to Z.
        numeric = any(isinstance(r["sort"].get(key), (int, float)) for r in self.rows)
        self.sort_desc = (not self.sort_desc) if key == self.sort_key else numeric
        self.sort_key = key
        self._draw()

    def _tick(self, row):
        return self.nametowidget(".").tick_images[bool(row["on"])] if self.on_tick and row["on"] is not None else ""

    def ticks(self) -> list[bool]:
        """Whether each row that has a checkbox is ticked."""
        return [bool(row["on"]) for row in self.rows if row["on"] is not None]

    def _values(self, row):
        return [self.indent.get(c[0], "") + str(row["cells"].get(c[0], "")) for c in self.columns]

    def _draw_headings(self) -> None:
        for col, heading, *_ in self.columns:
            arrow = ("  ▼" if self.sort_desc else "  ▲") if col == self.sort_key else ""
            self.tree.heading(col, text=self.indent.get(col, "") + heading + arrow)
        if self.on_tick_all:
            root, ticks = self.nametowidget("."), self.ticks()
            self.tree.heading("#0", image="" if not ticks else root.some_image if any(ticks) and not all(ticks)
                              else root.tick_images[ticks[0]])

    def _draw(self) -> None:
        keep, rows, key = self.selected(), self.rows, self.sort_key
        if key:
            def raw(row):
                value = row["sort"].get(key, row["cells"].get(key))
                return value.lower() if isinstance(value, str) else value
            known = [r for r in rows if raw(r) is not None]
            known.sort(key=raw, reverse=self.sort_desc)
            rows = known + [r for r in rows if raw(r) is None]
        self._draw_headings()
        self.tree.delete(*self.tree.get_children())
        for row in rows:
            self.tree.insert("", "end", iid=row["id"], values=self._values(row),
                             tags=row.get("tags") or (), image=self._tick(row))
        ids = [r["id"] for r in rows]
        if ids:
            choice = keep if keep in ids else ids[0]
            self.tree.selection_set(choice)
            self.tree.see(choice)
        elif self.on_select:
            self.on_select()


class SpeedChart(tk.Canvas):
    """Speed over time: one model stands out, the others stay gray for context."""

    def __init__(self, parent, root, px):
        super().__init__(parent, background=CARD, highlightthickness=0, height=px(150))
        self.root, self.px = root, px
        self.benchmarks, self.series, self.focus_name = [], {}, None
        self.points = []
        self.bind("<Configure>", lambda _e: self.draw())
        self.bind("<Motion>", self._hover)
        self.bind("<Leave>", lambda _e: self.delete("tip"))

    def show(self, benchmarks, series, focus_name) -> None:
        """benchmarks: x labels, oldest first. series: {name: {benchmark index: (speed, details)}}."""
        self.benchmarks, self.series, self.focus_name = benchmarks, series, focus_name
        self.draw()

    def draw(self) -> None:
        px, small = self.px, self.root.fonts["small"]
        self.delete("all")
        self.points = []
        width, height = self.winfo_width(), self.winfo_height()
        speeds = [v[0] for runs in self.series.values() for v in runs.values()]
        if not speeds:
            self.create_text(px(4), px(4), anchor="nw", fill=MUTED, font="TkDefaultFont",
                             text="No speeds to show yet. Run a benchmark first.")
            return
        left, right, top, bottom = px(44), width - px(110), px(30), height - px(26)
        if right - left < px(80) or bottom - top < px(30):
            return
        rough = max(speeds) / 4
        magnitude = 10 ** len(str(int(rough))) / 10 if rough >= 1 else 0.1
        step = next(m * magnitude for m in (1, 2, 5, 10) if m * magnitude * 4 >= max(speeds))
        peak = next(n * step for n in range(1, 6) if n * step >= max(speeds))

        def x(i):
            return left + (right - left) * (i / (len(self.benchmarks) - 1)
                                            if len(self.benchmarks) > 1 else 0.5)

        def y(speed):
            return bottom - (bottom - top) * speed / peak

        title = f"{self.focus_name}: tok/s in each benchmark"
        if len(self.series) > 1:
            title += "   (other models in gray)"
        self.create_text(px(4), px(2), anchor="nw", text=title, fill=TEXT, font="TkDefaultFont")
        tick = 0.0
        while tick <= peak + step / 100:
            self.create_line(left, y(tick), right, y(tick), fill=LINE)
            self.create_text(left - px(8), y(tick), anchor="e", text=f"{tick:g}", fill=MUTED,
                             font=small)
            tick += step
        every = max(1, -(-len(self.benchmarks) * px(105) // max(1, int(right - left + px(105)))))
        for i, label in enumerate(self.benchmarks):
            if (len(self.benchmarks) - 1 - i) % every == 0:
                self.create_text(x(i), bottom + px(8), anchor="n", text=label, fill=MUTED,
                                 font=small)
        others = [n for n in self.series if n != self.focus_name]
        for name in [*others, self.focus_name]:  # the chosen model is drawn on top
            runs = sorted((self.series.get(name) or {}).items())
            chosen = name == self.focus_name
            color, r = (ACCENT, px(4)) if chosen else ("#4a586a", px(2))
            coords = [c for i, (speed, _) in runs for c in (x(i), y(speed))]
            if len(coords) > 2:
                self.create_line(*coords, fill=color, width=px(2) if chosen else px(1))
            for i, (speed, details) in runs:
                self.create_oval(x(i) - r, y(speed) - r, x(i) + r, y(speed) + r, fill=color,
                                 outline=CARD, width=px(2) if chosen else 1)
                self.points.append((x(i), y(speed), name, i, speed, details))
            if chosen and runs:
                i, (speed, _) = runs[-1]
                self.create_text(x(i) + px(10), y(speed), anchor="w", fill=TEXT, font=small,
                                 text=f"{speed:.1f} tok/s")

    def _hover(self, event) -> None:
        px = self.px
        self.delete("tip")
        near = min(self.points, default=None, key=lambda p: (p[0] - event.x) ** 2
                   + (p[1] - event.y) ** 2)
        if not near or (near[0] - event.x) ** 2 + (near[1] - event.y) ** 2 > px(24) ** 2:
            return
        cx, cy, name, i, speed, details = near
        r = px(6)
        self.create_oval(cx - r, cy - r, cx + r, cy + r, outline=TEXT, width=px(1), tags="tip")
        text = self.create_text(cx + px(16), cy, anchor="nw", fill=TEXT, tags="tip",
                                font=self.root.fonts["small"],
                                text=f"{name}\n{speed:.1f} tok/s, {self.benchmarks[i]}\n{details}")
        x1, y1, x2, y2 = self.bbox(text)
        dx = -(x2 - x1) - px(32) if x2 + px(10) > self.winfo_width() else 0
        dy = min(0, self.winfo_height() - px(10) - y2)
        self.move(text, dx, dy)
        x1, y1, x2, y2 = self.bbox(text)
        pad = px(6)
        box = self.create_rectangle(x1 - pad, y1 - pad, x2 + pad, y2 + pad, fill=CARD2,
                                    outline=LINE, tags="tip")
        self.tag_raise(text, box)
