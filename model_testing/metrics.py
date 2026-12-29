"""Results: medians, how to show them, and what they say (noise, best model per job)."""
from __future__ import annotations

import re
import statistics

from .questions import TEST_VERSION


def _median(values: list[float]) -> float | None:
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    return round(statistics.median(vals), 2)


def fmt_seconds(ms: float | None) -> str:
    """Format a millisecond measurement as seconds, e.g. 1234.5 -> '1.234'."""
    return f"{ms / 1000.0:.3f}" if isinstance(ms, (int, float)) else "—"


def fmt_size_gb(size_bytes: int | None) -> str:
    """Format bytes as decimal GB (same unit as `ollama list`)."""
    return f"{size_bytes / 1e9:.2f}" if size_bytes else "—"


def params_billions(text: str | None) -> float | None:
    """Parameters in billions, from text such as "27.3B", "134.5M" or "56B, 3B active"."""
    found = re.match(r"\s*(\d+(?:\.\d+)?)\s*([KMBT])", text or "", re.IGNORECASE)
    if not found:
        return None
    return float(found[1]) * {"K": 1e-6, "M": 1e-3, "B": 1.0, "T": 1e3}[found[2].upper()]


def fmt_params(text: str | None) -> str:
    """Parameters in billions without the unit, for a column that names it."""
    billions = params_billions(text)
    if billions is None:
        return "—"
    return f"{billions:.1f}".removesuffix(".0") if billions >= 1 else f"{billions:.2g}"


def fmt_gpu(memory: dict | None) -> str:
    """Share of a loaded model that sat on the GPU."""
    if not memory or not memory.get("size_bytes"):
        return "—"
    return f"{gpu_percent(memory):.0f}%"


def fmt_spread(percent: float | None) -> str:
    return "" if percent is None else f"±{percent:.0f}%"


def fmt_long_input(result: dict | None) -> str:
    if not result:
        return "—"
    return fmt_seconds(result["total_ms"]) if result["passed"] else "failed"


def gpu_percent(memory: dict | None) -> float | None:
    if not memory or not memory.get("size_bytes"):
        return None
    return min(100.0, 100.0 * (memory.get("vram_bytes") or 0) / memory["size_bytes"])


def _spread(values: list[float]) -> float | None:
    """How far runs lie from the middle, as a percentage (±)."""
    if len(values) < 2 or not statistics.median(values):
        return None
    return (max(values) - min(values)) / 2 / statistics.median(values) * 100


def aggregate_model(model_result: dict) -> dict:
    prompt_summaries = []
    for p in model_result.get("prompts", []):
        runs = p.get("runs", [])
        tok_rates = [r["eval_tokens_per_sec"] for r in runs if r.get("eval_tokens_per_sec") is not None]
        ttfts = [r["ttft_ms"] for r in runs if r.get("ttft_ms") is not None]
        latencies = [r["latency_ms"] for r in runs if r.get("latency_ms") is not None]
        prompt_summaries.append({
            "prompt_id": p["prompt_id"],
            "label": p.get("label", p["prompt_id"]),
            "runs_completed": len(runs),
            "median_eval_tokens_per_sec": _median(tok_rates),
            "spread_percent": _spread(tok_rates),
            "median_ttft_ms": _median(ttfts),
            "median_latency_ms": _median(latencies),
            "sanity_pass_count": sum(1 for r in runs if r.get("sanity_pass")),
            "error": p.get("error"),
        })

    overall_rates = [s["median_eval_tokens_per_sec"] for s in prompt_summaries
                     if s["median_eval_tokens_per_sec"] is not None]
    overall = round(statistics.mean(overall_rates), 2) if overall_rates else None

    spreads = [s["spread_percent"] for s in prompt_summaries if s["spread_percent"] is not None]

    total_runs = sum(len(p.get("runs", [])) for p in model_result.get("prompts", []))
    total_sanity = sum(1 for p in model_result.get("prompts", []) for r in p.get("runs", []) if r.get("sanity_pass"))

    return {
        "model": model_result["model"],
        "family": model_result.get("family"),
        "parameter_size": model_result.get("parameter_size"),
        "quantization": model_result.get("quantization"),
        "context_length": model_result.get("context_length"),
        "size_bytes": model_result.get("size_bytes"),
        "capabilities": model_result.get("capabilities") or [],
        "release_date": model_result.get("release_date"),
        "developer": model_result.get("developer"),
        "country": model_result.get("country"),
        "tuning": model_result.get("tuning") or {},
        "recommended": model_result.get("recommended"),
        "overall_median_tokens_per_sec": overall,
        "spread_percent": round(statistics.mean(spreads), 1) if spreads else None,
        "test_version": model_result.get("test_version", 1),
        "smartness_categories": (model_result.get("smartness") or {}).get("categories") or {},
        "smartness_failed": [t for t in (model_result.get("smartness") or {}).get("tests", [])
                             if not t.get("passed")],
        "long_input": model_result.get("long_input"),
        "memory": model_result.get("memory"),
        "warmup_ms": model_result.get("warmup_ms"),
        "total_runs": total_runs,
        "sanity_pass_count": total_sanity,
        "sanity_pass_rate": round(total_sanity / total_runs, 2) if total_runs else None,
        "smartness_accuracy": (model_result.get("smartness") or {}).get("accuracy"),
        "error": model_result.get("error"),
        "prompts": prompt_summaries,
    }


