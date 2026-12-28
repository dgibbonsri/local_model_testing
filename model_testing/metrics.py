"""Aggregation helpers."""
from __future__ import annotations

import statistics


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


def fmt_gpu(memory: dict | None) -> str:
    """Share of a loaded model that sat on the GPU."""
    if not memory or not memory.get("size_bytes"):
        return "—"
    return f"{gpu_percent(memory):.0f}%"


def fmt_spread(percent: float | None) -> str:
    return "" if percent is None else f"±{percent:.0f}%"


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
