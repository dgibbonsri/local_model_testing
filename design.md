# Local Model Manager — Design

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

## CLI
```
python -m model_testing [--host URL] [--runs N] [--timeout SEC]
                        [--prompts short,medium,code] [--out DIR]
                        [--keep-going/--no-keep-going] [--verbose]
```

## Architecture
- `model_testing/ollama_client.py` — API wrapper (list models, generate, store settings in a model).
- `model_testing/questions.py` — everything models are asked: timed prompts, long input, smartness
  questions with their checks, and `TEST_VERSION`.
- `model_testing/runner.py` — warmup + measured runs + sanity + smartness + long input.
- `model_testing/catalog.py` — recommended models and the speed to expect from them.
- `model_testing/model_facts.py` — release dates, developers and countries.
- `model_testing/programs.py` — downloads Ollama, Python, Node.js and Pi (through `pi_offline.py`) to the offline folder and installs
  them for the user. `launch.sh` and `launch.bat` read the same layout to install a missing Python.
- `model_testing/offline.py` — download models to a folder in the layout of Ollama's own
  store; install by serving that folder to Ollama as a library on 127.0.0.1, then
  renaming the result. Needs no admin rights and gives the same model ID as online.
- `model_testing/tuning.py` — hardware detection and recommendations: the
  auto-tune result if it still applies to this model and hardware, or else an estimate. Also
  auto-tune, the search for the fastest settings: `plan` lists the tests and `autotune` does them,
  repeats close results and checks the winner with a full context.
- `model_testing/autotune_plan.py` — the table of planned tests, their changes and progress, used by both auto-tune windows
  (`autotune_dialog.py` for one model, `autotune_many.py` for several).
- `model_testing/full_context.py` — fills a model's context and judges the result; `full_context_dialog.py` is its window
  for several models, `max_context_dialog.py` for several sizes of one model.
- `model_testing/pi.py` — the Pi coding agent: runs its commands for updates and packages, edits
  servers and models in `models.json` and the default model, searches npm.
- `model_testing/pi_context.py` — measures what Pi, packages and skills send before the chat, and derives the
  suggested context size and when Pi should summarize.
- `model_testing/pi_places.py` — Pi's folders: finds and changes the environment variables that set them, in
  the Windows registry or shell startup files. Also turns off Node.js's certificate check on Windows.
- `model_testing/pi_offline.py` — saves Pi and packages with all their npm dependencies (from npm's
  own lock file), and installs them by serving the folder to npm on 127.0.0.1. Pi's installer and
  `pi install` do the installing, so the result equals an online install.
- `model_testing/skills.py` — Pi's skills: finds installed ones, searches skills.sh, downloads from
  GitHub, copies to and from the offline folder.
- `model_testing/applied.py` — stores settings in models and gives Pi the same context, remembers what was there, and
  undoes it. Ollama is the only place where settings are kept. `apply_dialog.py` asks first where needed.
- `model_testing/uses.py` — what a model is used for: the context it needs, and how much a typical turn reads and writes, which
  turns reading and writing speed into one time to compare settings by.
- `model_testing/thinking.py` — a model's thinking levels: which there are, which suits a use, and a comparison of right answers and
  time. `thinking_dialog.py` is its window; `pi.py` stores the level for Pi.
- `model_testing/why.py` — the reason for each recommended setting and what it is based on: measured, estimated or from
  the model. Compares only tests that differ in one setting. `why_dialog.py` shows all of it for one model.
- `model_testing/home.py` — what the Home page says: the settings each model really has in Ollama against what auto-tune
  measured, the state of the needed programs, and the most useful thing to do next. `home_page.py` shows it.
- `model_testing/guided.py` — guided setup: which models suit a use, which steps are needed, and doing them in order.
  `guided_dialog.py` is its window; the steps use the same functions as the other pages, so results are kept and can be undone.
- `launcher.py`, `ui.py`, `models_page.py`, `pi_page.py`, `pi_dialogs.py`, `skills_page.py` and the other `*_dialog.py` files — desktop app.
- `tests/` — unit tests with a fake Ollama server.
- `model_testing/metrics.py` — aggregation, noise threshold and best model per job.
- `model_testing/report.py` — saves, loads and deletes `results.json`.
- `model_testing/server_settings.py` — Ollama's own settings: reads, changes and undoes them, or gives the commands.
- `model_testing/__main__.py` — CLI orchestration.

## Non-goals
- Running code written by models, or judging answers with another model.
- Concurrent model execution.
