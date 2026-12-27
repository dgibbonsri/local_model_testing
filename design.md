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
   - Sanity check per run: response non-empty, min length, no obvious error
     marker, truncation not beyond limit. Record pass/fail + reason.
   - Aggregate per prompt (median across runs) and overall per model
     (equal-weighted mean of per-prompt median tokens/sec).
3. Save results.

## Sanity check
A run "passes" if: response text length >= 20 chars, no error/refusal marker,
and it didn't collide with the timeout. Prompt-specific: the code prompt
should produce something that looks like code (contains a recognized
code delimiter or keyword — kept deliberately loose).

## Output — `results/<timestamp>/`
- `results.json` — everything, machine-readable.
- `report.md` — human-readable table sorted by overall median tokens/sec,
  with per-prompt detail and errors.
- `summary.csv` — one row per model.

## CLI
```
python -m model_testing [--host URL] [--runs N] [--timeout SEC]
                        [--prompts short,medium,code] [--out DIR]
                        [--keep-going/--no-keep-going] [--verbose]
```

## Architecture
- `model_testing/ollama_client.py` — API wrapper (list models, generate).
- `model_testing/prompts.py` — fixed suite.
- `model_testing/runner.py` — warmup + measured runs + sanity.
- `model_testing/metrics.py` — aggregation.
- `model_testing/report.py` — JSON/MD/CSV writers.
- `model_testing/__main__.py` — CLI orchestration.

## Non-goals
- Quality/accuracy scoring beyond the loose sanity check.
- GPU/VRAM sampling (optional later).
- Concurrent model execution.
