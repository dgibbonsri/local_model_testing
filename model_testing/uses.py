"""What a model is used for, and what that asks of its settings: how much context, and which speed counts."""
from __future__ import annotations

from typing import NamedTuple


class Use(NamedTuple):
    name: str
    context: int  # tokens it needs at least; for Pi this is measured instead, see pi_context.needed
    read: int     # new tokens the model reads in a typical turn. What it read earlier is remembered.
    reply: int    # tokens it writes then


USES = {
    "chat": Use("Chat", 8192, 300, 400),
    "pi": Use("Coding with Pi", 24576, 2000, 400),      # a file or the output of a command, then the next step
    "best": Use("Best answers", 16384, 500, 1500),      # a hard question; much of the reply is thinking
    "long": Use("Long documents", 32768, 12000, 500),   # about 25 pages, then a summary
}


def turn_text(use: str) -> str:
    u = USES[use]
    return f"A typical turn reads {u.read:,} tokens and writes {u.reply:,}."


def seconds(trial: dict, use: str | None) -> float | None:
    """How long a typical turn takes with the speeds of an auto-tune test, or None if not known."""
    if not (use and trial["speed"] and trial.get("read_speed")):
        return None
    return USES[use].read / trial["read_speed"] + USES[use].reply / trial["speed"]


def timed(trials: list[dict], use: str | None) -> bool:
    """Can these tests be compared by the time of a turn? Tests from older versions have no reading speed."""
    worked = [t for t in trials if t["speed"]]
    return bool(worked) and all(seconds(t, use) for t in worked)


def ranking(trials: list[dict], use: str | None):
    """A function that says how good a test is, higher is better: turns per second, or else writing speed."""
    if timed(trials, use):
        return lambda t: 1 / seconds(t, use) if t["speed"] else 0.0
    return lambda t: t["speed"] or 0.0
