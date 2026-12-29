"""Thinking before the answer: what a model offers, whether it pays off here, and what suits a use. No window code.

Ollama stores no thinking level in a model: each program asks for one. This app can set it for Pi (see pi.py).
"""
from __future__ import annotations

import json
from datetime import datetime

from . import tuning
from .ollama_client import generate, let_ollama_decide, ModelInfo, OllamaError
from .questions import SMARTNESS_TESTS
from .runner import _answer

QUESTIONS = [t for t in SMARTNESS_TESTS if t["category"] == "reasoning"
             or t["id"] in ("python_sum", "python_slice", "recursion")]
MOST = 3000   # tokens for thinking and answer together
NEAR = 1      # as many wrong answers more than the best still count as equal: a matter of luck


def levels(shown: dict | None) -> list:
    """The levels a model can be asked for, such as [False, True] or ["low", "medium", "high"]. Empty if there is no choice."""
    about = (shown or {}).get("thinking")
    values = about.get("values") if isinstance(about, dict) else None
    values = [v for v in values if isinstance(v, (bool, str))] if isinstance(values, list) else []
    return values if len(values) > 1 else []


def usual(shown: dict | None):
    """The level Ollama uses if a program asks for none."""
    about = (shown or {}).get("thinking")
    return about.get("default") if isinstance(about, dict) else None


def label(value) -> str:
    return "Off" if value is False else "On" if value is True else str(value).capitalize()


def compare(host: str, model: ModelInfo, options: dict | None, values: list, on_step=None, should_stop=None) -> dict:
    """Ask the same questions with each level. Raises Cancelled if stopped, OllamaError if nothing worked.

    on_step(value, number of questions done, results so far) reports progress.
    """
    sent = {**let_ollama_decide(host, model.name, dict(options or {})), "seed": 1}
    room = (options or {}).get("num_ctx") or 4096
    found, worked = [], False
    for value in values:
        row = {"level": value, "right": 0, "asked": 0, "seconds": 0.0, "tokens": 0, "cut": 0, "wrong": []}
        found.append(row)
        for test in QUESTIONS:
            if on_step:
                on_step(value, row["asked"], found)
            try:
                reply = generate(host, model.name, test["prompt"], timeout=300, think=value, should_stop=should_stop,
                                 options={**sent, "num_predict": min(MOST, room - 500)})
            except OllamaError as e:
                if not worked:  # the first question already failed
                    raise
                row["wrong"].append(f"{test['id']}: {e}")
                row["asked"] += 1
                continue
            worked = True
            passed, reason = test["check"](_answer(reply.text))
            row["asked"] += 1
            row["right"] += passed
            row["cut"] += reply.done_reason == "length"
            row["seconds"] += (reply.prompt_eval_duration_ms + reply.eval_duration_ms) / 1000  # loading doesn't count
            row["tokens"] += reply.eval_count
            if not passed:
                row["wrong"].append(f"{test['id']}: {reason}")
    if on_step:
        on_step(None, 0, found)
    return {"levels": found, "when": tuning._now(), "size_bytes": model.size_bytes}


def advise(values: list, use: str, result: dict | None = None, speed: float | None = None) -> tuple:
    """(the level that suits a use, why, was it measured?). `speed`: tokens per second, if known."""
    if not values:
        return None, "", False
    rows = [r for r in (result or {}).get("levels", ()) if r["level"] in values and r["asked"]]
    if len(rows) > 1:
        most = max(r["right"] for r in rows)
        good = [r for r in rows if r["right"] >= most - (0 if use == "best" else NEAR)]
        best = min(good, key=lambda r: r["seconds"])
        told = "; ".join(f"{label(r['level'])}: {r['right']} of {r['asked']} right, {r['seconds'] / r['asked']:.0f} s an answer"
                         for r in rows)
        return best["level"], f"{told}. " + (
            "The most right answers" if use == "best" else
            "The quickest of those with about as many right answers") + " counts for this use.", True
    if use == "best":
        return values[-1], "Thinking first usually gives better answers to hard questions, and takes longer.", False
    wait = f", about {500 / speed:.0f} s here" if speed else ""
    return values[0], (f"Thinking often writes 500 tokens or more before the answer starts{wait}. Turn it up for hard questions, or "
                       "compare to see if it pays off."), False


def load(path: str) -> dict[str, dict]:
    """Saved comparisons by model. Unreadable ones are left out; they can be made again."""
    try:
        with open(path, encoding="utf-8") as f:
            items = list(json.load(f).items())
    except (OSError, ValueError, AttributeError):
        return {}
    found = {}
    for name, r in items:
        try:
            datetime.strptime(r["when"], "%Y%m%dT%H%M%SZ")
            found[name] = {"when": r["when"], "size_bytes": int(r["size_bytes"]), "levels": [{
                "level": row["level"], "wrong": [str(w) for w in row["wrong"]], "seconds": float(row["seconds"]),
                **{k: int(row[k]) for k in ("right", "asked", "tokens", "cut")}} for row in r["levels"]]}
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return found


def save(path: str, results: dict[str, dict]) -> None:
    tuning._write_json(path, results)


def find(results: dict, model: ModelInfo) -> dict | None:
    """The comparison of this model, unless the model was replaced since."""
    found = results.get(model.name)
    return found if found and abs(found["size_bytes"] - model.size_bytes) <= 1e6 else None
