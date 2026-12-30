"""Read me page of the desktop app: shows README.md with its contents beside it."""
from __future__ import annotations

import tkinter as tk
import webbrowser
from tkinter import font as tkfont, ttk

from . import markdown, ui


class ReadmePage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app, self.source, self.places = app, None, {}  # anchor of a heading -> where it is in the text
        self.tables = []  # (labels with the length of their column, all lengths)
        px = app.px
        side = ui.card(self, "Contents", px)
        side.outer.pack(side="left", fill="y", padx=(0, px(10)))
        self.contents = ui.text_box(side, app)
        self.contents.configure(width=30, cursor="arrow")
        self.contents.outer.pack(fill="both", expand=True)
        box = ui.card(self, px=px)
        box.outer.pack(side="left", fill="both", expand=True)
        self.text = ui.text_box(box, app)
        self.text.configure(width=20, padx=px(8), cursor="arrow", spacing2=px(2))
        self.text.outer.pack(fill="both", expand=True)
        base = tkfont.nametofont("TkDefaultFont")
        size = abs(base.actual("size"))
        self.heads = [tkfont.Font(self, family=base.actual("family"), size=size + more, weight="bold") for more in (7, 4, 1)]
        for level, font in enumerate(self.heads, 1):
            self.text.tag_configure(f"head{level}", font=font, spacing1=px(18 if level > 1 else 0), spacing3=px(6))
        for deep in range(6):
            self.text.tag_configure(f"text{deep}", lmargin1=px(22 * deep), lmargin2=px(22 * deep), spacing3=px(8))
        for deep in range(1, 6):
            self.text.tag_configure(f"item{deep}", lmargin1=px(22 * deep - 16), lmargin2=px(22 * deep), spacing3=px(4),
                                    tabs=(px(22 * deep),))
        self.text.tag_configure("code", font=app.fonts["mono"], background=ui.CARD2)
        self.text.tag_configure("block", font=app.fonts["mono"], background=ui.CARD2, lmargin1=px(12), lmargin2=px(12),
                                lmargincolor=ui.CARD2, spacing3=0)
        for widget in (self.text, self.contents):
            widget.tag_configure("bold", font=app.fonts["bold"])
            widget.tag_configure("link", foreground=ui.BLUE)
            widget.tag_bind("link", "<Enter>", lambda _e, w=widget: w.configure(cursor="hand2"))
            widget.tag_bind("link", "<Leave>", lambda _e, w=widget: w.configure(cursor="arrow"))
        self.contents.tag_configure("deeper", lmargin1=px(14), lmargin2=px(24))
        self.contents.tag_configure("entry", lmargin2=px(10), spacing1=px(3), spacing3=px(3))
        self.text.bind("<Configure>", lambda _e: self._fit())

    def opened(self):
        """The page came to the front."""
        try:
            with open(self.app.readme_path, encoding="utf-8") as f:
                source = f.read()
        except (OSError, ValueError) as e:
            source = f"# Read me\nREADME.md could not be read. {e}"
        if source != self.source:
            self.source = source
            self.draw(markdown.parse(source))

    def draw(self, blocks):
        self.places, self.tables = {}, []
        for widget in (self.text, self.contents):
            widget.configure(state="normal")
            for tag in widget.tag_names():
                if tag.startswith("to:"):
                    widget.tag_delete(tag)
            widget.delete("1.0", "end")
        for number, block in enumerate(blocks):
            if block.kind == "head":
                self._head(block)
            elif block.kind == "table":
                self._table(block.rows)
            elif block.kind == "code":
                self.text.insert("end", block.text + "\n", "block")
                self.text.insert("end", "\n")
            else:
                line = f"{block.kind}{min(block.level, 5)}"
                if block.mark:
                    self.text.insert("end", f"{block.mark}\t", line)
                self._pieces(block.text, line)
                self.text.insert("end", "\n", line)
        for widget in (self.text, self.contents):
            widget.configure(state="disabled")
        self._fit()

    def _head(self, block):
        name = markdown.anchor(block.text)
        self.places[name] = self.text.index("end-1c")
        self._pieces(block.text, f"head{min(block.level, 3)}")
        self.text.insert("end", "\n", f"head{min(block.level, 3)}")
        if block.level > 1:
            tags = (self._link(self.contents, f"#{name}"), "link", "entry", *(("deeper",) if block.level > 2 else ()))
            self.contents.insert("end", markdown.plain(block.text) + "\n", tags)

    def _pieces(self, text, line):
        for piece in markdown.inline(text):
            tags = [line]
            if piece.bold:
                tags.append("bold")
            if piece.code:
                tags.append("code")
            if piece.link:
                tags += [self._link(self.text, piece.link), "link"]
            self.text.insert("end", piece.text, tuple(tags))

    def _link(self, widget, target) -> str:
        """The tag that makes text open an address or go to a heading."""
        tag = f"to:{target}"
        widget.tag_bind(tag, "<Button-1>", lambda _e: self.go(target))
        return tag

    def go(self, target):
        if target.startswith("#"):
            if target[1:] in self.places:
                self.text.yview(self.places[target[1:]])
        elif target.startswith(("https://", "http://")):
            webbrowser.open(target)

    def _table(self, rows):
        px, grid = self.app.px, tk.Frame(self.text, background=ui.LINE)
        columns = max(map(len, rows))
        lengths = [max(len(markdown.plain(row[c])) if c < len(row) else 0 for row in rows) for c in range(columns)]
        labels = []
        for r, row in enumerate(rows):
            for c in range(columns):
                pieces = markdown.inline(row[c]) if c < len(row) else []
                bold = not r or bool(pieces) and all(p.bold for p in pieces)
                label = tk.Label(grid, text="".join(p.text for p in pieces), background=ui.CARD if r else ui.CARD2,
                                 foreground=ui.TEXT, font=self.app.fonts["bold"] if bold else "TkDefaultFont",
                                 justify="left", anchor="nw", padx=px(8), pady=px(5))
                label.grid(row=r, column=c, sticky="nsew", padx=(0, 1), pady=(0, 1))
                labels.append((label, c))
        for widget in (grid, *(label for label, _ in labels)):  # the wheel would stop at the table
            widget.bind("<MouseWheel>", lambda e: self.text.event_generate("<MouseWheel>", delta=e.delta))
            for button in ("<Button-4>", "<Button-5>"):
                widget.bind(button, lambda _e, b=button: self.text.event_generate(b))
        self.tables.append((labels, lengths))
        self.text.window_create("end", window=grid, padx=0, pady=px(4))
        self.text.insert("end", "\n\n")

    def _fit(self):
        """Break the lines in tables where the page ends. Columns with more text get more room."""
        room = self.text.winfo_width() - self.app.px(24)
        letter = tkfont.nametofont("TkDefaultFont").measure("n")
        for labels, lengths in self.tables:
            wanted = [length * letter + self.app.px(8) for length in lengths]
            free = room - self.app.px(18) * len(lengths)
            narrow = min(1.0, max(free, 1) / max(sum(wanted), 1))
            for label, column in labels:
                label.configure(wraplength=max(int(wanted[column] * narrow), self.app.px(60)))
