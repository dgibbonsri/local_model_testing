"""What saved benchmarks say: real changes or noise, and the best model for each job."""
from __future__ import annotations

from .smartness_tests import TEST_VERSION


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