def expected_seconds(summary: dict, prompts: list[str], runs: int, questions: int, long_input: bool) -> float | None:
    """Roughly how long a benchmark of this model takes, judging by an earlier one."""
    known = {p["prompt_id"]: p["median_latency_ms"] for p in summary["prompts"] if p["median_latency_ms"]}
    if not known:
        return None
    usual = statistics.mean(known.values())  # for what that benchmark didn't ask
    total = (summary["warmup_ms"] or 0) + sum(known.get(p, usual) for p in prompts) * runs + usual * questions
    if long_input:
        total += (summary["long_input"] or {}).get("total_ms") or usual
    return total / 1000


# ---- comparing benchmarks ----

def prompt_ids(summary: dict) -> frozenset:
    return frozenset(p["prompt_id"] for p in summary["prompts"])


def change_percent(new: dict, old: dict) -> float | None:
    a, b = new["overall_median_tokens_per_sec"], old["overall_median_tokens_per_sec"]
    return (a / b - 1) * 100 if a and b else None


def noise_percent(new: dict, old: dict, repeats: float = 0.0) -> float:
    """Changes up to this size may be chance.

    Uses how much the runs in both benchmarks varied, never less than 5% (10% if a benchmark had
    single runs, which show no variation), and `repeats`: see repeat_noise().
    """
    spreads = [s.get("spread_percent") for s in (new, old)]
    base = 10.0 if None in spreads else max(5.0, sum(spreads))
    return max(base, min(repeats, 20.0))


def repeat_noise(runs: list[tuple[dict, dict | None]]) -> float:
    """Biggest change between back-to-back runs of one model with nothing changed.

    `runs`: (summary, server settings) of one model in time order. Benchmarks without saved
    server settings are left out: something may have changed that was not recorded.
    """
    usable = [(s, server) for s, server in runs
              if server is not None and s["overall_median_tokens_per_sec"]]
    changes = [abs(change_percent(b, a)) for (a, sa), (b, sb) in zip(usable, usable[1:])
               if a["tuning"] == b["tuning"] and sa == sb and prompt_ids(a) == prompt_ids(b)]
    return max(changes, default=0.0)


def current_smartness(summary: dict) -> float | None:
    """Smartness score, unless it came from an older set of questions."""
    score = summary["smartness_accuracy"]
    return score if summary["test_version"] == TEST_VERSION and score is not None else None


def best_picks(newest_first: list[dict]) -> list[dict]:
    """Best model per job from every saved run: {"job", "model", "why"}; model None = no data."""
    speed, smart, long_input = {}, {}, {}
    for s in newest_first:  # the newest result of each kind counts
        name = s["model"]
        if s["overall_median_tokens_per_sec"]:
            speed.setdefault(name, s)
        if current_smartness(s) is not None and s["smartness_categories"]:
            smart.setdefault(name, s)
        if s["long_input"]:
            long_input.setdefault(name, s["long_input"])

    def tok(name):
        return speed[name]["overall_median_tokens_per_sec"] if name in speed else 0

    def sane(name):
        s = speed[name]
        # Older sanity scores failed good short answers, so they don't count.
        ok = (s["test_version"] < TEST_VERSION or (s["sanity_pass_rate"] or 0) >= 0.66)
        return ok and (name not in smart or smart[name]["smartness_accuracy"] >= 50)

    def pick(job, names, key, why, missing):
        best = max(names, key=key, default=None)
        return {"job": job, "model": best, "why": why(best) if best else missing}

    need_smart = "Run with Smartness on"
    return [
        pick("Quick chat", [n for n in speed if sane(n)], tok,
             lambda n: f"Fastest: {tok(n):.1f} tok/s", "No model passed the checks yet" if speed else "Run a benchmark first"),
        pick("Coding", [n for n in smart if smart[n]["smartness_categories"].get("coding")],
             lambda n: (smart[n]["smartness_categories"].get("coding", 0), tok(n)),
             lambda n: f"{smart[n]['smartness_categories'].get('coding', 0):.0f}% of coding "
                       f"questions, {tok(n):.1f} tok/s", need_smart),
        pick("Best answers", [n for n in smart if smart[n]["smartness_accuracy"]], lambda n: (smart[n]["smartness_accuracy"], tok(n)),
             lambda n: f"{smart[n]['smartness_accuracy']:.0f}% of all questions, "
                       f"{tok(n):.1f} tok/s", need_smart),
        pick("Long documents", [n for n, r in long_input.items() if r["passed"]],
             lambda n: -long_input[n]["total_ms"],
             lambda n: f"Read {long_input[n]['prompt_tokens']:,} tokens and answered in "
                       f"{long_input[n]['total_ms'] / 1000:.1f} s",
             "Run with Long input on"),
    ]


def fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} s"
    minutes = round(seconds / 60)
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60} min"
