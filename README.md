# model_testing

Cycles through all models available in a local Ollama server, runs a
standardized performance test per model, and saves structured results.

## Requirements
- Python 3.10+ (stdlib only)
- A running Ollama server (default `http://localhost:11434`)

## Quick start

**App (recommended):** double-click `launch.bat` on Windows or run
`./launch.sh` on Linux/macOS. It has five pages:

- **Run** - tick the models and prompts to test, then Run. Shows progress, a
  rough time estimate and an optional log. Stop ends a benchmark early and saves the
  models that finished.
- **Results** - every run from every saved benchmark in one sortable table, with the
  settings used and the change since the model's previous comparable run. Pick a
  model to compare only its runs, or a benchmark to see its leaderboard. The HTML report
  opens for the selected row's benchmark. Cards at the top name the best model for quick
  chat, coding, best answers and long documents. "Speed over time" charts a model
  across benchmarks, and "Edit note" labels a benchmark with what you changed. In the Change
  column, ≈ means the difference is within normal variation and may be chance.
- **Tuning** - settings per model with recommendations, plus copyable commands for
  Ollama's server settings (see [Tuning](#tuning)). Auto-tune tries up to about 10
  combinations on one model and offers to save the fastest. Its result also becomes the
  recommendation for that model.
- **Models** - models recommended for this computer's GPU and memory, with the speed to
  expect; install or remove models; and save copies for computers without internet (see
  [Offline computers](#offline-computers)).
  Every list of models shows what each is **Good for** (from the app's own list of 50; "—"
  for others) and what it **Can do** besides text: tools, images, audio, thinking.
- **Pi** - manage the [Pi coding agent](https://pi.dev) on this computer (see [Pi](#pi)).

Shortcuts: F5 refreshes the model list, Ctrl+Enter starts a benchmark, Space ticks a model.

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
- `--smartness` — also ask the 27 smartness questions
- `--skip-long` — skip the long-input test
- `--note TEXT` — label saved with the benchmark
- `--verbose` — print per-run progress

## Output
`results/<timestamp>/` containing:
- `results.json` — full machine-readable data, including the Ollama server settings
  in use when Ollama runs on this computer, and your note
- `report.html` — self-contained, view-in-any-browser report:
  - leaderboard sorted by overall median tok/s (relative-speed bars)
  - hover any column header or setting name for its definition
  - recommended settings per model, next to the ones used
  - "Ollama server settings" section: values read from the Ollama service (or the
    current environment), with how to change each on this system
  - per-model detail cards with per-prompt medians and context-length handling

## Tuning
The app's **Tuning** page sets context size (`num_ctx`), GPU layers (`num_gpu`) and
CPU threads (`num_thread`) per model, recommends values for this computer, and
explains how to make them permanent. "Save as Ollama model" creates a copy with
the settings built in. Settings are stored in `tuning.json` (not committed).
Under each field the app says what leaving it blank means (Ollama decides, which is not 0) and
which values make sense for that model and computer.

Recommendations start as estimates from model size, GPU memory, RAM, CPU cores and
earlier out-of-memory errors. After an auto-tune, its best result becomes the
recommendation, whether or not you save it as your settings; "Based on" shows which kind
each one is. The app returns to the estimate if the model or hardware changes, or if the
measured settings later run out of GPU memory. Everything auto-tune tried is kept in
`autotune.json` (not committed) and shown when you open Auto-tune for that model again; any
row that worked can be saved as your settings.

## Offline computers
To use a model on a computer without internet:

1. With internet: open **Models**, pick a model and press **Download to folder**. The
   default folder is `offline_models/` in this project; "Change folder…" on the
   "Offline folder" tab picks another, such as a USB drive. Ollama isn't needed here.
2. Copy the whole folder to the other computer, along with this app. Ollama and Python
   have to be installed there already.
3. There, open **Models** > "Offline folder", choose the folder, pick the model and press
   **Install from folder**.

Stopped downloads continue where they left off, and every file is verified. The drive must
allow files over 4 GB (exFAT or NTFS, not FAT32). Only models from the Ollama library can
be saved this way, not `hf.co/...` ones.

The recommended list is part of the app, so it works offline but does not update itself.
It lives in `model_testing/catalog.py`.

"Models for" lists the best models, about 25, for this computer, for a typical laptop (4 GB
GPU), mid-range (16 GB) or high-end (32 GB, such as an RTX 5090) computer, or all 50. Use it
to choose what to download for another computer. "Hide Chinese models" also hides models that another country's company made from a Chinese
one, such as Bonsai 2 (USA, made from Qwen). These show both countries.

## Pi
The **Pi** page works on the Pi installation in `~/.pi/agent` (or `PI_CODING_AGENT_DIR`):

- **Models** - add installed Ollama models to Pi's `models.json`, set their context size, remove
  them, or choose the one Pi starts with. "Add to Pi" is also on **Models** > "Installed".
- **Servers** - add, change or remove other servers in `models.json`, such as llama.cpp, LM Studio, vLLM
  or one that needs a token: address, kind of API, token and models. "Get list from server" fills in the
  models and context sizes. The token can be saved in the file, or stay in an environment variable that Pi
  reads. These servers are only for Pi; benchmarks still use Ollama.
- **Packages** and **Find packages** - search npm, install, update and remove packages. Packages
  run with full access to your computer, so only install ones you trust.
- **Check for updates** and **Update Pi**. If Pi is missing, the page offers its install command.

- **Skills** and **Find skills** - search [skills.sh](https://skills.sh) or list every skill in a GitHub
  repository, then install, update and remove them. Pi's own folder, the shared `~/.agents/skills` and
  the skills inside packages are all shown. Only skills installed with this app can be updated by it.
  Skills can tell Pi to run programs, so only install ones you trust.
- **Offline folder** - save Pi, packages and skills for a computer without internet, and install them there.
  It is the same folder as for Ollama models, so there is one folder to copy:
  1. With internet: choose the other computer's type under "Save for", then **Save Pi**,
     **Save my packages** and **Save my skills**. "Save to folder" on the other lists saves a single
     one. Saving packages needs npm.
  2. Copy the folder and this app to the other computer.
  3. There: **Pi** > "Offline folder" > **Change folder…**, then **Install all**.

  Saving Pi includes Node.js and the search tools Pi downloads by itself, so the other computer only
  needs Python for this app. Only npm packages can be saved, not ones from git. Skills work on
  any computer, but programs or Python libraries that a skill uses are not included. On Windows, Pi also
  wants [Git for Windows](https://git-scm.com/download/win), which is not included.

### Pi's folders
If `PI_CODING_AGENT_DIR` (settings) or `PI_CODING_AGENT_SESSION_DIR` (chats) moves Pi's files, the app
follows. **Change Pi's folders…** shows where each one is set and changes it: on Windows in your user
environment variables, elsewhere in your shell's startup file (such as `~/.bashrc`). It offers to copy
your settings to a new, empty folder and leaves the originals. Pi itself stays where it is installed.
Open a new terminal afterwards. A folder given only with `pi --agent-dir` can't be detected.

Installing, updating and removing use Pi's own commands. Only servers, models and the default model are
written directly; everything else in those files is kept, and the previous version is saved next to
it as `.bak`. A `models.json` with comments in it is left alone.

The context size in `models.json` only tells Pi how much it may send. Ollama decides how much a
model really reads, and silently drops the rest. The page asks Ollama for the real number and warns
when it is smaller than Pi's. **Fix context…** then stores Pi's number in those Ollama models (as
`num_ctx`), without admin rights. It applies to every program that uses the model and to new
benchmarks, until the model is updated or reinstalled. More context uses more memory, which can make
models slower; to avoid that, lower Pi's number with **Set context**. To change all models at once,
set `OLLAMA_CONTEXT_LENGTH` instead (**Tuning** > "Server settings").

## Release date and country
Ollama provides neither. Known release dates are listed in
`model_testing/release_dates.py`; others come from the model's Hugging Face page
(needs internet) and are marked `~` as approximate. Country is where the original
model's developer is based, from `model_testing/origins.py`. Unknown values show "—".

## What it measures
Per run: total latency, time-to-first-token, load duration, generation
tokens/sec, prompt-eval tokens/sec, and a sanity check that the reply answers the
prompt (names Paris, mentions the passage, or is valid Python defining the function).
Results are aggregated as median per prompt, then averaged per model. ± is how far
repeated runs lie from the middle.

Per model, once: how much of it was on the GPU, and unless turned off a long-input
test (read about 3,000 tokens and find a code in them; needs a 4,096-token context).
The long-input test does not count towards tok/s.

**Smartness** (optional) is 27 questions on reasoning, coding, following instructions
and summarizing, each asked once and checked by rules. One question is worth about 4%,
so small differences mean little. Model output is never executed. Scores from before
this set existed are marked "old" and are not compared with new ones. When changing
questions or scoring, raise `TEST_VERSION` in `model_testing/smartness_tests.py`.

## Tests
```
python -m unittest
```
They use a fake Ollama server, so no models or GPU are needed. GitHub runs them on
Linux and Windows for every push to `main`.

See `design.md` for the full design.
