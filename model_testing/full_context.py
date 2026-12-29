"""Fill a model's context almost to the end, to see whether it stays stable, quick enough and accurate."""
from __future__ import annotations

import json
import random
import re
from datetime import datetime

from . import tuning
from .metrics import fmt_duration, gpu_percent
from .ollama_client import (
    DRAFT,    built_in, Cancelled, context_of, draft_of, generate, let_ollama_decide, loaded_model, ModelInfo, OllamaError,
    show_model)
from .questions import log_lines

REPLY = 300         # tokens kept free for the reply
THINK = 1000        # the same for models that may think first, even when told not to
FILL = 0.95         # part of the rest to fill; the count of tokens is an estimate until it is sent
SAMPLE = 60         # log lines sent first, to learn how many tokens a line takes
AROUND = 110        # about how many tokens the prompt has besides those lines
TIMEOUT = 1800.0    # a full context can take many minutes to read on a CPU
SLOW_SECONDS = 60
LOW_RAM = 1.5e9
LOW_VRAM = 200 * 2**20
SMALLEST = 3000     # the sample itself takes about 1,500 tokens
PLACES = ("beginning", "middle", "end")


def build_prompt(lines: int, seed: int | None = None) -> tuple[str, dict[str, str]]:
    """(a log of about this many lines, {place in the text: code hidden there})."""
    rng = random.Random(seed)
    text = log_lines(rng, lines, first=10001)  # numbers of one length, so all lines take as many tokens
    codes = dict(zip(PLACES, map(str, rng.sample(range(10000, 100000), len(PLACES)))))
    doors = ("archive", "garage", "cellar")
    # From the end, so that the earlier places stay where they are.
    for place, door, at in reversed(list(zip(PLACES, doors, (2, lines // 2, max(3, lines - 3))))):
        text.insert(at, f"IMPORTANT NOTE: the code of the {door} is {codes[place]}.")
    return ("Read this maintenance log.\n\n" + "\n".join(text) + "\n\nThree lines above start with IMPORTANT "
            "NOTE. What are the codes of the archive, the garage and the cellar? Write the three codes first, then "
            "describe in about 50 words what this log is about."), codes


def stored_settings(shown: dict) -> dict:
    """The settings programs such as Pi get, because they are stored in the model."""
    found = {"num_ctx": context_of(shown), **{key: built_in(shown, key) for key in ("num_gpu", "num_thread")},
             DRAFT: draft_of(shown)}
    return {key: value for key, value in found.items() if value is not None}


def run(host: str, model: ModelInfo, options: dict | None, on_status=None, should_stop=None) -> dict:
    """Test a model with these settings, or with those stored in it if None.

    Raises Cancelled if stopped. Everything else that goes wrong is part of the result.
    """
    say, stop = on_status or (lambda _text: None), should_stop or (lambda: False)
    used = stored_settings(show_model(host, model.name)) if options is None else dict(options)
    sent = {} if options is None else let_ollama_decide(host, model.name, used)
    result = {"options": used, "when": tuning._now(), "size_bytes": model.size_bytes, "error": None,
              "context": used.get("num_ctx"), "filled": None, "found": [], "cut_off": False, "read_seconds": None,
              "read_speed": None, "reply_speed": None, "gpu_percent": None, "ram_free": None, "gpu_free": None}
    lowest = [tuning.free_ram() or None]

    def poll() -> bool:
        free = tuning.free_ram()
        if free and lowest[0]:
            lowest[0] = min(lowest[0], free)
        return stop()

    def ask(prompt, length):
        return generate(host, model.name, prompt, timeout=TIMEOUT, should_stop=poll,
                        options={**sent, "temperature": 0, "num_predict": length})
    try:
        say("loading")
        sample = ask(build_prompt(SAMPLE)[0], 1)
        memory = loaded_model(host, model.name, model.size_bytes) or {}
        context = memory.get("context_length") or used.get("num_ctx") or 0
        if not (context and sample.prompt_eval_count):
            raise OllamaError("Ollama does not tell how much context the model has")
        result.update(context=context, gpu_percent=gpu_percent(memory))
        if context < SMALLEST:
            raise OllamaError(f"a context of {context:,} is too small for this test")
        reply = min(THINK if "thinking" in model.capabilities else REPLY, context // 4)
        target = int((context - reply) * FILL)
        lines = int(target * SAMPLE / max(SAMPLE, sample.prompt_eval_count - AROUND))
        speed = sample.prompt_eval_tokens_per_sec
        say(f"reading {target:,} tokens" + (f", about {fmt_duration(target / speed)}" if speed else ""))
        prompt, codes = build_prompt(lines)
        full = ask(prompt, reply)
        said = full.thinking + full.text  # a fact it mentions while thinking was not cut off either
        result.update(
            filled=full.prompt_eval_count, found=[place for place in PLACES if codes[place] in said],
            cut_off=full.done_reason == "length",
            read_seconds=full.prompt_eval_duration_ms / 1000, read_speed=full.prompt_eval_tokens_per_sec,
            reply_speed=full.eval_tokens_per_sec, gpu_free=tuning.free_vram())
    except Cancelled:
        raise
    except (OllamaError, ValueError) as e:
        inner = re.search(r'"error"\s*:\s*"(.*)"\s*\}', str(e), re.S)  # Ollama's own words, if it said any
        result["error"] = (inner.group(1).replace("\\n", " ") if inner else str(e)).rstrip(".")
    result["ram_free"] = lowest[0]
    return result


def _gpu_full(result: dict) -> bool:
    """Is there no room to spare with GPU layers set by hand? Ollama keeps some free by itself."""
    return bool(result["options"].get("num_gpu") and result["gpu_free"] is not None
                and result["gpu_free"] < LOW_VRAM)


def verdict(result: dict) -> tuple[str, str]:
    """(short text, "best", "warn" or "error") for a result."""
    error, context = result["error"], result["context"]
    size = f"{context:,}" if context else "this size"
    if error:
        return ("Out of memory" if "memory" in error.lower() else "Failed") + f" at {size}", "error"
    wanted = result["options"].get("num_ctx")
    if wanted and context < wanted:
        return f"Ollama gave only {size}", "warn"
    if result["filled"] < 0.8 * context:
        return f"Only {result['filled']:,} of {size} was read", "warn"
    if len(result["found"]) < len(PLACES):
        return f"Stable at {size}, but " + (
            "never got to the answer" if result["cut_off"] else "missed facts"), "warn"
    if result["ram_free"] and result["ram_free"] < LOW_RAM:
        return f"Works at {size}, but memory is nearly full", "warn"
    if _gpu_full(result):
        return f"Works at {size}, but the GPU is nearly full", "warn"
    if result["read_seconds"] > SLOW_SECONDS:
        return f"Works at {size}, but slow to read", "warn"
    return f"Passed at {size}", "best"


def explain(result: dict) -> str:
    """What a result means, in a few sentences."""
    if result["error"]:
        text = f"The test failed: {result['error']}."
        return text + (" Choose less context, fewer GPU layers, or close other programs."
                       if "memory" in result["error"].lower() else "")
    parts = [f"Filled {result['filled']:,} of {result['context']:,} tokens without a crash.",
             f"Reading all of it took {fmt_duration(result['read_seconds'])}; follow-up messages are usually "
             "much quicker, because Ollama remembers what it has read."]
    if result["reply_speed"]:
        parts.append(f"With the context full it writes {result['reply_speed']:.1f} tok/s.")
    missed = [place for place in PLACES if place not in result["found"]]
    if not missed:
        parts.append("It found the facts hidden at the beginning, middle and end, so nothing was cut off.")
    elif result["cut_off"]:
        parts.append("Its reply was cut off before it gave all the answers, so whether it remembers everything is not known.")
    else:
        parts.append(f"It did not repeat the code hidden at the {' and '.join(missed)} of the text, so don't rely on "
                     "it to remember everything at this size.")
    free = [f"{result[key] / 1e9:.1f} GB of {name}" for key, name in (
        ("ram_free", "memory"), ("gpu_free", "GPU memory")) if result[key] is not None]
    if free:
        parts.append(f"Free during the test: {' and '.join(free)}.")
        if result["ram_free"] and result["ram_free"] < LOW_RAM:
            parts.append("That is little: opening other programs could slow everything down or crash it.")
    if _gpu_full(result):
        parts.append("Hardly any GPU memory is left, so another program that uses the GPU could crash it. Fewer GPU "
                     "layers, or leaving them to Ollama, is safer but slower.")
    return " ".join(parts)


# ---- several sizes of one model ----

def options_at(size: int, own: dict | None, measured: dict | None, hw: tuning.Hardware) -> dict:
    """The settings to test a context size with: the best known ones, leaving the rest to Ollama."""
    found = tuning.options_for(size, own, measured, hw)
    return {key: value for key, value in found.items() if value is not None}


def sizes_between(first: int | None, last: int | None, limit: int | None = None) -> list[int]:
    """Both ends of a range and the common sizes between them, up to what the model supports."""
    if not first or not last:
        raise ValueError("Choose or type the smallest and largest context size to test.")
    limit = limit or max(first, last)
    first, last = sorted(min(size, limit) for size in (first, last))
    if first < SMALLEST:
        raise ValueError(f"This test needs a context of at least {SMALLEST:,}.")
    return sorted({first, last, *(size for size in tuning.CONTEXTS if first < size < last)})


def works(result: dict) -> bool:
    """Did the model get the whole context and remember all of it? It may still be slow or short of memory."""
    return bool(not result["error"] and result["context"] >= (result["options"].get("num_ctx") or 0)
                and result["filled"] >= 0.8 * result["context"] and len(result["found"]) == len(PLACES))


def run_sizes(host: str, model: ModelInfo, jobs: list[dict], on_result, on_status=None, should_stop=None,
              skip_after_failure: bool = True) -> None:
    """Test a model with each of these settings, smallest context first, and hand over each result at once.

    More context than one that crashed, or that Ollama would not give, only takes time.
    """
    for options in sorted(jobs, key=lambda o: o["num_ctx"]):
        size = options["num_ctx"]
        if should_stop and should_stop():
            return
        try:
            result = run(host, model, options, should_stop=should_stop,
                         on_status=lambda text, size=size: on_status and on_status(size, text))
        except Cancelled:
            return
        on_result(result)
        if skip_after_failure and (result["error"] or result["context"] < size):
            return


def by_size(saved: dict, model: ModelInfo) -> dict[int, dict]:
    """The newest result of each context size, whatever the other settings were."""
    return {r["options"]["num_ctx"]: r for r in sorted(saved.get(model.name, ()), key=lambda r: r["when"])
            if r["options"].get("num_ctx") and abs(r["size_bytes"] - model.size_bytes) <= 1e6}


def largest(results: dict[int, dict]) -> tuple[int | None, int | None]:
    """(largest size that passed, largest that works even if with a warning)."""
    return (max((size for size, r in results.items() if verdict(r)[1] == "best"), default=None),
            max((size for size, r in results.items() if works(r)), default=None))


def conclude(results: dict[int, dict]) -> str:
    """What all results of a model together say about its largest context."""
    if not results:
        return "No sizes tested yet."
    passed, usable = largest(results)
    if not usable:
        return "None of the tested sizes worked. Try smaller ones."
    parts = [f"Largest that passed: {passed:,}." if passed else "No size passed without a warning."]
    if usable != passed:
        parts.append(f"{verdict(results[usable])[0]}.")
    above = min((size for size in results if size > usable), default=None)
    if above:
        parts.append(f"{verdict(results[above])[0]}.")
    else:
        parts.append("Nothing larger was tested.")
    below = [f"{size:,}" for size in sorted(results) if size < usable and not works(results[size])]
    if below:
        parts.append(f"It had trouble at {' and '.join(below)}, so test again to be sure.")
    return " ".join(parts)


# ---- saved results ----

def find(saved: dict, model: ModelInfo, options: dict) -> dict | None:
    """The result for exactly these settings, unless the model was replaced since."""
    return next((r for r in saved.get(model.name, ()) if r["options"] == options
                 and abs(r["size_bytes"] - model.size_bytes) <= 1e6), None)


def add(saved: dict, name: str, result: dict) -> None:
    """Keep a result, instead of an older one with the same settings."""
    saved[name] = [r for r in saved.get(name, ()) if r["options"] != result["options"]] + [result]


def load(path: str) -> dict[str, list[dict]]:
    """Saved results by model. Unreadable ones are left out; they can be tested again."""
    try:
        with open(path, encoding="utf-8") as f:
            items = list(json.load(f).items())
    except (OSError, ValueError, AttributeError):
        return {}
    found: dict[str, list[dict]] = {}
    for name, results in items:
        for r in results if isinstance(results, list) else ():
            try:
                datetime.strptime(r["when"], "%Y%m%dT%H%M%SZ")
                verdict(r), explain(r), r["options"].get("num_ctx"), r["size_bytes"] + 0
                found.setdefault(name, []).append(r)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
    return found


def save(path: str, saved: dict) -> None:
    tuning._write_json(path, dict(sorted(saved.items())))
