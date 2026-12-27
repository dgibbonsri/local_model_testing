# model_testing

Cycles through all models available in a local Ollama server, runs a
standardized performance test per model, and saves structured results.

## Requirements
- Python 3.10+ (stdlib only)
- A running Ollama server (default `http://localhost:11434`)

## Quick start

**GUI (recommended):** double-click `launch.bat` on Windows or run
`./launch.sh` on Linux/macOS. The launcher opens a small GUI where you can:

- point at an Ollama host and refresh the model list
- choose which models to include (checklist, all selected by default)
- set runs per prompt, timeout, and the prompt suite
- enable verbose output / stop-on-error
- watch progress live
- view the results in a built-in Report tab (leaderboard, per-model detail,
  and current Ollama performance settings) — auto-selected when a sweep finishes
- open the HTML report in the browser

**CLI:**
```
python -m model_testing --verbose
```

## Options
- `--host URL` — Ollama host (default `http://localhost:11434`)
- `--runs N` — measured runs per prompt per model (default 3)
- `--timeout SEC` — per-request timeout (default 180)
- `--prompts short,medium,code|all` — subset of the prompt suite
- `--out DIR` — results directory (default `results/`)
- `--exclude name1,name2` — skip models
- `--stop-on-error` — abort at first model error (default: continue)
- `--verbose` — print per-run progress

## Output
`results/<timestamp>/` containing:
- `results.json` — full machine-readable data
- `report.md` — human-readable leaderboard + per-prompt detail
- `report.html` — self-contained, view-in-any-browser report:
  - leaderboard sorted by overall median tok/s (relative-speed bars)
  - hover any column header or setting name for its definition
  - "Ollama performance settings" section: current values read from the
    generation environment (OLLAMA_FLASH_ATTENTION, OLLAMA_KV_CACHE_TYPE,
    OLLAMA_CONTEXT_LENGTH, OLLAMA_NUM_PARALLEL, OLLAMA_MAX_LOADED_MODELS,
    OLLAMA_KEEP_ALIVE, OLLAMA_NUM_THREADS, OLLAMA_GPU_LAYERS, OLLAMA_HOST)
    with a `setx` command for each; unset values show "not set — using server default"
  - per-model detail cards with per-prompt medians and context-length handling
- `summary.csv` — one row per model

## What it measures
Per run: total latency, time-to-first-token, load duration, generation
tokens/sec, prompt-eval tokens/sec, and a loose sanity check (non-empty,
not an error/refusal marker, code prompt produces code-like content).
Results are aggregated as median per prompt, then averaged per model.

See `design.md` for the full design.
