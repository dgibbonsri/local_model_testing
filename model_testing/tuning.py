"""Per-model tuning: option definitions, hardware detection, recommendations."""
from __future__ import annotations

import glob
import json
import os
import subprocess
import sys
import urllib.parse
from dataclasses import dataclass

from .ollama_client import _request_json

# key, label, minimum, maximum, explanation
OPTIONS = [
    ("num_ctx", "Context (tokens)", 512, 1048576,
     "How much text the model can keep in view. Smaller uses less memory, which leaves "
     "more room for the model on the GPU. Too small and long chats or files get cut off."),
    ("num_gpu", "GPU layers", 0, 999,
     "How many model layers go on the GPU. 99 = all of them (fastest, but fails if they "
     "do not fit), 0 = CPU only. Blank lets Ollama decide."),
    ("num_thread", "CPU threads", 1, 512,
     "CPU threads for the part of the model not on the GPU. More is not always faster: "
     "slow efficiency cores can hold the others back."),
]
_LIMITS = {key: (label, lo, hi) for key, label, lo, hi, _ in OPTIONS}

HOW_TO = """\
IN THIS APP
On "Per model", pick a model, type values (blank = default) and click Apply, or click
"Use recommended". "Auto-tune" finds the fastest settings by trying them. Benchmarks use these settings while "My tuning settings" is ticked on
the Run page. They are saved in tuning.json and do not affect other programs.
To check a setting really helps: run a benchmark with it, then without, and compare
the two runs under "All benchmarks" on the Results page.

EVERYWHERE, FOR ONE MODEL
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
Open "Server settings" above to see each one and copy its command.
"""


@dataclass
class Hardware:
    gpu_name: str = ""
    vram_bytes: int = 0
    ram_bytes: int = 0
    fast_cores: int = 0

    def describe(self) -> str:
        gpu = (f"{self.gpu_name} ({self.vram_bytes / 2**30:.0f} GB)" if self.vram_bytes
               else "no NVIDIA GPU detected")
        ram = f"{self.ram_bytes / 2**30:.0f} GB" if self.ram_bytes else "unknown"
        return f"GPU: {gpu}   |   RAM: {ram}   |   Main CPU cores: {self.fast_cores or 'unknown'}"


def _fast_cores() -> int:
    """Physical cores, leaving out low-power cores under 60% of the top clock."""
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
        return sum(1 for freq in cores.values() if freq >= 0.6 * top)
    return max(1, (os.cpu_count() or 2) // 2)


def detect_hardware() -> Hardware:
    hw = Hardware(fast_cores=_fast_cores())
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        name, mib = out.strip().splitlines()[0].rsplit(",", 1)
        hw.gpu_name, hw.vram_bytes = name.strip(), int(mib) * 2**20
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        pass
    hw.ram_bytes = _ram_bytes()
    return hw


def _ram_bytes() -> int:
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
            return status.total if ok else 0
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, OSError, ValueError):
        return 0


def fit_note(size_bytes: int, hw: Hardware) -> tuple[bool, str]:
    """(will it fit at all?, what to expect) for a model of this size on this computer."""
    gb = size_bytes / 1e9
    if hw.ram_bytes and size_bytes > 0.85 * (hw.ram_bytes + hw.vram_bytes):
        return False, f"{gb:.1f} GB is too big for this computer. It would fail or be extremely slow."
    if hw.vram_bytes and size_bytes + 0.6e9 <= hw.vram_bytes:
        return True, f"{gb:.1f} GB. It should fit on the GPU, so it should be fast."
    if hw.vram_bytes:
        return True, f"{gb:.1f} GB. Bigger than the GPU's memory, so part of it runs on the CPU."
    return True, f"{gb:.1f} GB. It will run on the CPU."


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
    names = {"num_ctx": "ctx", "num_gpu": "gpu", "num_thread": "threads"}
    return " ".join(f"{names[k]}={options[k]}" for k in names if k in (options or {})) or "default"


def describe_server(settings: dict | None) -> str:
    """Short form of the Ollama server settings saved with a benchmark."""
    if settings is None:
        return "not recorded"
    names = {"OLLAMA_FLASH_ATTENTION": "flash", "OLLAMA_KV_CACHE_TYPE": "kv",
             "OLLAMA_CONTEXT_LENGTH": "ctx", "OLLAMA_NUM_PARALLEL": "parallel",
             "OLLAMA_MAX_LOADED_MODELS": "max models", "OLLAMA_KEEP_ALIVE": "keep"}
    return " ".join(f"{names[k]}={settings[k]}" for k in names if k in settings) or "default"


