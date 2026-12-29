"""What the Home page says about this computer's setup. No window code, so it can be tested."""
from __future__ import annotations

import os
import shutil
import sys
from typing import NamedTuple

from . import tuning
from .ollama_client import too_old
from .uses import ranking, seconds, USES

FIXABLE = FAILED, OTHERS, SLOWER = "Failed when tested", "Not the tuned settings", "Can be faster"
CLOSE = 0.97  # within 3% counts as equally fast, as in auto-tune


class Status(NamedTuple):
    text: str
    tag: str            # row color of ui.Table: "best", "warn", "error" or "muted"
    about: str          # the same in a sentence or two
    speed: float | None = None  # measured with exactly the settings in use


def model_status(used: dict | None, measured: dict | None, still_counts: bool, use: str | None = None,
                 need: int | None = None) -> Status:
    """How well the settings in use were tested. `still_counts`: is the auto-tune result not outdated?

    `use` is a key of USES and `need` the context it takes.
    """
    if used is None:
        return Status("Unknown", "muted", "Ollama did not say which settings this model has.")
    if need and used.get("num_ctx") and used["num_ctx"] < need:
        return Status("Too little context", "warn", f"{USES[use].name} needs {need:,} and this model has "
                                                    f"{used['num_ctx']:,}, so long chats and files get cut off.")
    if not measured:
        return Status("Not tuned", "warn", "No settings were measured for this model yet. Auto-tune finds the fastest.")
    if not still_counts:
        return Status("Tune again", "warn", "Its auto-tune result no longer counts, because the model or the "
                                            "computer changed or it ran out of memory since.")
    size = used.get("num_ctx")
    trial = next((t for t in measured["trials"] if t["options"] == used), None)
    if trial and not trial["speed"]:
        return Status(FAILED, "error", "These settings did not work during auto-tune.")
    best = tuning.tested_sizes(measured, use).get(size)
    if not best:
        return Status("Context not tested", "warn", (f"Auto-tune did not try a context of {size:,}" if size else
                      "The context is not known") + ", so the best settings for it are not known.")
    rank, turn = ranking(measured["trials"], use), seconds(best, use)
    fastest = (f"{tuning.describe(best['options'])} was the fastest with this context, at {best['speed']:.1f} tok/s"
               + (f" and {turn:.0f} s for a typical turn" if turn else ""))
    if not trial:
        return Status(OTHERS, "warn", f"These exact settings were not tested. {fastest}.")
    if rank(trial) < CLOSE * rank(best):
        mine = seconds(trial, use)
        return Status(SLOWER, "warn", f"{fastest}; these settings reached {trial['speed']:.1f}" + (
            f" and take {mine:.0f} s." if turn and mine else "."), trial["speed"])
    return Status("✓ Tuned", "best", "The fastest that auto-tune found with this context.", trial["speed"])


def needs_tuning(counts: bool, measured: dict | None, need: int | None) -> bool:
    """Is there no usable auto-tune result for the context a model needs? `counts`: is the result not outdated?"""
    return not counts or bool(need) and need not in tuning.tested_sizes(measured)


def tuned_line(statuses: list[Status]) -> str:
    """How many models use the best settings, or "" while that is not known."""
    known = [s for s in statuses if s.tag != "muted"]
    if not known or len(known) < len(statuses):
        return ""
    good, total = sum(s.tag == "best" for s in known), len(known)
    if good < total:
        return f"{good} of {total} models are tuned" if total > 1 else "Your model is not tuned"
    return "All models are tuned" if total > 1 else "Your model is tuned"


def fastest(used: dict | None, measured: dict | None, still_counts: bool, use: str | None = None) -> dict | None:
    """Measured settings that beat the ones in use with the same context, or None."""
    if model_status(used, measured, still_counts, use).text not in FIXABLE:
        return None
    best = tuning.tested_sizes(measured, use).get(used.get("num_ctx"))
    return best and best["options"]


class App(NamedTuple):
    key: str
    name: str
    state: str     # "ok", "update", "needed", "optional" or "looking"
    version: str
    about: str
    action: str    # text of its link, "" for none


