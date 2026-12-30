"""Guided setup: which model suits a use, what has to be done to run it well, and doing that. No window code."""
from __future__ import annotations

import os
import shutil
from typing import NamedTuple

from . import catalog, tuning
from .ollama_client import full_name, too_old
from .uses import USES

FITS = {"pi": ("Coding", "Agents"), "chat": ("General", "Chat"), "best": ("Reasoning", "General", "general"), "long": ("Documents", "General")}  # words in Pick.good_for
SPARE = 2e9  # bytes to leave free on the disk


class Choice(NamedTuple):
    name: str
    gb: float
    good_for: str
    speed: str
    installed: bool
    suits: bool     # is it made for this use?
    requires: str   # oldest version of Ollama that runs it


def _tokens(text: str) -> int:
    """The number in text such as "256K" or "1M"."""
    number = text.rstrip("KMk")
    return int(float(number) * {"K": 1024, "M": 1024**2}.get(text[-1:].upper(), 1)) if number else 0


def choices(use: str, hw: tuning.Hardware, installed: list, context: int, hide_chinese: bool = False) -> list[Choice]:
    """Models that run well here and can do this, the best for the use first. `installed`: ModelInfo list."""
    here = {m.name.lower(): m for m in installed}
    order = {p.name: number for number, p in enumerate(catalog.MODELS)}
    found = []
    for p, rank, speed in catalog.recommended(hw):
        there = full_name(p.name).lower() in here
        if (use == "pi" and "tools" not in p.can_do or _tokens(p.context) < context
                or hide_chinese and "China" in p.countries and not there):
            continue
        found.append(Choice(p.name, p.gb, p.good_for, speed, there, any(word in p.good_for for word in FITS[use]), p.requires))
    slow = {p.name for p, rank, _ in catalog.recommended(hw) if rank >= catalog.UNSUITABLE}  # there for their answers
    found.sort(key=lambda c: (c.name in slow, not c.suits, order[c.name]))
    listed = {full_name(c.name).lower() for c in found}
    for m in installed:  # models the user has that are not in the list of the app, or are slow here
        if m.name.lower() not in listed and not (use == "pi" and m.capabilities and "tools" not in m.capabilities):
            found.append(Choice(m.name, m.size_bytes / 1e9, catalog.good_for(m.name, installed), tuning.fit_label(m.size_bytes, hw),
                                True, False, ""))
    return found


class Step(NamedTuple):
    key: str
    text: str
    detail: str
    done: bool = False


def steps(choice: Choice, use: str, versions: dict, ollama: str, tune: bool, tuned: str = "", in_pi: bool = False) -> list[Step]:
    """What it takes to use this model, in order.

    `versions`: program -> installed version, "" if it is not. `ollama`: version of the running server.
    `tuned`: the best settings, if they were measured already.
    """
    found = []
    old = too_old(ollama or versions.get("ollama", ""), choice.requires)
    if not versions.get("ollama"):
        found.append(Step("ollama", "Install Ollama", "It runs the models"))
    elif old:
        found.append(Step("ollama", "Update Ollama", f"This model needs {choice.requires} or newer"))
    else:
        found.append(Step("ollama", "Ollama", "Installed", True))
    if use == "pi":
        there = bool(versions.get("pi"))
        found.append(Step("pi", "Pi" if there else "Install Pi", "Installed" if there else
                          "The coding agent, with Node.js if that is missing", there))
    found.append(Step("model", choice.name if choice.installed else f"Download {choice.name}",
                      "Installed" if choice.installed else f"{choice.gb:.1f} GB", choice.installed))
    if tuned:
        found.append(Step("tune", "Best settings", f"Measured already: {tuned}", True))
    elif tune:
        found.append(Step("tune", "Find the best settings", "Takes a few minutes, 20 or more for big models"))
    found.append(Step("apply", "Apply the settings", (("Changes the model in Ollama" + (
        ", and Pi" if in_pi else ", and adds it to Pi")) if use == "pi" else "Changes the model in Ollama")
        + ("" if tune or tuned else ". Estimated from your hardware, not tested")))
    return found


def run(todo: list[Step], actions: dict, report, stopped) -> bool:
    """Do the steps with actions[key](), which return a short result. False if stopped or one failed.

    report(key, state, text): state is "running", "done", "failed" or "stopped".
    """
    from .ollama_client import Cancelled
    from .pi import PiStopped
    for step in todo:
        if step.done:
            continue
        if stopped():
            report(step.key, "stopped", "Not done")
            return False
        report(step.key, "running", "")
        try:
            text = actions[step.key]()
        except (Cancelled, PiStopped):
            report(step.key, "stopped", "Stopped")
            return False
        except Exception as e:  # whatever it is, the user has to see it
            report(step.key, "failed", str(e))
            return False
        report(step.key, "done", text)
    return True


def disk_free() -> int | None:
    """Free bytes on the disk where Ollama most likely keeps its models."""
    for folder in (os.environ.get("OLLAMA_MODELS"), "/usr/share/ollama", os.path.expanduser("~")):
        if folder and os.path.isdir(folder):
            try:
                return shutil.disk_usage(folder).free
            except OSError:
                continue
    return None


def no_room(gb: float, free: int | None) -> str:
    """Why a download of this size does not fit, or ""."""
    if free is None or gb * 1e9 + SPARE <= free:
        return ""
    return f"Not enough disk space: the model takes {gb:.1f} GB and {free / 1e9:.1f} GB is free."


def next_step(name: str, use: str) -> str:
    """How to start using the model."""
    return (f"Open a terminal in your project, run pi, then type /model and choose {name}." if use == "pi"
            else f"To chat, open a terminal and run: ollama run {name}")


def use_text(use: str) -> str:
    return {"chat": "Questions, writing and ideas. The shortest wait for an answer.",
            "best": "Hard questions, where a right answer matters more than a quick one. The model should think first.",
            "pi": "An agent that reads and changes files in your projects. Needs a model that can use tools.",
            "long": "Reading and summarising reports or books. Needs a lot of context, and reads slowly on the CPU."}[use]


assert set(FITS) == set(USES)
