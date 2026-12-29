"""Why each setting of a model has the value it has, or should have, and how sure that is. No window code."""
from __future__ import annotations

from typing import NamedTuple

from . import pi_context, tuning
from .ollama_client import _parameters, DRAFT
from .uses import ranking, seconds, timed, USES

MEASURED, ESTIMATE, GIVEN = "Measured", "Estimate", "From the model"
BASES = {MEASURED: "timed on this computer by auto-tune",
         ESTIMATE: "a rule of thumb for this hardware, not timed yet",
         GIVEN: "came with the model; this app leaves it alone"}
WHOLE = 99.5  # % on the GPU that counts as all of it

# Settings that change the answers, and what they do.
GIVEN_SETTINGS = {
    "temperature": "How much answers vary. Lower is steadier, higher more creative.",
    "top_k": "Picks each next word from this many likely ones. Lower is more careful.",
    "top_p": "Leaves out unlikely words. Lower is more focused, 1 leaves none out.",
    "min_p": "Leaves out words that are much less likely than the best one. 0 is off.",
    "repeat_penalty": "Holds back words that were just used. 1 is off.",
    "presence_penalty": "Pushes towards words not used yet, against going round in circles. 0 is off.",
    "frequency_penalty": "Holds back words the more often they were used. 0 is off.",
}


class Reason(NamedTuple):
    key: str
    label: str
    use: str    # the value in use
    best: str   # the recommended one, "" if there is none
    basis: str  # MEASURED, ESTIMATE, GIVEN or ""
    why: str
    note: str = ""  # what to watch out for


def value_text(key: str, value) -> str:
    if value is None:
        return "not known" if key == "num_ctx" else "as it is" if key == DRAFT else "Ollama decides"
    if key == DRAFT and not value:
        return "off"
    return "all" if key == "num_gpu" and value >= 99 else f"{value:,}"


def _named(key: str, trial: dict) -> str:
    """What one test tried, as part of a sentence."""
    value = trial["options"].get(key)
    if key == "num_ctx":
        return f"{value:,}" if value else "Ollama's own size"
    if value is None:
        return "Ollama's own choice"
    if key == "num_gpu":
        return "all on the GPU" if value >= 99 else f"{value} layers" if value else "CPU only"
    if key == DRAFT:
        return f"{value} ahead" if value else "none"
    return f"{value} thread{'' if value == 1 else 's'}"


def _rest(key: str, options: dict) -> tuple:
    return tuple(sorted((k, v) for k, v in options.items() if k != key))


def compared(key: str, options: dict, trials: list[dict], use: str | None = None) -> list[dict]:
    """Tests that differ only in this setting, one of them with the value in `options`; the largest such group.

    Anything else would compare apples with oranges: the speed may come from another setting.
    """
    groups: dict[tuple, dict] = {}
    rank = ranking(trials, use)
    for t in trials:
        same = groups.setdefault(_rest(key, t["options"]), {})
        value = t["options"].get(key)
        if value not in same or rank(t) > rank(same[value]):
            same[value] = t
    found = [(len(same), rest == _rest(key, options), list(same.values()))
             for rest, same in groups.items() if (same.get(options.get(key)) or {}).get("speed")]
    best = max(found, key=lambda g: g[:2], default=None)
    return best[2] if best and best[0] > 1 else []


def _failure(trial: dict) -> str:
    return "ran out of memory" if "memory" in (trial["error"] or "").lower() else "failed"


def _comparison(key: str, options: dict, group: list[dict], use: str | None = None) -> str:
    """The speeds of a group of tests in words, as the time of a typical turn if that is known."""
    rank, by_time = ranking(group, use), timed(group, use)

    def number(trial: dict, unit: bool = False) -> str:
        return (f"{seconds(trial, use):.1f} s" + (" a turn" if unit else "") if by_time
                else f"{trial['speed']:.1f}" + (" tok/s" if unit else ""))
    mine = next(t for t in group if t["options"].get(key) == options.get(key))
    others = sorted((t for t in group if t is not mine), key=lambda t: -rank(t))
    top, speed = max(map(rank, group)), rank(mine)
    place = ("the fastest" if speed >= top else "as fast as the best, within 3%" if speed >= tuning.CLOSE * top
             else "slower than the best")
    name = _named(key, mine)
    rest = ", ".join(f"{_named(key, t)} {number(t)}" if t["speed"] else f"{_named(key, t)} {_failure(t)}"
                     for t in others)
    text = f"{name[0].upper()}{name[1:]}: {number(mine, True)}, {place}. Others: {rest}."
    if speed < tuning.CLOSE * top and _rest(key, mine["options"]) != _rest(key, options):
        text += " The faster one was not timed together with the other recommended settings."
    return text


