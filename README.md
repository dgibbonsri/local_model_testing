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
- view previous sweeps: pick one from the list at the top of the Report tab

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
- `--tuning saved|recommended|none` — per-model settings to use (default `saved`,
  i.e. those set in the app's Tuning tab)
- `--verbose` — print per-run progress

## Output
`results/<timestamp>/` containing:
- `results.json` — full machine-readable data
- `report.md` — human-readable leaderboard + per-prompt detail
- `report.html` — self-contained, view-in-any-browser report:
  - leaderboard sorted by overall median tok/s (relative-speed bars)
  - hover any column header or setting name for its definition
  - recommended settings per model, next to the ones used
  - "Ollama server settings" section: values read from the Ollama service (or the
    current environment), with how to change each on this system
  - per-model detail cards with per-prompt medians and context-length handling
- `summary.csv` — one row per model

## Tuning
The app's **Tuning** tab sets context size (`num_ctx`), GPU layers (`num_gpu`) and
CPU threads (`num_thread`) per model, recommends values for this computer, and
explains how to make them permanent. "Save as Ollama model" creates a copy with
the settings built in. Recommendations are rules of thumb based on model size, GPU
memory, CPU cores and earlier out-of-memory errors: sweep again to confirm them.
Settings are stored in `tuning.json` (not committed).

## Release date and country
Ollama provides neither. Known release dates are listed in
`model_testing/release_dates.py`; others come from the model's Hugging Face page
(needs internet) and are marked `~` as approximate. Country is where the original
model's developer is based, from `model_testing/origins.py`. Unknown values show "—".

## What it measures
Per run: total latency, time-to-first-token, load duration, generation
tokens/sec, prompt-eval tokens/sec, and a loose sanity check (non-empty,
not an error/refusal marker, code prompt produces code-like content).
Results are aggregated as median per prompt, then averaged per model.

See `design.md` for the full design.
