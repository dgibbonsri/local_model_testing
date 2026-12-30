"""Reads the part of Markdown that README.md uses, so that the app can show it."""
from __future__ import annotations

import re
from typing import NamedTuple


class Block(NamedTuple):
    kind: str         # "head", "text", "item", "code" or "table"
    text: str = ""
    level: int = 0    # of a heading, or how deep a list is; text can also belong to a list
    mark: str = ""    # in front of an item: a bullet or a number
    rows: tuple = ()  # of a table: tuples of cells, the first row is the heading


class Piece(NamedTuple):
    text: str
    bold: bool = False
    code: bool = False
    link: str = ""


ITEM = re.compile(r"( *)([-*]|\d+\.) +(.*)")
INLINE = re.compile(r"`(?P<code>[^`]+)`|\*\*(?P<bold>.+?)\*\*|\[(?P<label>[^\]]+)\]\((?P<link>[^)\s]+)\)")


def anchor(heading: str) -> str:
    """What GitHub calls a heading in links: "Pi's folders" is #pis-folders."""
    return re.sub(r"[^\w\- ]", "", plain(heading).lower()).replace(" ", "-")


def parse(source: str) -> list[Block]:
    blocks, lines, i, fresh = [], source.splitlines(), 0, True
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line.strip():
            fresh = True
            continue
        last = blocks[-1] if blocks and not fresh else None  # what this line may go on with
        fresh = False
        heading, item = re.fullmatch(r"(#+) +(.+?) *#*", line), ITEM.fullmatch(line)
        if line.startswith("```"):
            code = []
            while i < len(lines) and not lines[i].startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            blocks.append(Block("code", "\n".join(code)))
            fresh = True
        elif heading:
            blocks.append(Block("head", heading[2], len(heading[1])))
            fresh = True
        elif line.lstrip().startswith("|"):
            cells = tuple(cell.strip() for cell in line.strip().strip("|").split("|"))
            if last and last.kind == "table":
                if not all(re.fullmatch(r":?-+:?", cell) for cell in cells):
                    blocks[-1] = last._replace(rows=(*last.rows, cells))
            else:
                blocks.append(Block("table", rows=(cells,)))
        elif item:
            blocks.append(Block("item", item[3], 1 + len(item[1]) // 2, "•" if item[2] in "-*" else item[2]))
        elif last and last.kind in ("text", "item"):
            blocks[-1] = last._replace(text=f"{last.text} {line.strip()}")
        else:
            blocks.append(Block("text", line.strip(), (len(line) - len(line.lstrip())) // 2))
    return blocks


def inline(text: str, bold: bool = False, link: str = "") -> list[Piece]:
    """Text cut into pieces that look the same."""
    found, at = [], 0
    for match in INLINE.finditer(text):
        if match.start() > at:
            found.append(Piece(text[at:match.start()], bold, False, link))
        if match["code"]:
            found.append(Piece(match["code"], bold, True, link))
        elif match["bold"]:
            found += inline(match["bold"], True, link)
        else:
            found += inline(match["label"], bold, match["link"])
        at = match.end()
    if at < len(text):
        found.append(Piece(text[at:], bold, False, link))
    return found


def plain(text: str) -> str:
    return "".join(piece.text for piece in inline(text))
