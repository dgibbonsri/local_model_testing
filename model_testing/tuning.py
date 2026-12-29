"""Per-model tuning: option definitions, hardware detection, recommendations."""
from __future__ import annotations

import glob
import json
import os
import random
import subprocess
import sys
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import NamedTuple

from .metrics import aggregate_model, gpu_percent
from .ollama_client import (
    block_count, Cancelled, context_of, create_model, DRAFT, draft_of, generate, layers_of, let_ollama_decide, loaded_models, ModelInfo,
    OllamaError, show_model, used_by_others)
from .questions import log_lines
from .runner import run_model
from .uses import ranking, USES

# key, label, minimum, maximum, explanation
DRAFTS = (2, 3, 4)  # draft tokens that auto-tune tries, besides the model's own and none; 6 was slower than none
OPTIONS = [
    ("num_ctx", "Context (tokens)", 512, 1048576,
     "How much text the model keeps in view."),
    ("num_gpu", "GPU layers", 0, 999,
     "Part of the model on the GPU: 99 = all of it, 0 = none."),
    ("num_thread", "CPU threads", 1, 512,
     "For the part that is not on the GPU."),
    (DRAFT, "Draft tokens", 0, 16,
     "Words guessed ahead at each step and then checked. Right guesses save time, wrong ones cost some."),
]
# Common context sizes, for lists to choose from.
CONTEXTS = (4096, 8192, 12288, 16384, 24576, 32768, 49152, 65536, 98304, 131072, 262144)
_LIMITS = {key: (label, lo, hi) for key, label, lo, hi, _ in OPTIONS}

HOW_TO = """\
IN THIS APP
On "Per model", pick a model, type values (blank = Ollama decides, not 0) and click Apply, or click
"Apply recommended". The settings are stored in the model itself, so every program uses them. If Pi
has the model, Pi gets the same context. "Undo" puts back what was there before.
The reason for each value is next to its field; "Why these settings?" also shows the tests behind it.
Recommendations start as estimates from your hardware. "Auto-tune" finds the fastest
settings by trying them, and its result then becomes the recommendation.
To check they really help: run a benchmark with "With the settings in use" ticked, then without it,
which leaves threads and GPU layers to Ollama, and compare the two runs on the Results page.

AS A SEPARATE MODEL
"Save as Ollama model" creates a copy with the settings built in, usable from any program.
It shares the original's weights, so it takes almost no disk space. By hand:
    Put these lines in a file called Modelfile:
        FROM qwen3.5:4b
        PARAMETER num_ctx 16384
        PARAMETER num_gpu 99
    Then run:  ollama create qwen3.5:4b-tuned -f Modelfile
    To undo:   ollama rm qwen3.5:4b-tuned

FOR ONE CHAT
Inside `ollama run`, type:  /set parameter num_ctx 16384

EVERY MODEL (server-wide)
Open "Server settings" above, type the value you want and click Apply. "Undo" puts back the old one.
"""


@dataclass
class Hardware:
    gpu_name: str = ""
    vram_bytes: int = 0
    ram_bytes: int = 0
    fast_cores: int = 0
    threads: int = 0  # all the CPU can run, slow cores included
    cpu_name: str = ""
    cores: int = 0    # physical ones, slow cores included; 0 if not known
    driver: str = ""  # version of the NVIDIA driver

    def describe(self) -> str:
        gpu = (f"{self.gpu_name} ({self.vram_bytes / 2**30:.0f} GB)" if self.vram_bytes
               else "no NVIDIA GPU detected")
        ram = f"{self.ram_bytes / 2**30:.0f} GB" if self.ram_bytes else "unknown"
        return f"GPU: {gpu}   |   RAM: {ram}   |   Main CPU cores: {self.fast_cores or 'unknown'}"


def _cpu_name() -> str:
    try:
        if sys.platform.startswith("win"):
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                name = str(winreg.QueryValueEx(key, "ProcessorNameString")[0])
        elif sys.platform == "darwin":
            name = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True,
                                  timeout=5).stdout
        else:
            with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as f:
                name = next((line.split(":", 1)[1] for line in f if line.startswith("model name")), "")
    except (OSError, IndexError, subprocess.SubprocessError):
        return ""
    return " ".join(name.replace("(R)", "").replace("(TM)", "").split())


