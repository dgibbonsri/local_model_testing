"""Per-model warmup + measured runs + sanity checks."""
from __future__ import annotations

import ast
import re
import textwrap
import time

from .metrics import fmt_seconds
from .ollama_client import Cancelled, OllamaError, generate, let_ollama_decide, loaded_model, ModelInfo
from .questions import (
    build_long_prompt, LONG_CONTEXT, LONG_MAX_TOKENS, MAX_TOKENS, PROMPTS, SMARTNESS_TESTS,
    TEST_VERSION)

REFUSALS = ("i'm sorry", "i’m sorry", "i am sorry", "i cannot", "i can't", "i can’t", "as an ai")


def _answer(text: str) -> str:
    """The reply without the thinking some models print before it."""
    if "</think>" in text:
        return text.rsplit("</think>", 1)[1].strip()
    return text.split("<think>", 1)[0].strip()  # still thinking when it was cut off


def _defines_function(text: str, name: str) -> bool:
    """Is there valid Python in the reply that defines this function? (Nothing is run.)"""
    blocks = re.findall(r"```[a-zA-Z0-9]*\n(.*?)```", text, re.S) or [text]
    for block in blocks:
        try:
            tree = ast.parse(textwrap.dedent(block).strip())
        except (SyntaxError, ValueError):
            continue
        if any(isinstance(n, ast.FunctionDef) and n.name == name for n in ast.walk(tree)):
            return True
    return False


def _sanity_check(prompt_id: str, text: str, done_reason: str = "") -> tuple[bool, str]:
    """Does the reply answer the prompt? Length alone says nothing: "Paris." is fine."""
    stripped = (text or "").strip()
    cut_off = done_reason == "length"
    if not stripped:
        return False, "ran out of tokens before answering" if cut_off else "empty response"
    lowered = stripped.lower()
    if lowered.startswith(REFUSALS):
        return False, "refused to answer"
    if prompt_id == "short" and "paris" not in lowered:
        problem = "does not say Paris"
    elif prompt_id == "medium" and not any(
            w in lowered for w in ("aldervale", "railway", "factor", "rail yard")):
        problem = "does not mention the passage"
    elif prompt_id == "code" and not _defines_function(stripped, "is_palindrome"):
        problem = "no valid is_palindrome function"
    else:
        return True, "ok"
    return False, problem + (" (cut off)" if cut_off else "")


def count_steps(prompt_ids, runs: int, smartness: bool, long_input: bool = False) -> int:
    """Requests run_model() makes for one model."""
    return (1 + len(prompt_ids) * runs + (len(SMARTNESS_TESTS) if smartness else 0)
            + (1 if long_input else 0))


def run_model(host: str, model: ModelInfo, runs: int = 3,
              timeout: float = 180.0,
              prompt_filter: set[str] | None = None,
              verbose: bool = False,
              smartness: bool = False,
              long_input: bool = False,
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
        "long_input": None,
        "memory": None,
        "test_version": TEST_VERSION,
    }

    tuning = let_ollama_decide(host, model.name, tuning)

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
    try:
        result["memory"] = loaded_model(host, model.name, model.size_bytes)
    except (OllamaError, ValueError):
        pass  # nice to have; older servers may not report it

    # Run smartness tests if requested (after warmup, so load time is measured cold)
    if smartness:
        try:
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
                answer = _answer(gen.text)
                ok, reason = _sanity_check(spec["id"], answer, gen.done_reason)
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
                    "response_preview": answer[:300],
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

    if long_input:
        result["long_input"] = _run_long_input(host, model, timeout, tuning, result["memory"],
                                               should_stop)
        step()
        if verbose:
            r = result["long_input"]
            log(f"  [long input] {'OK' if r['passed'] else 'FAIL: ' + r['reason']}, first token "
                f"after {fmt_seconds(r['ttft_ms'])} s")
    return result


def _run_long_input(host, model, timeout, tuning, memory, should_stop) -> dict:
    out = {"prompt_tokens": None, "read_tokens_per_sec": None, "ttft_ms": None,
           "total_ms": None, "passed": False, "reason": ""}
    context = (memory or {}).get("context_length") or tuning.get("num_ctx")
    if context and context < LONG_CONTEXT:
        out["reason"] = f"context of {context} tokens is too small for this test"
        return out
    prompt, code = build_long_prompt()
    try:
        gen = generate(host, model.name, prompt, timeout=timeout, should_stop=should_stop,
                       options={**tuning, "temperature": 0, "num_predict": LONG_MAX_TOKENS})
    except OllamaError as e:
        out["reason"] = str(e)
        return out
    passed = code in _answer(gen.text)
    out.update(prompt_tokens=gen.prompt_eval_count,
               read_tokens_per_sec=gen.prompt_eval_tokens_per_sec,
               ttft_ms=round(gen.ttft_ms, 1) if gen.ttft_ms is not None else None,
               total_ms=gen.total_duration_ms, passed=passed,
               reason="ok" if passed else "did not find the code in the text")
    return out


def run_smartness(host: str, model: ModelInfo, tests: list[dict], timeout: float = 180.0,
                  verbose: bool = False, tuning: dict | None = None, log=print, on_step=None,
                  should_stop=None) -> dict:
    """Ask every question once and score the answers, overall and per category."""
    results = []
    for test in tests:
        entry = {"id": test["id"], "category": test["category"], "prompt": test["prompt"],
                 "expected": test["expected"], "response": "", "passed": False, "reason": ""}
        try:
            res = generate(host, model.name, test["prompt"], timeout=timeout,
                           options={**(tuning or {}), "temperature": 0, "num_predict": MAX_TOKENS},
                           should_stop=should_stop)
            entry["passed"], entry["reason"] = test["check"](_answer(res.text))
            entry["response"] = _answer(res.text)[-400:]
            if not entry["passed"] and res.done_reason == "length":
                entry["reason"] = f"answer cut off at {MAX_TOKENS} tokens"
        except OllamaError as e:
            entry["reason"] = str(e)
        results.append(entry)
        if verbose:
            log(f"  [smart] {test['id']}: "
                f"{'OK' if entry['passed'] else 'FAIL: ' + entry['reason']}")
        if on_step:
            on_step()

    def percent(entries):
        return round(sum(e["passed"] for e in entries) / len(entries) * 100, 1) if entries else 0.0

    categories = dict.fromkeys(e["category"] for e in results)
    return {"total": len(results), "passed": sum(e["passed"] for e in results),
            "accuracy": percent(results), "tests": results,
            "categories": {c: percent([e for e in results if e["category"] == c])
                           for c in categories}}
