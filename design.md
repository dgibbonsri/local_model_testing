# model_testing — Design

## Goal
Cycle through every model currently available in the local Ollama server,
run a standardized performance test per model, and save structured results.

## Scope
- Ollama-only (no LM Studio, no remote providers).
- Local Ollama server at `http://localhost:11434` (configurable).
- Sequential execution (no VRAM contention, clean measurements).

## Prompt suite (fixed, small)
Three prompts of increasing cost:
1. **short** — one-sentence factual answer (e.g. capital of France).
2. **medium** — summarize a short paragraph (~150 words of input, bounded output).
3. **code** — "Write a Python function that..." (bounded output).

All prompts are deterministic-ish (temperature 0.2, fixed system prompt) so
results are comparable run-to-run.

## Per-model procedure
1. List models from `GET /api/tags`.
2. Per model (fail-soft, sequential):
   - Warmup call (uncounted) to force load; record cold-load time.
   - For each prompt: N measured runs (default 3).
   - Per run capture: latency, TTFT, load time, eval tokens/sec,
     prompt-eval tokens/sec, total tokens/sec.
   - Sanity check per run (see below). Record pass/fail + reason.
   - Aggregate per prompt (median across runs) and overall per model
     (equal-weighted mean of per-prompt median tokens/sec).
3. Save results.

## Sanity check
A run "passes" if the reply answers the prompt: short names Paris, medium mentions
the passage, code contains valid Python defining `is_palindrome` (parsed, never run).
Refusals and empty replies fail. Length is not judged.

## Output — `results/<timestamp>/`
- `results.json` — everything, machine-readable; the app reads only this.
- `report.html` — the same results as a page, made again from `results.json` if outdated.

## CLI
```
python -m model_testing [--host URL] [--runs N] [--timeout SEC]
                        [--prompts short,medium,code] [--out DIR]
                        [--keep-going/--no-keep-going] [--verbose]
```

## Architecture
- `model_testing/ollama_client.py` — API wrapper (list models, generate).
- `model_testing/prompts.py` — fixed suite.
- `model_testing/runner.py` — warmup + measured runs + sanity + smartness + long input.
- `model_testing/smartness_tests.py` — questions, checks and `TEST_VERSION`.
- `model_testing/long_input.py` — the long prompt.
- `model_testing/insights.py` — noise threshold and best model per job.
- `model_testing/catalog.py` — recommended models and the speed to expect from them.
- `model_testing/offline.py` — download models to a folder in the layout of Ollama's own
  store; install by serving that folder to Ollama as a library on 127.0.0.1, then
  renaming the result. Needs no admin rights and gives the same model ID as online.
- `model_testing/autotune.py` — search for the fastest settings.
- `model_testing/tuning.py` — hardware detection, recommendations, saved settings.
- `launcher.py`, `ui.py`, `models_page.py`, `autotune_dialog.py` — desktop app.
- `tests/` — unit tests with a fake Ollama server.
- `model_testing/metrics.py` — aggregation.
- `model_testing/report.py` — saves and loads `results.json`, writes `report.html`.
- `model_testing/__main__.py` — CLI orchestration.

## Non-goals
- Running code written by models, or judging answers with another model.
- Concurrent model execution.