def find_oom(out_dir: str, current: list[dict] | None = None) -> dict[str, set]:
    """Models that ran out of GPU memory, and how.

    Each set holds "auto" (Ollama chose the GPU layers) and/or the context sizes
    that failed with GPU layers set by hand (0 = context left at the default).

    Looks at saved benchmarks plus `current`, the results of a benchmark not yet saved.
    """
    found: dict[str, set] = {}
    benchmarks = [current or []]
    for path in glob.glob(os.path.join(glob.escape(out_dir), "*", "results.json")):
        try:
            with open(path, encoding="utf-8") as f:
                benchmarks.append(json.load(f)["models"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    for models in benchmarks:
        try:
            for m in models:
                errors = [m.get("error")] + [p.get("error") for p in m.get("prompts") or []]
                if any("out of memory" in (e or "").lower() for e in errors):
                    used = m.get("tuning") or {}
                    layers = used.get("num_gpu")
                    if layers != 0:
                        found.setdefault(m["model"], set()).add(
                            "auto" if layers is None else used.get("num_ctx", 0))
        except (KeyError, TypeError, AttributeError):
            continue
    return found


def recommend(name: str, size_bytes: int, context_length: int | None,
              hw: Hardware, oom: dict[str, set]) -> tuple[dict, str]:
    """Rule-of-thumb starting point: (options, reason)."""
    gb, vram, ram = size_bytes / 1e9, hw.vram_bytes, hw.ram_bytes
    threads = max(1, hw.fast_cores - 2) if hw.fast_cores > 3 else max(1, hw.fast_cores)
    limit = context_length or 1048576
    failed = oom.get(name, set())

    if not size_bytes:
        return {}, "Model size unknown, so no recommendation."
    if ram and size_bytes > 0.85 * (ram + vram):
        return {}, f"Too big for this computer ({gb:.1f} GB). Choose a smaller model."
    # Room needed beyond the weights: about 0.6 GB at 8K context, 0.9 GB at 16K.
    # Some models need more, so go below any context that already ran out of memory.
    if vram and "auto" not in failed and size_bytes + 0.6e9 <= vram:
        ctx = min(16384 if size_bytes + 0.9e9 <= vram else 8192, limit)
        too_big = min((c for c in failed if c), default=None)
        while too_big and ctx >= too_big:
            ctx //= 2
        if ctx >= min(4096, limit):
            reason = "Should fit entirely on the GPU, which is much faster than sharing with the CPU."
            if too_big:
                reason += f" Context lowered because {too_big} ran out of GPU memory."
            return {"num_ctx": ctx, "num_gpu": 99}, reason
    options = {"num_ctx": min(8192, limit), "num_thread": threads}
    if "auto" in failed:
        options["num_gpu"] = 0
        return options, ("Ran out of GPU memory in an earlier benchmark. CPU only should load, but "
                         "slowly; a smaller model is a better choice.")
    if not vram:
        return options, "Runs on the CPU. Leaves two main cores free, which is often fastest."
    if failed:
        return options, ("Ran out of GPU memory with GPU layers set by hand. Leave that blank so "
                         "Ollama splits the model between GPU and CPU.")
    return options, ("Too big for the GPU alone, so it is split with the CPU. A smaller context "
                     "and fewer threads usually help.")


def load_tuning(path: str) -> dict[str, dict]:
    try:
        with open(path, encoding="utf-8") as f:
            return {str(name): clean(opts) for name, opts in json.load(f).items()}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, AttributeError) as e:
        raise ValueError(f"Could not read {path}: {e}") from e


def save_tuning(path: str, tuning: dict[str, dict]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({n: o for n, o in sorted(tuning.items()) if o}, f, indent=2)
    os.replace(tmp, path)


def create_tuned_model(host: str, source: str, new_name: str, options: dict) -> None:
    _request_json("POST", f"{host}/api/create",
                  {"model": new_name, "from": source, "parameters": options, "stream": False},
                  timeout=120)