def _cores() -> tuple[int, int]:
    """Physical cores: (without low-power ones under 60% of the top clock, all or 0 if not known)."""
    cores: dict[tuple[str, str], int] = {}
    for cpu in glob.glob("/sys/devices/system/cpu/cpu[0-9]*"):
        try:
            values = []
            for name in ("topology/physical_package_id", "topology/core_id",
                         "cpufreq/cpuinfo_max_freq"):
                with open(os.path.join(cpu, name)) as f:
                    values.append(f.read().strip())
            cores[(values[0], values[1])] = int(values[2])
        except (OSError, ValueError):
            continue
    if cores:
        top = max(cores.values())
        return sum(1 for freq in cores.values() if freq >= 0.6 * top), len(cores)
    return max(1, (os.cpu_count() or 2) // 2), 0


def detect_hardware() -> Hardware:
    fast, cores = _cores()
    hw = Hardware(fast_cores=fast, threads=os.cpu_count() or 0, cpu_name=_cpu_name(), cores=cores)
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        name, mib, driver = out.strip().splitlines()[0].rsplit(",", 2)
        hw.gpu_name, hw.vram_bytes, hw.driver = name.strip(), int(mib) * 2**20, driver.strip()
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        pass
    hw.ram_bytes = _ram_bytes()
    return hw


def free_vram() -> int | None:
    """Unused bytes of GPU memory, or None if not known."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return int(out.strip().splitlines()[0]) * 2**20
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def free_ram() -> int:
    """Bytes of memory programs can still use, or 0 if not known (Mac)."""
    if sys.platform.startswith("win"):
        return _ram_bytes(free=True)
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            return next(int(line.split()[1]) * 1024 for line in f if line.startswith("MemAvailable:"))
    except (OSError, ValueError, StopIteration):
        return 0


def _ram_bytes(free: bool = False) -> int:
    try:
        if sys.platform.startswith("win"):
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (name, ctypes.c_ulonglong) for name in
                    ("total", "avail", "total_page", "avail_page", "total_virtual",
                     "avail_virtual", "avail_extended")]
            status = MemoryStatus(length=ctypes.sizeof(MemoryStatus))
            ok = ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            return (status.avail if free else status.total) if ok else 0
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, OSError, ValueError):
        return 0


def fit_label(size_bytes: int, hw: Hardware) -> str:
    """How a model of this size runs on this computer, in a few words."""
    if hw.ram_bytes and size_bytes > 0.85 * (hw.ram_bytes + hw.vram_bytes):
        return "Too big"
    if not hw.vram_bytes:
        return "Runs on the CPU"
    return "Fits on the GPU: fast" if size_bytes + 0.6e9 <= hw.vram_bytes else "Partly on the CPU: slower"


def fit_note(size_bytes: int, hw: Hardware) -> tuple[bool, str]:
    """(will it fit at all?, what to expect) for a model of this size on this computer."""
    label = fit_label(size_bytes, hw)
    return label != "Too big", f"{size_bytes / 1e9:.1f} GB" + {
        "Too big": " is too big for this computer. It would fail or be extremely slow.",
        "Fits on the GPU: fast": ". It should fit on the GPU, so it should be fast.",
        "Runs on the CPU": ". It will run on the CPU.",
    }.get(label, ". Bigger than the GPU's memory, so part of it runs on the CPU.")


def is_local(host: str) -> bool:
    return urllib.parse.urlsplit(host).hostname in ("localhost", "127.0.0.1", "::1")


def clean(values: dict) -> dict:
    """Validate settings, dropping blanks. Raises ValueError with a readable message."""
    out = {}
    for key, value in values.items():
        if key not in _LIMITS or value is None or str(value).strip() == "":
            continue
        label, lo, hi = _LIMITS[key]
        try:
            number = int(str(value).strip())
        except ValueError:
            raise ValueError(f"{label} must be a whole number, or blank.") from None
        if not lo <= number <= hi:
            raise ValueError(f"{label} must be between {lo} and {hi}.")
        out[key] = number
    return out


def describe(options: dict | None) -> str:
    names = {"num_ctx": "ctx", "num_gpu": "gpu", "num_thread": "threads", DRAFT: "draft"}
    return " ".join(f"{names[k]}={options[k]}" for k in names if (options or {}).get(k) is not None) or "default"


def describe_server(settings: dict | None) -> str:
    """Short form of the Ollama server settings saved with a benchmark."""
    if settings is None:
        return "not recorded"
    names = {"OLLAMA_FLASH_ATTENTION": "flash", "OLLAMA_KV_CACHE_TYPE": "kv",
             "OLLAMA_CONTEXT_LENGTH": "ctx", "OLLAMA_NUM_PARALLEL": "parallel",
             "OLLAMA_MAX_LOADED_MODELS": "max models", "OLLAMA_KEEP_ALIVE": "keep"}
    return " ".join(f"{names[k]}={settings[k]}" for k in names if k in settings) or "default"


def _memory_failures(out_dir: str, current: list[dict] | None = None) -> list[tuple]:
    """(when, model, settings used) each time a model ran out of GPU memory.

    Looks at saved benchmarks plus `current`, the results of a benchmark not yet saved.
    """
    found = []
    benchmarks = [(_now(), current or [])]
    for path in glob.glob(os.path.join(glob.escape(out_dir), "*", "results.json")):
        try:
            with open(path, encoding="utf-8") as f:
                benchmarks.append((os.path.basename(os.path.dirname(path)), json.load(f)["models"]))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    for when, models in benchmarks:
        try:
            for m in models:
                errors = [m.get("error")] + [p.get("error") for p in m.get("prompts") or []]
                if any("out of memory" in (e or "").lower() for e in errors):
                    found.append((when, m["model"], m.get("tuning") or {}))
        except (KeyError, TypeError, AttributeError):
            continue
    return found


def find_oom(failures: list[tuple]) -> dict[str, set]:
    """Models that ran out of GPU memory, and how.

    Each set holds "auto" (Ollama chose the GPU layers) and/or the context sizes
    that failed with GPU layers set by hand (0 = context left at the default).
    """
    found: dict[str, set] = {}
    for _when, name, used in failures:
        layers = used.get("num_gpu")
        if layers != 0:
            found.setdefault(name, set()).add("auto" if layers is None else used.get("num_ctx", 0))
    return found


def fits_whole(size_bytes: int, context: int, hw: Hardware) -> bool:
    """Should all of the model fit on the GPU? Besides the weights it needs about 0.6 GB at 8K context, 0.9 GB at 16K."""
    return bool(hw.vram_bytes) and size_bytes + 0.3e9 + 0.3e9 * context / 8192 <= hw.vram_bytes


def recommend(name: str, size_bytes: int, context_length: int | None,
              hw: Hardware, oom: dict[str, set], need: int | None = None) -> tuple[dict, str]:
    """Rule-of-thumb starting point: (options, reason). `need`: the context the model should have."""
    gb, vram, ram = size_bytes / 1e9, hw.vram_bytes, hw.ram_bytes
    threads = _split_threads(hw) or 1
    limit = context_length or 1048576
    failed = oom.get(name, set())

    if not size_bytes:
        return {}, "Model size unknown, so no recommendation."
    if ram and size_bytes > 0.85 * (ram + vram):
        return {}, f"Too big for this computer ({gb:.1f} GB). Choose a smaller model."
    # Some models need more room than fits_whole says, so go below any context that already ran out of memory.
    if "auto" not in failed and fits_whole(size_bytes, need or 8192, hw):
        ctx = min(need or (16384 if fits_whole(size_bytes, 16384, hw) else 8192), limit)
        too_big = min((c for c in failed if c), default=None)
        while too_big and ctx >= too_big:
            ctx //= 2
        if ctx >= min(need or 4096, limit):
            reason = "Should fit entirely on the GPU, which is much faster than sharing with the CPU."
            if too_big:
                reason += f" Context lowered because {too_big} ran out of GPU memory."
            return {"num_ctx": ctx, "num_gpu": 99}, reason
    options = {"num_ctx": min(need or 8192, limit), "num_thread": threads}
    if "auto" in failed:
        options["num_gpu"] = 0
        return options, ("Ran out of GPU memory in an earlier benchmark. CPU only should load, but "
                         "slowly; a smaller model is a better choice.")
    if not vram:
        return options, "Runs on the CPU. Leaves two main cores free, which is often fastest."
    if failed:
        return options, ("Ran out of GPU memory with GPU layers set by hand. Leave that blank so "
                         "Ollama splits the model between GPU and CPU.")
    return options, "Too big for the GPU alone with this much context, so it is split with the CPU."


class Recommendation(NamedTuple):
    options: dict
    reason: str
    speed: float | None = None        # tok/s; None for an estimate
    gpu_percent: float | None = None  # share of the model on the GPU, if measured
    counts: bool = False              # is there an auto-tune result that still counts? It may be for less context.


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")  # like benchmark folders


def hints(shown: dict | None, hw: Hardware | None, context_length: int | None = None) -> dict[str, str]:
    """What a blank field means and which values make sense, per option.

    `shown` is Ollama's description of the model, None if not known (yet). `hw` is None if
    Ollama runs on another computer.
    """
    shown = shown or {}

    serving = context_of(shown)
    context = f"Blank = stays {serving:,}." if serving else "Blank = stays as it is."
    if context_length:
        context += f" Up to {context_length:,}."

    gpu = "Blank = Ollama puts on what fits."
    layers = layers_of(shown)
    if layers:
        gpu += f" This model has {layers} layers."

    threads = "Blank = Ollama decides."
    if hw and hw.fast_cores:
        low = max(1, hw.fast_cores - 4)
        span = f"{low} to {hw.fast_cores}" if low < hw.fast_cores else f"{low}"
        total = f", {hw.threads} threads in all" if hw.threads else ""
        threads += f" {hw.fast_cores} main cores{total}; try {span}."
    return {"num_ctx": context, "num_gpu": gpu, "num_thread": threads,
            DRAFT: "Blank = stays as it is, 0 = off. The answers stay the same."}


def choices(hw: Hardware | None, context_length: int | None = None) -> dict[str, list[int]]:
    """Common values to offer per option. Others can be typed."""
    cores = hw.fast_cores if hw else 0
    return {"num_ctx": [size for size in CONTEXTS if size <= (context_length or CONTEXTS[-1])],
            "num_gpu": [0, 99],
            DRAFT: [0, *DRAFTS],
            "num_thread": sorted({max(1, cores - n) for n in (0, 2, 4)}) if cores else []}


def tested_sizes(measured: dict | None, use: str | None = None) -> dict[int, dict]:
    """Context size -> the best trial with it for this use, from a saved auto-tune."""
    found: dict[int, dict] = {}
    trials = (measured or {}).get("trials") or []
    rank = ranking(trials, use)
    for t in trials:
        size = t["options"].get("num_ctx")
        if size and t["speed"] and (size not in found or rank(t) > rank(found[size])):
            found[size] = t
    return found


def options_for(context: int, own: dict | None, measured: dict | None, hw: Hardware, use: str | None = None) -> dict:
    """The best known settings for a model at this context size. None means Ollama decides.

    The user's own settings count for their own context size, then what auto-tune found with this size.
    """
    trial = tested_sizes(measured, use).get(context)
    base = own if own and own.get("num_ctx") == context else trial["options"] if trial else None
    if base is None:
        base = own or (measured or {}).get("options")
        if not base:
            return {"num_ctx": context}
        draft = base.get(DRAFT)
        if context > base.get("num_ctx", 0):  # those GPU layers may not fit next to more context
            base = {"num_thread": base.get("num_thread") or _split_threads(hw), DRAFT: draft}
    found = {"num_ctx": context, **{key: base.get(key) for key in ("num_gpu", "num_thread")}}
    return found if base.get(DRAFT) is None else {**found, DRAFT: base[DRAFT]}


def _split_threads(hw: Hardware) -> int | None:
    """A good number of threads for a model that is only partly on the GPU."""
    return (max(1, hw.fast_cores - 2) if hw.fast_cores > 3 else hw.fast_cores) or None


def fmt_day(when: str) -> str:
    """The local date of a saved time, such as "Dec 27, 2026"."""
    day = datetime.strptime(when, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).astimezone()
    return f"{day:%b} {day.day}, {day.year}"


def _trial(t: dict) -> dict:
    return {"why": str(t["why"]), "options": clean(t["options"]), "error": t["error"] and str(t["error"]),
            **{k: None if t.get(k) is None else float(t[k]) for k in ("speed", "read_speed", "gpu_percent")},
            "runs": int(t.get("runs") or 1)}


def measurement(result: dict, size_bytes: int, hw: Hardware) -> dict:
    """What to remember about an auto-tune: the best trial, and all it tried."""
    best = result["best"]
    return {"options": best["options"], "speed": best["speed"], "gpu_percent": best["gpu_percent"],
            "trials": [_trial(t) for t in result["trials"]], "use": result.get("use"),
            "when": _now(), "size_bytes": size_bytes, "gpu_name": hw.gpu_name,
            "vram_bytes": hw.vram_bytes, "ram_bytes": hw.ram_bytes, "fast_cores": hw.fast_cores}


def fill_drafts(measured: dict[str, dict], full: dict[str, list[dict]], used: dict[str, dict]) -> bool:
    """Write down which draft tokens older results were made with: those stored in the model, as nothing changed them then."""
    changed = False
    for name, options in used.items():
        if options.get(DRAFT) is None:
            continue
        m = measured.get(name)
        for old in [*([m["options"], *(t["options"] for t in m["trials"])] if m else []),
                    *(r["options"] for r in full.get(name, ()))]:
            if DRAFT not in old:
                old[DRAFT] = options[DRAFT]
                changed = True
    return changed


def _outdated(name: str, m: dict, size_bytes: int, hw: Hardware, failures: list[tuple]) -> str:
    """Why an auto-tune result no longer counts, or "" if it does."""
    if not m["trials"]:  # saved before trials were kept, when split models were misjudged
        return "it came from an older version that could pick slow settings"
    if abs(m["size_bytes"] - size_bytes) > 1e6:  # changing a stored setting adds a few bytes
        return "the model has changed"
    if ((m["gpu_name"], m["vram_bytes"], m["fast_cores"]) != (hw.gpu_name, hw.vram_bytes, hw.fast_cores)
            or abs(m["ram_bytes"] - hw.ram_bytes) > 0.05 * hw.ram_bytes):  # varies a little by kernel
        return "the hardware has changed"
    mine = m["options"]
    for when, model, used in failures:
        if (model == name and when > m["when"] and used.get("num_gpu") == mine.get("num_gpu")
                and used.get("num_ctx", 0) <= mine.get("num_ctx", 0)):
            return "those settings later ran out of GPU memory"
    return ""


def recommend_all(models: list[tuple], hw: Hardware, out_dir: str, measured: dict[str, dict],
                  current: list[dict] | None = None, needs: dict[str, tuple] | None = None,
                  drafts: dict[str, int] | None = None) -> dict[str, Recommendation]:
    """Recommendations for (name, size, context length) models: measured, or else estimated.

    `needs`: model name -> (context it needs, its use). Without it, what the last auto-tune was asked for counts.
    `drafts`: model name -> draft tokens stored in it, for models that have them. An estimate keeps those.
    """
    failures = _memory_failures(out_dir, current)
    oom, found = find_oom(failures), {}
    for name, size_bytes, context_length in models:
        note, m = "", measured.get(name)
        need, use = (needs or {}).get(name, (None, None))
        need = need and min(need, context_length or need)
        if m:
            day = fmt_day(m["when"])
            problem = _outdated(name, m, size_bytes, hw, failures)
            if not problem:
                best = best_of(m["trials"], need, m["options"], use) if need else m
                if best and need and need not in tested_sizes(m):
                    # More context than needed says nothing about the needed size, unless it cost no speed at all.
                    rank = ranking(m["trials"], use)
                    if rank(best) < CLOSE * max(map(rank, m["trials"])):
                        best = None
                if best:
                    reading = f", reading {best['read_speed']:,.0f}" if best.get("read_speed") else ""
                    found[name] = Recommendation(
                        best["options"], f"Measured: {best['speed']:.1f} tok/s{reading} with auto-tune on {day}.",
                        best["speed"], best["gpu_percent"], True)
                else:
                    start = options_for(need, None, m, hw, use)
                    found[name] = Recommendation(
                        {k: v for k, v in start.items() if v is not None}, f"Not tuned yet for the {need:,} of context it "
                        "needs. Until then this builds on what was best with another size.", counts=True)
                continue
            note = f" The auto-tune result of {day} is not used because {problem}. Run it again."
        options, reason = recommend(name, size_bytes, context_length, hw, oom, need)
        if options and (drafts or {}).get(name) is not None:
            options[DRAFT] = drafts[name]
        found[name] = Recommendation(
            options, (f"Estimate from your hardware. {reason}" if options else reason) + note)
    return found


def load_measured(path: str) -> dict[str, dict]:
    """Saved auto-tune results. Unreadable ones are left out; they can be measured again."""
    try:
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
        items = list(saved.items())
    except (OSError, ValueError, AttributeError):
        return {}
    found = {}
    for name, m in items:
        try:
            datetime.strptime(m["when"], "%Y%m%dT%H%M%SZ")
            found[name] = {"options": clean(m["options"]), "when": m["when"],
                           "trials": [_trial(t) for t in m.get("trials") or []],
                           "use": m.get("use") if m.get("use") in USES else None,
                           "speed": float(m["speed"]), "gpu_name": str(m["gpu_name"]),
                           "gpu_percent": None if m["gpu_percent"] is None else float(m["gpu_percent"]),
                           **{k: int(m[k]) for k in ("size_bytes", "vram_bytes", "ram_bytes", "fast_cores")}}
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return found


def save_measured(path: str, measured: dict[str, dict]) -> None:
    _write_json(path, dict(sorted(measured.items())))


def _write_json(path: str, data: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def create_tuned_model(host: str, source: str, new_name: str, options: dict) -> None:
    create_model(host, new_name, source, let_ollama_decide(host, source, options))


# ---- auto-tune: find the fastest settings for one model by trying them ----

TRIAL_PROMPTS = {"medium", "code"}  # long enough replies to time reliably
TRIAL_RUNS = 2
CLOSE = 0.97  # within 3% counts as equally fast
RIVAL = 0.90  # tests at least this good compared with the best are close enough to do again
READ_LINES, READ_CONTEXT = 60, 3000  # log lines to time reading with, about 1,500 tokens, and the context that takes


class Step(NamedTuple):
    """One test an auto-tune plans to do."""
    id: str
    why: str
    options: dict
    later: str = ""     # what is only known once earlier tests are done, or "" if nothing
    mine: bool = False  # added by the user, so done even where it is unlikely to help

    def text(self) -> str:
        return " ".join(text for text in (describe(self.options) if self.options else "", self.later) if text)


def _key(options: dict) -> tuple:
    return tuple(sorted(options.items()))


def plan(model: ModelInfo, hw: Hardware, context: int, current: dict | None = None,
         up_to: int | None = None, gpu: bool = True, threads: bool = True, extra=()) -> list[Step]:
    """The tests auto-tune would do, in order.

    `up_to` also tries every common context size up to that one (0: no other); None tries twice the
    context. `gpu` and `threads` choose what is varied. `extra` holds the user's own values, as
    ("num_gpu", "num_thread" or "draft_num_predict", value).
    """
    limit = model.context_length or 1048576
    context = min(context, limit)
    draft = (current or {}).get(DRAFT)  # None: the model has no part that guesses ahead
    kept = {} if draft is None else {DRAFT: draft}
    base = {"num_ctx": context, **kept}
    steps: list[Step] = []

    def add(name: str, why: str, options: dict, later: str = "", mine: bool = False):
        same = not later and any(not s.later and s.options == options for s in steps)
        if not same and all(s.id != name for s in steps):
            steps.append(Step(name, why, options, later, mine))

    # 1. The user's settings, and where the model runs.
    if set(current or ()) - {DRAFT}:
        add("own", "Your current settings", dict(current))
    add("auto", "Ollama decides", base)
    may_fit = 0 < model.size_bytes < hw.vram_bytes
    if hw.vram_bytes and gpu:
        if may_fit:
            add("gpu:99", "All on the GPU", {**base, "num_gpu": 99})
        add("more", "More on the GPU", base, "gpu=a few more")
        add("gpu:0", "CPU only", {**base, "num_gpu": 0}, mine=("num_gpu", 0) in extra)
    for key, value in extra:
        if key == "num_gpu":
            add(f"gpu:{value}", f"{value} GPU layers", {**base, "num_gpu": value}, mine=True)
    # 2. CPU threads.
    own = [value for key, value in extra if key == "num_thread"]
    usual = [max(1, hw.fast_cores - n) for n in (0, 2, 4)] if threads and hw.fast_cores else []
    for count in [*usual, *own]:
        add(f"threads:{count}", f"{count} CPU threads", {**base, "num_thread": count},
            "+ best GPU", count in own)
    if hw.vram_bytes and gpu and usual:
        add("both", "More on the GPU", base, "gpu=a few more + best threads")
    # 3. Words guessed ahead.
    if draft is not None:
        mine = [value for key, value in extra if key == DRAFT]
        for count in [n for n in (*DRAFTS, 0) if n != draft] + mine:
            add(f"draft:{count}", f"{count} draft tokens" if count else "No draft tokens", {**base, DRAFT: count},
                "+ best so far", count in mine)
    # 4. More context, in case that costs nothing.
    sizes = ([context * 2] if up_to is None
             else [*(c for c in CONTEXTS if context < c < up_to), *([up_to] if up_to > context else [])])
    for size in sizes:
        if size <= limit:
            add(f"ctx:{size}", "Twice the context" if up_to is None else f"{size:,} context",
                {**base, "num_ctx": size}, "+ best so far")
            if may_fit and usual:
                add(f"share:{size}", f"{size:,}, shared with CPU",
                    {**base, "num_ctx": size, "num_thread": _split_threads(hw)}, "if needed")
    # 5. Is the result real? One test can be off by a few percent, and short texts don't fill the memory.
    add("again:1", "Best, once more", {}, "best so far, if another is close")
    add("again:2", "Second best, once more", {}, "second best, if it is close")
    add("full:1", "Fill the whole context", {}, "best of all")
    add("full:2", "The same with the next", {}, "next best, if that fails")
    return steps


def best_of(trials: list[dict], context: int, current: dict | None = None, use: str | None = None) -> dict | None:
    """The trial to recommend for this use among those with at least this much context.

    Among those about as fast as the fastest: most context, then the current settings.
    """
    def size(trial: dict) -> int:
        return trial["options"].get("num_ctx", 0)
    worked = [t for t in trials if t["speed"] and size(t) >= context]
    if not worked:
        return None
    rank = ranking(worked, use)
    top = max(map(rank, worked))
    close = [t for t in worked if rank(t) >= CLOSE * top]
    winner = max(close, key=lambda t: (size(t), rank(t)))
    mine = next((t for t in close if t["options"] == current), None)
    return mine if mine and size(mine) >= size(winner) else winner


def with_earlier(result: dict, earlier: list[dict], context: int, current: dict | None = None,
                 use: str | None = None) -> dict:
    """Add tests from an earlier auto-tune that were not done again, and choose the best of all."""
    done = {_key(t["options"]) for t in result["trials"]}
    trials = result["trials"] + [t for t in earlier if _key(t["options"]) not in done]
    return {**result, "trials": trials, "best": best_of(trials, context, current, use)}


def _reading_speed(host: str, name: str, options: dict, timeout: float, should_stop) -> float | None:
    """Tokens per second at which a loaded model reads. The text is new each time, as Ollama remembers what it read."""
    prompt = "\n".join([f"Log {random.randrange(10**9)}", *log_lines(random.Random(), READ_LINES), "Reply with OK."])
    return generate(host, name, prompt, timeout=timeout, should_stop=should_stop, options={
        **let_ollama_decide(host, name, options), "temperature": 0, "num_predict": 1}).prompt_eval_tokens_per_sec


def _reject(trials: list[dict], options: dict, error: str) -> None:
    """These settings failed with a full context, so tests that need at least as much memory don't count either."""
    size, layers = options.get("num_ctx", 0), options.get("num_gpu")
    for t in trials:
        other = t["options"].get("num_gpu")
        as_big = t["options"].get("num_ctx", 0) >= size and (
            other is None if layers is None else other is not None and other >= layers)
        if t["options"] == options or "memory" in error.lower() and as_big:
            t.update(speed=None, error=f"with a full context: {error}")


def autotune(host: str, model: ModelInfo, hw: Hardware, context: int, current: dict | None = None,
             timeout: float = 180.0, on_step=None, should_stop=None, skip=(), use: str | None = None, **chosen) -> dict:
    """Do the tests of plan(..., **chosen), except the step ids in `skip`.

    Returns {"trials": [...], "best": trial or None, "use": use, "full": results of full_context.run}.
    Nothing is saved. Raises Cancelled if stopped. `use` is a key of USES and decides which speed counts.
    `on_step(id, state, detail)` reports progress: "running" with the settings, "done" with the
    trial, or "skipped" with the reason.
    """
    from . import full_context  # which needs this module
    context = min(context, model.context_length or 1048576)
    if DRAFT not in (current or {}):  # not known for a model that was just installed
        try:
            draft = draft_of(show_model(host, model.name))
        except (OllamaError, ValueError, TypeError, AttributeError):
            draft = None
        current = {**(current or {}), **({} if draft is None else {DRAFT: draft})}
    trials: dict[tuple, dict] = {}
    report = on_step or (lambda *_: None)

    def attempt(step: Step, options: dict) -> dict:
        options = {k: v for k, v in options.items() if v is not None}
        same = trials.get(_key(options))
        if same:
            report(step.id, "skipped", f"same as “{same['why']}”")
            return same
        report(step.id, "running", options)
        trial = {"why": step.why, **measure(options)}
        trials[_key(options)] = trial
        report(step.id, "done", dict(trial))
        return trial

    def in_memory() -> dict:
        try:
            return loaded_models(host, {model.name: model.size_bytes})
        except (OllamaError, ValueError, TypeError, AttributeError):
            return {}

    def measure(options: dict) -> dict:
        before = in_memory()
        result = run_model(host, model, runs=TRIAL_RUNS, timeout=timeout, prompt_filter=TRIAL_PROMPTS,
                           tuning=options, should_stop=should_stop)
        error = result["error"] or next((p["error"] for p in result["prompts"] if p["error"]), None)
        reading = None
        if not error and options.get("num_ctx", 0) >= READ_CONTEXT:
            try:
                reading = _reading_speed(host, model.name, options, timeout, should_stop)
            except Cancelled:
                raise
            except OllamaError as e:
                error = str(e)
        after = in_memory()
        if (not error or after) and used_by_others(model.name, options.get("num_ctx"), before, after):
            raise OllamaError("Another program used Ollama during the test, so the speeds can't be trusted. Close it, "
                              "or wait until it is done, and start again.")
        return {"options": options, "error": error, "read_speed": reading, "runs": 1,
                "speed": None if error else aggregate_model(result)["overall_median_tokens_per_sec"],
                "gpu_percent": gpu_percent(result["memory"])}

    def finalists() -> list[dict]:
        """The best so far and the one that comes closest, if that is close enough to be a matter of luck."""
        found = list(trials.values())
        first, rank = best_of(found, context, current, use), ranking(found, use)
        others = [t for t in found if first and t is not first and t["speed"]
                  and t["options"].get("num_ctx", 0) >= context and rank(t) >= RIVAL * rank(first)]
        return [first, max(others, key=rank)] if others else []

    def again(step: Step, trial: dict) -> None:
        """Do a test once more and go by the average."""
        report(step.id, "running", trial["options"])
        new = measure(trial["options"])
        report(step.id, "done", {"why": step.why, **new})
        if new["error"]:
            trial.update(speed=None, error=new["error"])
            return
        for key in ("speed", "read_speed"):
            if trial[key] and new[key]:
                trial[key] = (trial[key] + new[key]) / 2
        trial["runs"] = 2

    def fill(step: Step, trial: dict) -> None:
        """Check settings with a full context, and drop them if they can't do it."""
        options = trial["options"]
        report(step.id, "running", options)
        result = full_context.run(host, model, options, should_stop=should_stop)
        full.append(result)
        error = result["error"] or (f"Ollama gave only {result['context']:,}"
                                    if result["context"] < options.get("num_ctx", 0) else None)
        text, tag = full_context.verdict(result)
        report(step.id, "done", {"options": options, "speed": None if error else result["reply_speed"],
                                 "read_speed": result["read_speed"], "gpu_percent": result["gpu_percent"],
                                 "error": error, "status": text, "tag": tag})
        if error:
            rejected.append(options)
            _reject(list(trials.values()), options, error)

    def start() -> dict | None:
        """What the next group builds on: the fastest so far with the context the user asked for."""
        tried = [t for t in trials.values() if t["options"].get("num_ctx", 0) >= context]
        if not tried:  # the user left out all tests of where the model runs
            return {"options": {"num_ctx": context, **{k: v for k, v in current.items() if k == DRAFT}}, "gpu_percent": None}
        return max((t for t in tried if t["speed"]), key=ranking(tried, use), default=None)

    def whole(trial: dict) -> bool:
        return (trial["gpu_percent"] or 0) >= 99.5

    def more_layers(auto: dict | None) -> tuple[int | None, str]:
        """(GPU layers to try, or None and why not), going by what Ollama chose by itself."""
        if not auto:
            return None, "needs the “Ollama decides” test"
        if auto["error"]:
            return None, "“Ollama decides” failed"
        if whole(auto):
            return None, "already all on the GPU"
        if auto["gpu_percent"] is None:
            return None, "Ollama did not say how much is on the GPU"
        if not auto["gpu_percent"]:
            return None, "Ollama put nothing on the GPU"
        try:
            layers = block_count(host, model.name)
        except (OllamaError, ValueError):
            layers = None
        if not layers:
            return None, "number of layers unknown"
        more = round(layers * auto["gpu_percent"] / 100) + max(1, round(layers * 0.08))
        return (more, "") if more < layers else (None, "no more layers to add")

    auto = more = base = before = None
    full, rejected, last_two = [], [], None
    group, largest, tried = "", 0, []
    for step in plan(model, hw, context, current, **chosen):
        kind, _, number = step.id.partition(":")
        if kind in ("again", "full"):
            if step.id in skip:
                continue
            reason = ""
            if kind == "again":
                last_two = finalists() if last_two is None else last_two
                trial = last_two[int(number) - 1] if last_two else None
                reason = "" if trial else "no other comes close"
            else:
                trial = best_of(list(trials.values()), context, current, use)
                if number == "2" and not rejected:
                    reason = "not needed"
                elif not trial:
                    reason = "nothing has worked"
                elif trial["options"].get("num_ctx", 0) < full_context.SMALLEST:
                    reason = "the context is too small for this"
            if reason:
                report(step.id, "skipped", reason)
            else:
                (again if kind == "again" else fill)(step, trial)
            continue
        now = "context" if kind in ("ctx", "share") else "threads" if kind in ("threads", "both") else kind if kind == "draft" else "place"
        if now != group:
            group, base = now, start()
            largest = base["options"].get("num_ctx", 0) if base else 0
        if kind == "ctx":
            tried = []
        if step.id in skip:
            continue
        options, reason = dict(step.options), ""
        if kind == "more":
            layers, reason = more_layers(auto)
            options["num_gpu"] = layers
        elif step.id == "gpu:0" and auto and whole(auto) and not step.mine:
            reason = "it fits on the GPU"
        elif now != "place" and not base and not tried:
            reason = "a smaller size failed" if before else "nothing has worked so far"
        elif kind == "both":
            base = start()  # with the best number of threads
            if not (more and more["speed"]):
                reason = "more on the GPU did not work" if more else "nothing more to put there"
            elif not base or base["options"].get("num_gpu") is not None:
                reason = "the best so far has its own GPU layers"
            else:
                options = {**base["options"], "num_gpu": more["options"]["num_gpu"]}
        elif kind == "threads":
            if whole(base) and not step.mine:
                reason = "no effect, all on the GPU"
            options = {**base["options"], "num_thread": options["num_thread"]}
        elif kind == "draft":
            options = {**base["options"], DRAFT: options[DRAFT]}
        elif kind == "ctx":
            if options["num_ctx"] <= largest:
                reason = "the best so far has this much"
            options = {**base["options"], "num_ctx": options["num_ctx"]}
        elif kind == "share" and not (tried and whole(before) and (tried[0]["error"] or not whole(tried[0]))):
            reason = "not needed"
        if reason:
            report(step.id, "skipped", reason)
            continue
        trial = attempt(step, options)
        if kind == "auto":
            auto = trial
        elif kind == "more":
            more = trial
        elif now == "context":
            if kind == "ctx":
                before = base
            tried.append(trial)
            base = max((t for t in tried if t["speed"]), key=ranking(tried, use), default=None)
    found = list(trials.values())
    return {"trials": found, "best": best_of(found, context, current, use), "use": use, "full": full}
