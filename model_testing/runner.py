"""Per-model warmup + measured runs + sanity checks."""
from __future__ import annotations

import time

from .metrics import fmt_seconds
from .ollama_client import Cancelled, OllamaError, generate, ModelInfo
from .prompts import PROMPTS

OPTIONS = {
    "temperature": 0.2,
    "num_predict": None,  # per-prompt override below
}

ERROR_MARKERS = (
    "i'm sorry",
    "i cannot",
    "i can't",
    "as an ai",
    "error:",
    "exception",
    "traceback",
)

CODE_HINTS = ("def ", "function", "```", "return", "class ")


def _sanity_check(prompt_id: str, text: str) -> tuple[bool, str]:
    if not text or not text.strip():
        return False, "empty response"
    stripped = text.strip()
    if len(stripped) < 20:
        return False, f"response too short ({len(stripped)} chars)"
    lowered = stripped.lower()
    for marker in ERROR_MARKERS:
        if marker in lowered:
            return False, f"contains error marker '{marker}'"
    if prompt_id == "code" and not any(h in stripped for h in CODE_HINTS):
        return False, "code response lacks code-like content"
    return True, "ok"


def count_steps(prompt_ids, runs: int, smartness: bool) -> int:
    """Requests run_model() makes for one model."""
    from .smartness_tests import SMARTNESS_TESTS
    return 1 + len(prompt_ids) * runs + (len(SMARTNESS_TESTS) if smartness else 0)


def run_model(host: str, model: ModelInfo, runs: int = 3,
              timeout: float = 180.0,
              prompt_filter: set[str] | None = None,
              verbose: bool = False,
              smartness: bool = False,
              tuning: dict | None = None,
              log=print, on_step=None, should_stop=None) -> dict:
    """Test one model.

    `log` receives verbose messages, `on_step` is called after each request
    (count_steps() of them if nothing fails), and `should_stop` is polled so the
    caller can abort, which raises Cancelled.
    """
    step = on_step or (lambda: None)
    tuning = dict(tuning or {})
    result = {
        "model": model.name,
        "family": model.family,
        "parameter_size": model.parameter_size,
        "quantization": model.quantization,
        "context_length": model.context_length,
        "runner": model.runner,
        "size_bytes": model.size_bytes,
        "capabilities": model.capabilities,
        "tuning": tuning,
        "warmup_ms": None,
        "prompts": [],
        "error": None,
        "smartness": None,
    }

    # Warmup: uncounted single short call to force load
    try:
        warm = generate(host, model.name, "Hi.", timeout=timeout,
                        options={**tuning, "temperature": 0.2, "num_predict": 8},
                        should_stop=should_stop)
        step()
        result["warmup_ms"] = warm.load_duration_ms or None
        if verbose:
            log(f"  warmup load: {fmt_seconds(result['warmup_ms'])} s")
    except OllamaError as e:
        result["error"] = f"warmup failed: {e}"
        if verbose:
            log(f"  warmup error: {e}")
        return result

    # Run smartness tests if requested (after warmup, so load time is measured cold)
    if smartness:
        try:
            from .smartness_tests import SMARTNESS_TESTS
            result["smartness"] = run_smartness(host, model, SMARTNESS_TESTS, timeout=timeout,
                                                 verbose=verbose, tuning=tuning, log=log,
                                                 on_step=step, should_stop=should_stop)
        except Cancelled:
            raise
        except Exception as e:
            result["smartness"] = {
                "error": f"smartness test failed: {e}"
            }

    for spec in PROMPTS:
        if prompt_filter and spec["id"] not in prompt_filter:
            continue
        prompt_result = {
            "prompt_id": spec["id"],
            "label": spec["label"],
            "runs": [],
            "error": None,
        }
        options = {
            **tuning,
            "temperature": 0.2,
            "num_predict": spec["max_tokens"],
        }
        for i in range(runs):
            t0 = time.perf_counter()
            try:
                gen = generate(host, model.name,
                               f"{spec['system']}\n\n{spec['prompt']}",
                               timeout=timeout, options=options, should_stop=should_stop)
                step()
                ok, reason = _sanity_check(spec["id"], gen.text)
                wall_ms = (time.perf_counter() - t0) * 1000.0
                run = {
                    "run": i + 1,
                    "latency_ms": round(wall_ms, 1),
                    "ttft_ms": round(gen.ttft_ms, 1) if gen.ttft_ms is not None else None,
                    "load_ms": gen.load_duration_ms,
                    "total_ms": gen.total_duration_ms,
                    "eval_tokens": gen.eval_count,
                    "eval_tokens_per_sec": gen.eval_tokens_per_sec,
                    "prompt_eval_tokens": gen.prompt_eval_count,
                    "prompt_eval_tokens_per_sec": gen.prompt_eval_tokens_per_sec,
                    "total_tokens_per_sec": gen.total_tokens_per_sec,
                    "done_reason": gen.done_reason,
                    "sanity_pass": ok,
                    "sanity_reason": reason,
                    "response_preview": gen.text.strip()[:300],
                }
                prompt_result["runs"].append(run)
                if verbose:
                    log(f"  [{spec['id']}] run {i+1}: {run['eval_tokens_per_sec']} tok/s, "
                          f"ttft={fmt_seconds(run['ttft_ms'])} s, sanity={'OK' if ok else 'FAIL: ' + reason}")
            except OllamaError as e:
                prompt_result["error"] = str(e)
                if verbose:
                    log(f"  [{spec['id']}] run {i+1}: ERROR {e}")
                break
        result["prompts"].append(prompt_result)

    return result

# ------- Smartness tests -------

def run_smartness(host: str, model: ModelInfo, tests: list[dict], timeout: float = 180.0, verbose: bool = False,
                  tuning: dict | None = None, log=print, on_step=None,
                  should_stop=None) -> dict:
    """Run a predefined set of sanity / correctness tests.
    Returns a dict with overall accuracy and per-test results.
    """
    total = len(tests)
    passed = 0
    test_results = []
    for test in tests:
        prompt = test.get("prompt") or ""
        expected = test.get("expected") or ""
        check_func = test.get("check") or (lambda resp: (expected.lower() in resp.lower(), f"contains expected '{expected}'"))
        try:
            res = generate(host, model.name, prompt, timeout=timeout, options={**(tuning or {}), "temperature": 0.2, "num_predict": 128},
                           should_stop=should_stop)
            ok, reason = check_func(res.text)
            if ok:
                passed += 1
            test_results.append({
                "id": test.get("id"),
                "prompt": prompt,
                "expected": expected,
                "response": res.text.strip()[:200],
                "passed": ok,
                "reason": reason,
            })
            if verbose:
                log(f"  [smart] {test.get('id')}: {'OK' if ok else 'FAIL'}")
        except Cancelled:
            raise
        except Exception as e:
            test_results.append({
                "id": test.get("id"),
                "prompt": prompt,
                "expected": expected,
                "response": "",
                "passed": False,
                "reason": str(e),
            })
        if on_step:
            on_step()
    return {
        "total": total,
        "passed": passed,
        "accuracy": round(passed / total * 100, 1) if total else 0.0,
        "tests": test_results,
    }