def _where(options: dict, trials: list[dict]) -> float | None:
    """Share of the model on the GPU in the test with these settings."""
    return next((t["gpu_percent"] for t in trials if t["options"] == options), None)


def _why_context(options, used, trials, limit, usage, in_pi, use=None, tuned=False) -> tuple[str, str]:
    """(the reason, what to watch out for)"""
    size, now = options.get("num_ctx") or 0, used.get("num_ctx")
    why, notes = [], []
    group, rank = compared("num_ctx", options, trials, use), ranking(trials, use)
    if group:
        why.append(_comparison("num_ctx", options, group, use))
        mine = next(t for t in group if t["options"].get("num_ctx") == size)
        timed = [t for t in group if t["speed"] and t["options"].get("num_ctx")]
        less = [t for t in timed if t["options"]["num_ctx"] < size]
        more = min((t for t in timed if t["options"]["num_ctx"] > size and rank(t) < tuning.CLOSE * rank(mine)),
                   key=lambda t: t["options"]["num_ctx"], default=None)
        if less and rank(mine) >= tuning.CLOSE * max(map(rank, less)):
            why.append("So the extra room costs no speed with short texts.")
        if more and None not in (more["gpu_percent"], mine["gpu_percent"]) and (
                more["gpu_percent"] < mine["gpu_percent"] - 2):
            why.append(f"At {more['options']['num_ctx']:,} only {more['gpu_percent']:.0f}% of the model was on the "
                       f"GPU, instead of {mine['gpu_percent']:.0f}%.")
    elif trials:
        why.append("Other sizes were not timed with the rest of these settings.")
    elif use:
        name = USES[use].name
        why.append(f"{'What it has now, enough' if now == size else 'Enough'} for {name[0].lower()}{name[1:]}." +
                   (" Auto-tune has not tried this size yet." if tuned else ""))
    else:
        why.append("A starting size that usually leaves enough memory for the model itself.")
    if now and now > size and now not in tuning.tested_sizes({"trials": trials}):
        notes.append(f"The {now:,} in use has no usable timing, so this is no advice to change it: auto-tune with {now:,} first.")
    if in_pi and usage:
        need = min(pi_context.smallest(usage), limit or 1 << 40)
        (notes if size < need else why).append(f"Your Pi needs {need:,} or more.")
    return " ".join(why), " ".join(notes)


def _why_gpu(options, trials, size_bytes, hw, use=None) -> str:
    group = compared("num_gpu", options, trials, use)
    if group:
        return _comparison("num_gpu", options, group, use)
    if not hw.vram_bytes:
        return "No NVIDIA GPU was found, so the model runs on the CPU."
    if trials:
        return "Other numbers of layers were not timed."
    layers, sizes = options.get("num_gpu"), f"{size_bytes / 1e9:.1f} GB model, {hw.vram_bytes / 2**30:.0f} GB GPU"
    if layers == 0:
        return "The model ran out of GPU memory before. Without the GPU it should load, but slowly."
    if layers:
        return f"All of it should fit ({sizes}), and the GPU is much faster than the CPU."
    if size_bytes < hw.vram_bytes and not tuning.fits_whole(size_bytes, options.get("num_ctx") or 8192, hw):
        return f"May not fit whole next to this much context ({sizes}), so Ollama puts on what fits."
    if size_bytes < hw.vram_bytes:
        return "Layers set by hand ran out of GPU memory before, so Ollama puts on what fits."
    return f"Too big to fit whole ({sizes}), so Ollama puts on what fits and the CPU does the rest."


