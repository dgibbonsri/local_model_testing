"""Times how fast a model writes. Auto-tune compares settings with it."""
from __future__ import annotations

import statistics

from .ollama_client import generate, let_ollama_decide, loaded_model, ModelInfo, OllamaError
from .questions import PROMPTS

LOAD_TIMEOUT = 1800.0  # a big model on a slow disk takes many minutes, and Ollama says nothing meanwhile


def time_model(host: str, model: ModelInfo, options: dict | None = None, runs: int = 2, timeout: float = 180.0,
               should_stop=None) -> dict:
    """Ask each prompt `runs` times: {"speed": tokens per second or None, "memory": how it was loaded, "error"}.

    The speed is the middle run of each prompt, averaged over the prompts. Raises Cancelled if stopped.
    """
    result = {"speed": None, "memory": None, "error": None}
    options = let_ollama_decide(host, model.name, dict(options or {}))

    def ask(prompt, length, timeout=timeout):
        return generate(host, model.name, prompt, timeout=timeout, should_stop=should_stop,
                        options={**options, "temperature": 0.2, "num_predict": length})
    try:
        ask("Hi.", 8, max(timeout, LOAD_TIMEOUT))  # loads the model, which doesn't count
    except OllamaError as e:
        result["error"] = f"warmup failed: {e}"
        return result
    try:
        result["memory"] = loaded_model(host, model.name, model.size_bytes)
    except (OllamaError, ValueError):
        pass  # nice to have; older servers may not report it
    middle = []
    for spec in PROMPTS:
        try:
            speeds = [ask(f"{spec['system']}\n\n{spec['prompt']}", spec["max_tokens"]).eval_tokens_per_sec
                      for _ in range(runs)]
        except OllamaError as e:
            result["error"] = str(e)
            return result
        speeds = [s for s in speeds if s is not None]
        if speeds:
            middle.append(round(statistics.median(speeds), 2))
    if middle:
        result["speed"] = round(statistics.mean(middle), 2)
    return result
