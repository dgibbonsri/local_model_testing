# model_testing

Cycles through all models available in a local Ollama server, runs a
standardized performance test per model, and saves structured results.

## Requirements
- Python 3.10+ (stdlib only)
- A running Ollama server (default `http://localhost:11434`)

## Quick start

**App (recommended):** double-click `launch.bat` on Windows or run
`./launch.sh` on Linux/macOS. It has three pages:

- **Run** - tick the models and prompts to test, then Run. Shows progress, a
  rough time estimate and an optional log. Stop ends a sweep early and saves the
  models that finished.
- **Results** - every run from every saved sweep in one sortable table, with the
  settings used and the change since the model's previous comparable run. Pick a
  model to compare only its runs, or a sweep to see its leaderboard. The HTML report
  opens for the selected row's sweep.
- **Tuning** - settings per model with recommendations, plus copyable commands for
  Ollama's server settings (see [Tuning](#tuning)).

Shortcuts: F5 refreshes the model list, Ctrl+Enter starts a sweep, Space ticks a model.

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
  i.e. those set on the app's Tuning page)
- `--verbose` — print per-run progress

## Output
`results/<timestamp>/` containing:
- `results.json` — full machine-readable data, including the Ollama server settings
  in use when Ollama runs on this computer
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
The app's **Tuning** page sets context size (`num_ctx`), GPU layers (`num_gpu`) and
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
