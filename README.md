# Local Model Manager

Installs local AI models that run in Ollama, finds the best settings for them on your computer and explains why, also on
computers without internet. It manages the Pi coding agent too.

## Requirements
- Python 3.10+ with tkinter (nothing else). Without it, the launch scripts install the copy in the
  offline folder, if there is one (see [Offline computers](#offline-computers))
- Ollama (default `http://localhost:11434`). The app can install it: **Models** > "Programs"

## Quick start

**App (recommended):** start it as below, then click **Set up a model…** on the Home page. Choose what you will use the
model for and one of the models that run well here. The app lists what has to be done and does it in one go: install or update
Ollama, install Pi if you use it, download the model, find its best settings and apply them. What is there already
is skipped, so after a problem or Stop you can start again and it goes on from there. If you don't want to wait for the tests, untick
them and get settings estimated from your hardware. Undo on the Home page puts a model's earlier settings back. This only works for Ollama
on this computer; without internet, see [Offline computers](#offline-computers).

To start the app, double-click `launch.bat` on Windows or run
`./launch.sh` on Linux/macOS. Its pages:

- **Home** - what is set up on this computer, with links to where each thing can be changed: its CPU, GPU and memory;
  whether Ollama, Python, Node.js and Pi are installed; Ollama's settings and models; and your Pi setup. For each
  model it shows the context, CPU threads and GPU layers that programs really get from Ollama, and whether auto-tune
  found those to be the fastest. **Apply fastest** uses the best ones measured for the same context. The line at the top names the most useful thing to do next. Free memory and
  loaded models are looked up every 10 seconds while you use the page.
- **Tests** - two pages, Benchmarks and Results:
  - **Benchmarks** - tick the models and prompts to test, then Run benchmark. Shows progress, a
    time estimate from earlier runs and an optional log. Stop ends a benchmark early and saves the
    models that finished. Your choices are remembered for next time.
  - **Results** - every run from every saved benchmark in one sortable table, with the
    settings used and the change since the model's previous comparable run. Pick a
    model to compare only its runs, or a benchmark to see its leaderboard. Point at a heading
    to see what it means, and select a row for everything about that run. In a small window some columns
    are left out; **Show all columns** shows them. Buttons above the
    details copy them, open the data folder or delete the benchmark. Cards at the top name the best model for quick
    chat, coding, best answers and long documents; click one to see its runs. "Speed over time" charts a model
    across benchmarks, and "Edit note" labels a benchmark with what you changed. In the Change
    column, ≈ means the difference is within normal variation and may be chance.
- **Tuning** - settings per model with recommendations, and
  Ollama's server settings (see [Tuning](#tuning)). Auto-tune shows the tests it
  plans for a model, usually about 10, and offers to save the fastest settings. Its result also becomes the
  recommendation for that model.
- **Models** - models recommended for this computer's GPU and memory, with the speed to
  expect; install or remove models; install or update Ollama, Python and Node.js; and save copies for computers without internet (see
  [Offline computers](#offline-computers)).
  Every list of models shows what each is **Good for** (from the app's own list of 50; "—"
  for others) and what it **Can do** besides text: tools, images, audio, thinking.
- **Pi** - manage the [Pi coding agent](https://pi.dev) on this computer (see [Pi](#pi)).

Shortcuts: F11 makes the window fill the screen, also for the big test windows. F5 refreshes the model list, Ctrl+Enter starts a benchmark, Space ticks a model. The checkbox in the heading of a list ticks or unticks all its rows.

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
  i.e. those stored in each model; `none` leaves threads and GPU layers to Ollama)
- `--smartness` — also ask the 27 smartness questions
- `--skip-long` — skip the long-input test
- `--note TEXT` — label saved with the benchmark
- `--verbose` — print per-run progress

## Output
`results/<timestamp>/` containing:
- `results.json` — full machine-readable data, including the Ollama server settings
  in use when Ollama runs on this computer, and your note
Everything in it is shown on the **Results** page. Older versions also wrote a `report.html`; it is no
longer used, and is deleted together with its benchmark.

## Tuning
The app's **Tuning** page sets context size (`num_ctx`), GPU layers (`num_gpu`) and
CPU threads (`num_thread`) per model, recommends values for this computer, and
gives the reason. "Save as Ollama model" leaves the model alone and creates a copy with the settings built in.

**Apply** stores the settings in the model itself, so every program uses them, and gives Pi the same context if it has
the model. What the app shows as "In use" is always what Ollama has. With several models, or a context that leaves Pi
little room, a window first shows what would change; models that would get too small for Pi start unticked.

**Undo**, on the Tuning and Home pages, puts back what a model and Pi had before the last change, step by step. It isn't
offered once something else has changed the model, or it was installed again. Changes are kept in `applied.json` (not
committed). Ollama can't forget a stored context, so a model that had none keeps the size it got from Ollama's default.
Earlier versions kept settings for benchmarks only in `tuning.json`; that file is no longer used.

Next to each field the app says what it does, what leaving it blank means (Ollama decides, which is not 0), and why the
recommended value is what it is. Every reason says how sure it is:
- **Measured**: timed on this computer by auto-tune. Only tests that differ in that one setting are compared.
- **Estimate**: a rule of thumb for this hardware, not timed yet.
- **From the model**: came with the model, such as temperature. The app explains these but doesn't change them.

A warning appears if the context in use was never timed, because a smaller recommended context is then no advice to
change it, or if your Pi needs more. **Why these settings?** (**Why?** on Home) shows all of it for one model, with every test
auto-tune did and whether the model passed with a full context. The reasons on "Server settings" are advice from Ollama's documentation.

**Used for** says what you do with a model, and decides which settings are best for it:

| Used for | Context it needs | A typical turn reads | and writes |
| --- | --- | --- | --- |
| Chat | 8,192 | 300 tokens | 400 tokens |
| Coding with Pi | what your Pi was measured to need | 2,000 tokens | 400 tokens |
| Best answers | 16,384 | 500 tokens | 1,500 tokens, with thinking |
| Long documents | 32,768 | 12,000 tokens | 500 tokens |

Auto-tune shows why that much context is needed, with the number of tokens your own Pi sends before you type, and warns if you choose less.
You can change the size there for each model; it is remembered until you give the model another use or another context.

Models that Pi has start as "Coding with Pi", others as "Chat". Until you choose, a model is never recommended less context than
it has now. The sizes of a turn are assumptions, in `model_testing/uses.py`. If a model was only tuned with less context than it
needs, the recommendation keeps the needed context, builds on what was best before, and counts as an estimate until you auto-tune again.

**Draft tokens** are words that some models guess ahead at each step and then check. The answers stay the same, only the speed changes: on the
author's laptop gemma4:26b wrote code at 17 tok/s with 3 of them, 10 without and 10 with 6. Auto-tune tries 2, 3, 4 and none. The field
only shows for models that can do this.

**Thinking** before the answer can't be stored in a model: each program asks for it. For models that let you choose, the Tuning page shows
the levels, which one suits the use, and sets the level Pi starts that model with. Choosing Off there also makes Pi tell Ollama so
(`thinkingLevelMap` in Pi's `models.json`); without that, Pi sends nothing and Ollama lets the model think anyway. **Compare
thinking…** asks 12 questions with each level and shows the right answers and the time per answer. Results are kept in
`thinking.json` (not committed).

**Server settings** apply to every model. Apply stores a value and restarts Ollama where it runs as a service, asking for your
password if it is one of the whole system. On Windows and macOS, quit Ollama and open it again. Undo puts back the value from before, and
"Use Ollama's default" removes the one this app stored. Where the app can't do this, it shows a command to copy instead.

Recommendations start as estimates from model size, GPU memory, RAM, CPU cores and
earlier out-of-memory errors. After an auto-tune, its best result becomes the
recommendation, whether or not you apply it; "Based on" shows which kind
each one is. The app returns to the estimate if the model or hardware changes, or if the
measured settings later run out of GPU memory. Everything auto-tune tried is kept in
`autotune.json` (not committed) and shown under "Saved results" when you open Auto-tune for that model again; any
row that worked can be applied.

Auto-tune needs the context size you want to use; "compare up to" also tests every common size up to that one, to
show what more context costs. You can leave out trying GPU layers or CPU threads to save time.

The window lists every test before you start. Untick those you don't want, or add your own number of CPU threads or GPU
layers. The order is: the settings in use; where the model runs (Ollama decides, all on the GPU if the model is smaller than
its memory, a few more layers than Ollama picks, CPU only); CPU threads (all main cores, two fewer, four fewer), using the
fastest so far; more GPU layers with the best threads; draft tokens, if the model has them; then more context. Each test times writing and also reading, with about 1,500
tokens of new text. If a second result comes within 10% of the best, both are tested once more and the average counts. Finally the
winner's whole context is filled; if that fails, it is dropped and the next best is checked. "+ best GPU" and "+ best so far" mean that part depends on earlier tests. While it runs,
each test shows whether it is waiting, running, done or skipped, and why it was skipped. The one that takes the least time for a typical turn, with at least the context
you need, wins; within 3% counts as equal, and then more context wins. If another program uses Ollama meanwhile, auto-tune stops and says so, because the speeds would be wrong. Results from older versions have no reading speed, so those are compared by writing speed only. If you untick tests, their earlier results still count.

**Auto-tune several…** does this for all the models you tick, one after another; those without a usable
result for the context they need start ticked. Select a model to see and change its use, context and tests, or tick the box to change them for all ticked models at once. Each result is kept as soon as its model is done, so you can skip a model or stop at any time.
At the end, one button applies the best settings to all of them.

**Test full context…** checks whether a model really copes with the context you gave it. It fills about 95% of it with text,
then asks for facts hidden at the beginning, middle and end. Benchmarks and auto-tune use short texts, so they don't show
this. Test the settings in use, or any size. The result says whether it ran out of memory,
missed facts, was slow to read, or left hardly any memory free. "Passed" means it worked at that moment: with more programs
open there is less memory. Results are kept in `fullcontext.json` (not committed) and shown on the Tuning page.

**Find max context…** does the same test for one model with a range of context sizes, smallest first, and says which is the
largest that passed. It skips larger sizes once one fails. Both tests are on the **Benchmarks** page and share
their saved results, so sizes tested earlier are listed again.

How much context? The smallest that fits your work, with some room to spare. More takes memory, can push part of the
model off the GPU, and does not make answers better by itself.

## Offline computers
To use a model on a computer without internet:

1. With internet: open **Models**, pick a model and press **Download to folder**. The
   default folder is `offline_models/` in this project; "Change folder…" on the
   "Offline folder" tab picks another, such as a USB drive. Ollama isn't needed here.
2. For a new computer, open **Models** > "Programs", choose its type and press **Download all**: Ollama,
   Python, Node.js and Pi, 1.9 to 2.9 GB for Linux and Windows.
3. Copy this app and the whole offline folder to the other computer, side by side.
4. There, start the app with `launch.bat` or `launch.sh`. If there is no Python, it installs the copy from
   the folder for your account.
5. Open **Models** > "Offline folder" and choose the folder. Under "Programs", press **Install from folder**
   for Ollama (and Pi, which brings its own Node.js), then do the same for each model under "Offline folder".

**Delete…** removes a copy from the folder. Files that another saved model also uses are kept,
and models installed in Ollama are not touched.

Stopped downloads continue where they left off, and every file is verified. The drive must
allow files over 4 GB (exFAT or NTFS, not FAT32). Only models from the Ollama library can
be saved this way, not `hf.co/...` ones.

The recommended list is part of the app, so it works offline but does not update itself.
It lives in `model_testing/catalog.py`.

"For" lists the best models, about 25, for this computer, for a typical laptop (4 GB
GPU), mid-range (16 GB) or high-end (32 GB, such as an RTX 5090) computer, or all 50. Use it
to choose what to download for another computer. "Hide Chinese models" also hides models that another country's company made from a Chinese
one, such as Bonsai 2 (USA, made from Qwen). These show both countries.

## Installing Ollama, Python, Node.js and Pi
**Models** > "Programs" shows the installed and newest version of each. **Install** or **Update** downloads
it into the offline folder, checks it and installs it. Everything goes in your own account, so no
admin rights are needed:

| | Windows | Linux | Mac |
|---|---|---|---|
| **Ollama** | its own installer | `~/.local`, as a service of your account | Applications, or `~/Applications` |
| **Python** | python.org's installer | `~/.local/share/local-model-manager/python` | the same as Linux |
| **Pi** | Pi's own installer, for your account | the same | the same |
| **Node.js** | `%LOCALAPPDATA%\pi-node`, added to your PATH | `~/.local/share/pi-node` | the same as Linux |

- An Ollama that Ollama's own Linux script installed for the whole system stays there. Updating it asks for an
  admin password; if that fails, the previous version is put back. One from your system's package
  manager has to be updated there.
- On Linux and Mac, commands are linked in `~/.local/bin`, but never in place of ones you already have.
  Python comes from [python-build-standalone](https://github.com/astral-sh/python-build-standalone), because
  python.org has no version for these systems that installs without admin rights.
- On Windows, the checkbox below the list sets your user variable `NODE_TLS_REJECT_UNAUTHORIZED` to `0`, for
  networks that replace certificates with their own. It also works for a Node.js you installed yourself. All
  Node.js programs, including Pi and npm, then accept any certificate, so a fake server is not noticed.
  Unticking it sets `1`, the normal check. Installing Node.js here, or Pi from the offline folder, ticks it
  unless the variable already has a value.
- On Linux, Ollama needs `zstd` or Python 3.14 to unpack, and runs while you are logged in. GPU drivers
  are not installed.

## Pi
The **Pi** page works on the Pi installation in `~/.pi/agent` (or `PI_CODING_AGENT_DIR`):

- **Models** > "Ollama" - add installed Ollama models to Pi's `models.json`, change their context size, remove
  them, or choose the one Pi starts with. "Add to Pi" is also on **Models** > "Installed" of the app.
- **Models** > "Other servers" - add, change or remove other servers in `models.json`, such as llama.cpp,
  LM Studio, vLLM or one that needs a token: address, kind of API, token and models. "Get list from server"
  fills in the models and context sizes. The token can be saved in the file, or stay in an environment
  variable that Pi reads. These servers are only for Pi; benchmarks still use Ollama.
- **Packages** - "Installed" updates and removes them, "Find new" searches npm and starts with the most used
  ones. Packages run with full access to your computer, so only install ones you trust.
- **Skills** - "Find new" searches [skills.sh](https://skills.sh) or lists every skill in a GitHub
  repository. "Installed" shows Pi's own folder, the shared `~/.agents/skills` and the skills inside packages.
  Only skills installed with this app can be updated by it. Skills can tell Pi to run programs, so only
  install ones you trust.
- **Update Pi** appears when there is a newer version. The page asks npm for the newest versions of Pi and your
  packages once each time the app runs; "Check for updates" asks again. If Pi is missing, the page
  offers **Install Pi**, which uses the copy in the offline folder or else downloads one, and **Download for
  later**. Both are also under **Models** > "Programs", for any kind of computer.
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
follows. "Change Pi's folders…" at the top of the page shows where each one is set and changes it: on Windows in your user
environment variables, elsewhere in your shell's startup file (such as `~/.bashrc`). It offers to copy
your settings to a new, empty folder and leaves the originals. Pi itself stays where it is installed.
Open a new terminal afterwards. A folder given only with `pi --agent-dir` can't be detected.

Installing, updating and removing use Pi's own commands. Only servers, models, the default model and when to
summarize are written directly; everything else in those files is kept, and the previous version is saved next to
it as `.bak`. A `models.json` with comments in it is left alone.

### Context in Pi
Pi sends its own instructions, and those of every package and skill, before you type anything. When you open the
Pi page, the app measures how much that is: it starts Pi in temporary folders, once with each package, against a
stand-in server. No model runs and Pi's files stay as they are. **Packages** shows the estimated tokens per
package under "Context used". Removing packages you don't use lets models run with a smaller, faster context.

**Add to Pi**, **Change context…** and **Set all contexts…** list the sizes with what is left for the chat and the
speed auto-tune measured, if it tried that size. The suggestion is the tuned size if that leaves at least 8,192 tokens
for the chat, or else the smallest common size that does. Saving changes three things:

- `models.json`: how much Pi may send.
- The Ollama model, unless you untick the box: the same size, because Ollama silently drops what doesn't fit, plus
  the best known CPU threads and GPU layers, because Pi can't pass those on. GPU layers are left to Ollama when the
  context is bigger than what they were tuned for. This applies to every program that uses the model, until it is
  updated or reinstalled. Undo on the Home and Tuning pages takes back both this and the change in Pi.
- Pi's `settings.json` (`compaction.modelOverrides`): when to summarize a chat. Pi's default is when fewer than 16,384
  tokens are free, which with a small context would be all the time.

The page warns when Ollama reads less than Pi may send, or when Pi's own instructions already fill a model's context.

## Release date and country
Ollama provides neither. Known release dates are listed in
`model_testing/model_facts.py`; others come from the model's Hugging Face page
(needs internet) and are marked `~` as approximate. Country is where the original
model's developer is based, from the same file. Unknown values show "—".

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
questions or scoring, raise `TEST_VERSION` in `model_testing/questions.py`.

## Tests
```
python -m unittest
```
They use a fake Ollama server, so no models or GPU are needed. GitHub runs them on
Linux and Windows for every push to `main`.

See `design.md` for the full design.
