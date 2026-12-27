"""Model release dates for the reports.

Ollama does not expose a release date (its `modified_at` is the local download
date). Announced dates are listed below; for any other model we fall back to
the creation date of the Hugging Face repo named in the model's own metadata.
That can be days or weeks off the announcement, so it is prefixed with "~".
"""
from __future__ import annotations

import json
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from .ollama_client import _request_json

# (model, size tag prefix) -> announced release date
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
