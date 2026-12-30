"""Applies settings to installed models, for Ollama and Pi together, and undoes it.

A model's settings are stored in the model itself, so every program gets them. Each change is kept
with what was there before.
"""
from __future__ import annotations

import contextlib
import json

from . import pi, pi_context, tuning
from .full_context import stored_settings
from .ollama_client import DRAFT, OllamaError, show_model, store_options

KEYS = tuple(option[0] for option in tuning.OPTIONS)
KEEP = 100  # changes to remember


def full(options: dict | None) -> dict:
    """All settings, None for what Ollama decides."""
    return {key: (options or {}).get(key) for key in KEYS}


def _still(stored: dict, used: dict) -> bool:
    """Does a model still have the settings of a change? Changes from older versions don't mention draft tokens."""
    return all(used[key] == value for key, value in stored.items() if key != DRAFT or value is not None)


def load(path: str) -> list[dict]:
    """Earlier changes, oldest first. Unreadable ones are left out; they can't be undone then."""
    try:
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return []
    found = []
    for c in saved if isinstance(saved, list) else ():
        try:
            pi_part = c.get("pi")
            found.append({**{key: str(c[key]) for key in ("host", "model", "when", "batch")},
                          **{key: full(tuning.clean(c[key])) for key in ("before", "after")},
                          "pi": {key: pi_part[key] for key in ("before", "after")} if pi_part else None})
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return found


def save(path: str, changes: list[dict]) -> None:
    tuning._write_json(path, changes[-KEEP:])


def last(changes: list[dict], host: str, name: str, used: dict | None) -> dict | None:
    """The change that Undo would take back.

    None if the model has other settings by now: it was changed elsewhere or installed again, so the
    settings from before no longer belong to it.
    """
    change = next((c for c in reversed(changes) if (c["host"], c["model"]) == (host, name)), None)
    return change if change and used and _still(change["after"], full(used)) else None


def room_in_pi(context: int | None, usage) -> tuple[int | None, str]:
    """(tokens left for the chat, a warning or "") for a model in Pi. `usage` is a pi_context.Usage or None."""
    if not usage or not context:
        return None, ""
    room = context - usage.total
    return room, ("Too small for your Pi" if room <= 0 else f"Only {room:,} left for the chat in Pi"
                  if room < pi_context.ROOM else "")


def apply(host: str, jobs: list[tuple], usage, in_pi, keep, progress=None, stopped=None) -> list[dict]:
    """Store settings in models: jobs are (ModelInfo, options). Returns the changes made.

    Options left out are for Ollama to decide, except the context and draft tokens, which then stay as they are. Models named
    in `in_pi` get the same context in Pi. keep(change) is called when a change is made, and again once Pi
    has it too, so that a problem halfway can still be undone. Raises PiError.
    """
    made, batch = [], tuning._now()
    for model, options in jobs:
        if stopped and stopped():
            raise pi.PiStopped()
        name = model.name
        if progress:
            progress(f"Storing the settings of {name} in Ollama…")
        try:
            before = full(stored_settings(show_model(host, name)))
            after = full(options)
            after["num_ctx"] = after["num_ctx"] or before["num_ctx"]
            after[DRAFT] = before[DRAFT] if after[DRAFT] is None or before[DRAFT] is None else after[DRAFT]
            if after["num_ctx"] and model.context_length:
                after["num_ctx"] = min(after["num_ctx"], model.context_length)
            store_options(host, name, after)
        except (OllamaError, ValueError, TypeError) as e:
            raise pi.PiError(_so_far(made) + f"The settings of {name} were not changed. {e}") from e
        change = {"host": host, "model": name, "when": tuning._now(), "batch": batch, "before": before,
                  "after": after, "pi": None}
        if after != before:
            keep(change)
        if name in in_pi and after["num_ctx"]:
            try:
                was = pi.context_state(host, name)
                pi.add_models(host, [model], {name: after["num_ctx"]})
                pi.set_budgets(pi.ollama_models(host)[0], {name: pi_context.budget(after["num_ctx"], usage)})
                now = pi.context_state(host, name)
            except pi.PiError as e:
                raise pi.PiError(f"{_so_far(made)}Ollama has the new settings of {name}, but Pi could not be changed. {e}") from e
            if now != was:
                change["pi"] = {"before": was, "after": now}
                keep(change)
        if after != before or change["pi"]:
            made.append(change)
    return made


def _so_far(made: list[dict]) -> str:
    return f"Changed {', '.join(c['model'] for c in made)}. " if made else ""


def undo(change: dict) -> None:
    """Put back the settings from before a change. Pi's part is left alone if it was changed since.

    Pi goes first: if one of the two fails, neither is changed, so that Undo can be used again.
    """
    host, name, before, part, pi_changed = change["host"], change["model"], change["before"], change["pi"], False
    try:
        # Checked again here: the model may have changed while the window was open.
        if not _still(change["after"], full(stored_settings(show_model(host, name)))):
            raise pi.PiError(f"{name} was changed by something else since, so nothing was undone.")
        if part and pi.context_state(host, name) == part["after"]:
            pi_changed = True
            # A model that this change added to Pi stays there, but must not send more than Ollama reads.
            pi.restore_context(host, name, part["before"] or {"contextWindow": before["num_ctx"], "compaction": None})
        store_options(host, name, before)
    except (OllamaError, pi.PiError, ValueError, TypeError) as e:
        if pi_changed:
            with contextlib.suppress(pi.PiError):
                pi.restore_context(host, name, part["after"])
        if isinstance(e, pi.PiError):
            raise
        raise pi.PiError(f"The settings of {name} could not be put back. {e}") from e
