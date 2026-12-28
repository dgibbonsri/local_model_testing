"""Facts Ollama does not report: release dates, who made a model, and in which country.

Its `modified_at` is only the local download date. Announced dates are listed below; for any
other model the creation date of the Hugging Face repo named in the model's own metadata is
used. That can be days or weeks off, so it is prefixed with "~".

Developers are matched on the model name. Community fine-tunes are attributed to the
developer of the original model.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from .ollama_client import _request_json

# ---- developer and country ----

_DEVELOPERS = [
    ("Alibaba (Qwen)", "China", "qwen qwq codeqwen"),
    ("DeepSeek", "China", "deepseek"),
    ("Zhipu AI / Z.ai", "China", "glm chatglm codegeex"),
    ("Moonshot AI", "China", "kimi"),
    ("MiniMax", "China", "minimax"),
    ("Xiaomi", "China", "mimo"),
    ("01.AI", "China", "yi"),
    ("OpenBMB", "China", "minicpm"),
    ("Shanghai AI Lab", "China", "internlm"),
    ("OpenAI", "USA", "gpt-oss gptoss"),
    ("Google", "USA", "gemma codegemma shieldgemma embeddinggemma functiongemma medgemma translategemma"),
    ("Meta", "USA", "llama codellama muse"),
    ("Microsoft", "USA", "phi"),
    ("IBM", "USA", "granite"),
    ("NVIDIA", "USA", "nemotron"),
    ("Thinking Machines Lab", "USA", "inkling"),
    ("Liquid AI", "USA", "lfm"),
    ("Prism ML", "USA", "bonsai"),
    ("Allen Institute for AI", "USA", "olmo"),
    ("Mistral AI", "France", "mistral mixtral ministral magistral codestral devstral mathstral"),
    ("Cohere", "Canada", "command-r command-a command aya"),
    ("Technology Innovation Institute", "United Arab Emirates", "falcon"),
    ("LG AI Research", "South Korea", "exaone"),
    ("Upstage", "South Korea", "solar"),
]
_PREFIXES = [(re.compile(re.escape(p) + r"(?![a-z])"), dev, country)
             for dev, country, prefixes in _DEVELOPERS for p in prefixes.split()]


# Models that one company made from another's: name prefix -> (original, its country).
_BASED_ON = {
    "bonsai-2:27b": ("Alibaba's Qwen 3.8", "China"),
    "bonsai-2:": ("Alibaba's Qwen 3.5", "China"),
    "mimo-v2.6:9b": ("Alibaba's Qwen 3.5", "China"),
    "nemotron-3.5-bolt:e": ("Google's Gemma 4", "USA"),
}


def based_on(name: str) -> tuple[str, str] | None:
    """(original model, country of its developer) if a model was made from another's."""
    name = name.lower()
    return next((base for prefix, base in _BASED_ON.items() if name.startswith(prefix)), None)


def countries(name: str) -> list[str]:
    """Countries behind a model: its developer's, then that of the model it was made from."""
    base = based_on(name)
    found = [lookup_origin(name)[1], base[1] if base else None]
    return list(dict.fromkeys(c for c in found if c))


def lookup_origin(name: str, family: str | None = None) -> tuple[str | None, str | None]:
    """Return (developer, country), or (None, None) when unknown."""
    candidates = [name.lower().rsplit("/", 1)[-1]]
    # Many unrelated models use the "llama" architecture, so it proves nothing.
    if family and family.lower() != "llama":
        candidates.append(family.lower())
    for text in candidates:
        for pattern, dev, country in _PREFIXES:
            if pattern.match(text):
                return dev, country
    return None, None


# ---- release dates ----

