"""Find the fastest settings for one model by trying them."""
from __future__ import annotations

from .metrics import aggregate_model, gpu_percent
from .ollama_client import block_count, ModelInfo, OllamaError
from .runner import run_model
from .tuning import Hardware

PROMPTS = {"medium", "code"}  # long enough replies to time reliably
RUNS = 2
CLOSE = 0.97  # within 3% counts as equally fast


def _key(options: dict) -> tuple:
    return tuple(sorted(options.items()))


def autotune(host: str, model: ModelInfo, hw: Hardware, context: int, current: dict | None = None,
             timeout: float = 180.0, on_start=None, on_trial=None, should_stop=None) -> dict:
    """Try GPU, thread and context settings one group at a time, keeping the best so far.

    Returns {"trials": [...], "best": trial or None}. Nothing is saved. Raises Cancelled
    if stopped. `on_start(options, why)` and `on_trial(trial)` report progress.
    """
    limit = model.context_length or 1048576
    context = min(context, limit)
    trials: dict[tuple, dict] = {}

    def attempt(options: dict, why: str) -> dict:
        options = {k: v for k, v in options.items() if v is not None}
        if _key(options) in trials:
            return trials[_key(options)]
        if on_start:
            on_start(options, why)
        result = run_model(host, model, runs=RUNS, timeout=timeout, prompt_filter=PROMPTS,
                           tuning=options, should_stop=should_stop)
        error = result["error"] or next((p["error"] for p in result["prompts"] if p["error"]), None)
        summary = aggregate_model(result)
        trial = {"options": options, "why": why, "error": error,
                 "speed": None if error else summary["overall_median_tokens_per_sec"],
                 "gpu_percent": gpu_percent(result["memory"])}
        trials[_key(options)] = trial
        if on_trial:
            on_trial(trial)
        return trial

    def best(among=None) -> dict | None:
        worked = [t for t in (among or trials.values()) if t["speed"]]
        return max(worked, key=lambda t: t["speed"], default=None)

    if current:
        attempt(current, "Your current settings")

    # 1. Where the model runs.
    base = {"num_ctx": context}
    placed = [attempt(base, "Ollama decides")]
    if hw.vram_bytes:
        if model.size_bytes < hw.vram_bytes:
            placed.append(attempt({**base, "num_gpu": 99}, "All on the GPU"))
        share = placed[0]["gpu_percent"]
        if share and share < 99.5:
            try:
                layers = block_count(host, model.name)
            except (OllamaError, ValueError):
                layers = None
            if layers:
                more = round(layers * share / 100) + max(1, round(layers * 0.08))
                if more < layers:
                    placed.append(attempt({**base, "num_gpu": more}, "More on the GPU"))
        if (share or 0) < 99.5:
            placed.append(attempt({**base, "num_gpu": 0}, "CPU only"))
    winner = best(placed)
    if not winner:
        return {"trials": list(trials.values()), "best": best()}

    # 2. CPU threads, which only matter if part of the model is on the CPU.
    if (winner["gpu_percent"] or 0) < 99.5 and hw.fast_cores:
        group = [winner]
        for threads in dict.fromkeys(max(1, hw.fast_cores - n) for n in (0, 2, 4)):
            group.append(attempt({**winner["options"], "num_thread": threads},
                                 f"{threads} CPU threads"))
        winner = best(group)

    # 3. Twice the context, if that costs nothing.
    if context * 2 <= limit:
        larger = attempt({**winner["options"], "num_ctx": context * 2}, "Twice the context")
        if larger["speed"] and larger["speed"] >= CLOSE * winner["speed"]:
            winner = larger

    # Never give up context the user asked for, and don't change settings for nothing.
    mine = trials.get(_key(current)) if current else None
    if (mine and mine["speed"] and mine["speed"] >= CLOSE * winner["speed"]
            and current.get("num_ctx", 0) >= winner["options"]["num_ctx"]):
        winner = mine
    return {"trials": list(trials.values()), "best": winner}