def _why_threads(options, trials, hw, use=None, before=None) -> str:
    on_gpu = _where(options, trials)
    if on_gpu is not None and on_gpu >= WHOLE:
        return "The whole model was on the GPU, so the CPU had hardly anything to do."
    group, rank = compared("num_thread", options, trials, use), ranking(trials, use)
    if group:
        text = _comparison("num_thread", options, group, use)
        mine, own = (next((rank(t) for t in group if t["options"].get("num_thread") == value), None)
                     for value in (options.get("num_thread"), None))
        gain = 100 * (mine / own - 1) if mine and own else 0
        return text + (f" That is {gain:.0f}% faster than leaving it to Ollama." if gain >= 3 else "")
    if trials:
        return "Other numbers of threads were not timed."
    if options.get("num_thread") and (before or {}).get("num_thread") == options["num_thread"]:
        return "The best that auto-tune found with another context size. Not timed with this one yet."
    if options.get("num_thread"):
        return (f"The {hw.fast_cores} main cores, minus two for other programs. Often fastest, but only a test can tell."
                if hw.fast_cores > 3 else "One for each main core.")
    return "The model should fit on the GPU, so the CPU has hardly anything to do."


def _why_draft(options, trials, use=None) -> str:
    group = compared(DRAFT, options, trials, use)
    if group:
        return _comparison(DRAFT, options, group, use) + " How much it helps depends on the text: code is easier to guess."
    if trials:
        return "Other numbers were not timed with these settings. Auto-tune tries them."
    return "Came with the model. Auto-tune finds out whether it helps on this computer."


def reasons(used: dict | None, rec: tuning.Recommendation, measured: dict | None, hw: tuning.Hardware,
            size_bytes: int = 0, limit: int | None = None, usage=None, in_pi: bool = False,
            use: str | None = None) -> list[Reason]:
    """The reason for each setting this app changes. `measured` counts only if `rec` comes from it.

    `usage` is a pi_context.Usage, `in_pi`: does Pi have this model? `limit`: the most context it allows.
    `use`: a key of USES.
    """
    used, options = used or {}, rec.options
    trials = measured["trials"] if measured and rec.speed else []
    before = measured["options"] if measured and rec.counts else None
    texts = {} if not options else {
        "num_ctx": _why_context(options, used, trials, limit, usage, in_pi, use, rec.counts),
        "num_gpu": (_why_gpu(options, trials, size_bytes, hw, use), ""),
        "num_thread": (_why_threads(options, trials, hw, use, before), ""),
        DRAFT: (_why_draft(options, trials, use), "")}
    return [Reason(key, label, value_text(key, used.get(key)), value_text(key, options.get(key)) if options else "",
                   (MEASURED if trials else ESTIMATE) if options else "", *texts.get(key, ("", "")))
            for key, label, *_ in tuning.OPTIONS
            if key != DRAFT or used.get(DRAFT) is not None]  # few models have it


def given(shown: dict | None) -> list[Reason]:
    """The settings a model came with that change its answers."""
    found = {p[0]: p[1].strip() for p in _parameters(shown or {}) if len(p) == 2}
    return [Reason(key, key, found[key], "", GIVEN, about) for key, about in GIVEN_SETTINGS.items() if key in found]


def tests(measured: dict | None, used: dict | None, options: dict, use: str | None = None) -> list[dict]:
    """Rows about everything auto-tune timed, best first."""
    rows, trials = [], (measured or {}).get("trials") or []
    rank = ranking(trials, use)
    for t in sorted(trials, key=lambda t: -rank(t)):
        notes = [text for text, on in (("in use", t["options"] == used), ("recommended", t["options"] == options)) if on]
        if t.get("runs", 1) > 1:
            notes.append(f"average of {t['runs']}")
        rows.append({"settings": tuning.describe(t["options"]), "speed": t["speed"],
                     "read": t.get("read_speed"), "turn": seconds(t, use), "gpu": t["gpu_percent"], "note": ", ".join(notes) or ("" if t["speed"] else _failure(t)),
                     "best": t["options"] == options})
    return rows
