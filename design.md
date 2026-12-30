# Local Model Manager — Design

## Goal
Find the best settings for each model in the local Ollama server by measuring them, and apply them where programs use them.

## Scope
- Models run in Ollama, on `http://localhost:11434` unless changed. Pi can also use other servers.
- One test at a time, so tests don't compete for GPU memory.

## How speed is measured
`runner.py` loads the model with one short call that doesn't count, then asks two prompts (a summary and a small function)
twice each at temperature 0.2. The speed is the middle run of each prompt, averaged. Auto-tune also times reading, with new
text each time because Ollama remembers what it read. Answers are not judged there. There are no separate benchmarks:
a measurement is only kept if it helps to choose settings.

## Architecture
- `model_testing/ollama_client.py` — API wrapper (list models, generate, store settings in a model).
- `model_testing/questions.py` — everything models are asked: timed prompts, filler text, and questions with known answers
  to compare thinking levels.
- `model_testing/runner.py` — times how fast a model writes with given settings.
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
  the Windows registry or shell startup files. Also lets Node.js trust Windows' certificates.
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
- `launcher.py` (with the Model Tuning page), `ui.py`, `models_page.py`, `programs_page.py`, `server_page.py`, `pi_page.py`, `pi_dialogs.py`, `skills_page.py` and the other `*_dialog.py` files — desktop app.
- `model_testing/download_page.py` — what the Models and Programs pages share: working through downloads and installs in the background.
- `model_testing/markdown.py` — reads the Markdown that `README.md` uses; `readme_page.py` shows it in the app.
- `tests/` — unit tests with a fake Ollama server.
- `model_testing/metrics.py` — how sizes, times and parameters are shown.
- `model_testing/server_settings.py` — Ollama's own settings: reads, changes and undoes them, or gives the commands.

## Non-goals
- Benchmarks to rank models against each other.
- Running code written by models, or judging answers with another model.
- Concurrent model execution.