def apps(installed: dict, newest: dict) -> list[App]:
    """The programs this setup is made of. `installed`: program -> programs.Installed, `newest`: -> version."""
    pi, found = installed.get("pi"), []
    has_pi = bool(pi and pi.version)
    for key, name, about in (("ollama", "Ollama", "Runs the models"), ("python", "Python", "Runs this app"),
                             ("node", "Node.js", "Needed by Pi" if has_pi else "Comes with Pi"),
                             ("pi", "Pi", "Coding agent, optional")):
        here, new = installed.get(key), newest.get(key, "")
        if not here:
            found.append(App(key, name, "looking", "", "Looking…", ""))
        elif not here.version:
            needed = key == "ollama" or key == "node" and has_pi
            found.append(App(key, name, "needed" if needed else "optional", "Not installed", about, "Install"))
        else:
            version = "Installed" if here.version == "?" else here.version
            older = here.version != "?" and too_old(here.version, new)
            found.append(App(key, name, "update" if older else "ok", version,
                             f"{new} is available" if older else about, "Update" if older else "Manage"))
    ollama = installed.get("ollama")
    if (sys.platform.startswith("linux") and ollama and not ollama.version and sys.version_info < (3, 14)
            and not shutil.which("zstd")):
        found.append(App("zstd", "zstd", "needed", "Not installed", "Needed to install Ollama. Use your system's packages", ""))
    if os.name == "nt" and has_pi and not _find_git():
        found.append(App("git", "Git", "needed", "Not found", "Needed by Pi on Windows", "Web page"))
    return found


def _find_git() -> bool:
    usual = [os.path.join(os.environ.get(name, ""), *parts) for name, parts in (
        ("ProgramFiles", ("Git", "cmd", "git.exe")), ("LOCALAPPDATA", ("Programs", "Git", "cmd", "git.exe")))]
    return bool(shutil.which("git")) or any(os.path.isfile(path) for path in usual)


def attention(found_apps: list[App], connected: bool | None, models: int, untuned: int,
              pi_short: int) -> tuple[str, str, str]:
    """The most useful thing to do now: (text, link text, what the link does), or empty texts.

    `connected` is None while Ollama is being asked. `untuned`: models whose status is a warning.
    `pi_short`: models that get more text from Pi than Ollama reads.
    """
    missing = next((a for a in found_apps if a.state == "needed"), None)
    if missing:
        return f"{missing.name} is not installed. {missing.about}.", missing.action, f"app:{missing.key}"
    if connected is None:
        return "", "", ""
    if not connected:
        return "Ollama is not answering. Start it, then try again.", "Try again", "refresh"
    if not models:
        return "No models are installed yet.", "Set up a model…", "add"
    if pi_short:
        return (f"Pi may send {_count(pi_short, 'model')} more than Ollama reads, so the rest is lost.",
                "Fix in Pi", "pi:models")
    if untuned:
        return f"{untuned} of {models} models may not use the best settings.", "Show", "show"
    updates = [a.name for a in found_apps if a.state == "update"]
    if updates:
        return f"Updates are available: {', '.join(updates)}.", "Show", "programs"
    return "", "", ""


def _count(number: int, what: str) -> str:
    return f"{number} {what}{'' if number == 1 else 's'}"


def server_line(items: dict) -> str:
    """Ollama's server settings in a few words. `items` is what launcher.py keeps in settings_items."""
    def value(name):
        return (items.get(name) or {}).get("value")
    flash, context = value("OLLAMA_FLASH_ATTENTION"), value("OLLAMA_CONTEXT_LENGTH")
    return " · ".join((
        f"Flash attention {'default' if not flash else 'off' if flash.lower() in ('0', 'false') else 'on'}",
        f"KV cache {value('OLLAMA_KV_CACHE_TYPE') or 'default'}",
        f"Default context {f'{int(context):,}' if context and context.isdigit() else 'default'}",
        f"Parallel {value('OLLAMA_NUM_PARALLEL') or 'default'}"))


def short_list(names: list[str], most: int = 5) -> str:
    more = len(names) - most
    return ", ".join(names[:most]) + (f" and {more} more" if more > 0 else "")