# (model, size tag prefix) -> announced release date, "~" if approximate
KNOWN = {
    ("gpt-oss", "20b"): "2025-08-05",
    ("gpt-oss", "120b"): "2025-08-05",
    ("qwen3.5", "0.8b"): "2026-03-02",
    ("qwen3.5", "2b"): "2026-03-02",
    ("qwen3.5", "4b"): "2026-03-02",
    ("qwen3.5", "9b"): "2026-03-02",
    ("gemma4", "e2b"): "2026-04-02",
    ("gemma4", "e4b"): "2026-04-02",
    ("gemma4", "26b"): "2026-04-02",
    ("gemma4", "31b"): "2026-04-02",
    ("gemma4", "12b"): "2026-06-03",
    ("inkling-2-mini", "26b"): "2026-11-20",
    ("qwen4", "latest"): "2026-12-04",
    ("muse-glimmer-1.5", "30b"): "2026-12-18",
    ("qwen3.8", "27b"): "2026-08-14",
    ("qwen3.6", "35b"): "2026-04-16",
    ("nemotron-3.5-super", "120b"): "2026-10-15",
    ("mistral-5-nano", "latest"): "2026-12-17",
    ("qwen3-coder", "30b"): "2025-07-31",
    ("lfm2.5", "24b"): "2026-10-13",
    ("lfm2.5", "8b"): "~2026-05-27",
    ("nemotron-3.5-lightning", "30b"): "2026-08-11",
    ("glm-4.7-flash", "latest"): "2026-01-19",
    ("bonsai-2", "27b"): "2026-09-17",
    ("bonsai-2", "9b"): "2026-10-16",
    ("bonsai-2", "4b"): "~2026-10",
    ("devstral-small-2", "24b"): "2025-12-09",
    ("ministral-3", "3b"): "2025-12-02",
    ("ministral-3", "8b"): "2025-12-02",
    ("ministral-3", "14b"): "2025-12-02",
    ("mimo-v2.6", "9b"): "2026-09-22",
    ("nemotron-3.5-bolt", "e4b"): "~2026-10-23",
    ("nemotron-3.5-bolt", "e2b"): "~2026-11-18",
    ("granite4.2", "3b"): "2026-08-25",
    ("granite4.2", "8b"): "2026-08-25",
    ("granite4.2", "30b"): "2026-08-25",
    ("lfm3-vl", "2b"): "2026-10-27",
    ("lfm3", "1.7b"): "2026-10-27",
    ("llama4", "16x17b"): "2025-04-05",
    ("llama3.3", "70b"): "2024-12-06",
    ("llama3.2", "3b"): "2024-09-25",
    ("llama3.1", "8b"): "2024-07-23",
    ("medgemma2", "26b"): "~2026-12-03",
    ("medgemma2", "e4b"): "~2026-12-03",
    ("nemotron3", "33b"): "2026-04-28",
    ("nemotron-3-nano", "4b"): "~2026-03-07",
    ("olmo-3.1", "32b"): "~2025-12-10",
    ("olmo-3", "7b"): "~2025-11-19",
    ("phi4", "14b"): "2024-12-12",
    ("phi4-mini", "3.8b"): "~2025-02-26",
    ("lfm2.5-thinking", "1.2b"): "~2026-01-16",
    ("mistral", "7b"): "~2024-05-22",
    ("mistral-nemo", "12b"): "2024-07-18",
    ("magistral", "24b"): "~2025-06-10",
    ("mistral-small3.2", "24b"): "2025-06-20",
    ("phi4-reasoning", "14b"): "2025-04-30",
    ("translategemma", "12b"): "~2026-01-12",
    ("gemma3", "27b"): "2025-03-12",
    ("gemma3", "1b"): "2025-03-12",
}

_HF_REPO = re.compile(r"^https://huggingface\.co/([\w.-]+/[\w.-]+)")


def known_release_date(name: str) -> str | None:
    base, _, tag = name.lower().partition(":")
    return KNOWN.get((base, tag.split("-")[0]))


def _lookup(host: str, name: str, timeout: float) -> str | None:
    known = known_release_date(name)
    if known:
        return known
    try:
        body, _ = _request_json("POST", f"{host}/api/show", {"model": name}, timeout)
        info = json.loads(body).get("model_info") or {}
        # The license link points at the model itself; base_model may be its parent.
        for key in ("general.license.link", "general.base_model.0.repo_url"):
            match = _HF_REPO.match(str(info.get(key) or ""))
            if match:
                repo = urllib.parse.quote(match.group(1))
                body, _ = _request_json("GET", f"https://huggingface.co/api/models/{repo}",
                                        timeout=timeout)
                created = json.loads(body).get("createdAt")
                if created:
                    return "~" + created[:10]
    except Exception:  # offline, gated repo, etc. - never fail a report over this
        pass
    return None


def add_release_dates(results: list[dict], host: str, timeout: float = 5.0) -> None:
    """Set result["release_date"] on every model result that lacks one."""
    todo = [r for r in results if not r.get("release_date")]
    with ThreadPoolExecutor(max_workers=8) as pool:
        dates = pool.map(lambda r: _lookup(host, r["model"], timeout), todo)
        for result, date in zip(todo, dates):
            result["release_date"] = date
