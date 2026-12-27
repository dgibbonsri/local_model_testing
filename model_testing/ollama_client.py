"""Ollama HTTP API wrapper (stdlib only)."""
from __future__ import annotations

import json
import time
import urllib.request
import urllib.error
from dataclasses import dataclass, field


class OllamaError(Exception):
    pass


class Cancelled(Exception):
    """The user stopped the sweep."""


@dataclass
class ModelInfo:
    name: str
    family: str = ""
    parameter_size: str = ""
    quantization: str = ""
    context_length: int | None = None
    runner: str = ""
    size_bytes: int = 0
    capabilities: list[str] = field(default_factory=list)


@dataclass
class GenerateResult:
    text: str
    created_at: str = ""
    total_duration_ms: float = 0.0
    load_duration_ms: float = 0.0
    prompt_eval_count: int = 0
    prompt_eval_duration_ms: float = 0.0
    eval_count: int = 0
    eval_duration_ms: float = 0.0
    ttft_ms: float | None = None
    done_reason: str = ""

    @property
    def eval_tokens_per_sec(self) -> float | None:
        if self.eval_duration_ms > 0 and self.eval_count > 0:
            return round(self.eval_count / (self.eval_duration_ms / 1000.0), 2)
        return None

    @property
    def prompt_eval_tokens_per_sec(self) -> float | None:
        if self.prompt_eval_duration_ms > 0 and self.prompt_eval_count > 0:
            return round(self.prompt_eval_count / (self.prompt_eval_duration_ms / 1000.0), 2)
        return None

    @property
    def total_tokens_per_sec(self) -> float | None:
        if self.total_duration_ms > 0 and self.eval_count > 0:
            return round(self.eval_count / (self.total_duration_ms / 1000.0), 2)
        return None


def _request_json(method: str, url: str, payload: dict | None = None, timeout: float = 180.0):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace"), resp.status
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace") if e.fp else ""
        raise OllamaError(f"HTTP {e.code} from {url}: {body[:300]}") from e
    except urllib.error.URLError as e:
        raise OllamaError(f"Cannot reach Ollama at {url}: {e.reason}") from e


def list_models(host: str = "http://localhost:11434", timeout: float = 30.0) -> list[ModelInfo]:
    body, _ = _request_json("GET", f"{host}/api/tags", timeout=timeout)
    payload = json.loads(body)
    models: list[ModelInfo] = []
    for m in payload.get("models", []):
        d = m.get("details", {}) or {}
        models.append(ModelInfo(
            name=m.get("name") or m.get("model") or "",
            family=d.get("family") or "",
            parameter_size=d.get("parameter_size") or "",
            quantization=d.get("quantization_level") or "",
            context_length=d.get("context_length"),
            runner=d.get("runner") or "",
            size_bytes=int(m.get("size") or 0),
            capabilities=list(m.get("capabilities") or []),
        ))
    return models


def generate(host: str, model: str, prompt: str, timeout: float = 180.0,
             options: dict | None = None, should_stop=None) -> GenerateResult:
    """Stream a generation; capture TTFT from the first chunk.

    `should_stop` is polled between chunks; closing the stream makes Ollama stop too.
    """
    if should_stop and should_stop():
        raise Cancelled()
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": True,
        "think": False,
        "options": options or {},
    }
    url = f"{host}/api/generate"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")

    text_parts: list[str] = []
    ttft_ms: float | None = None
    final: dict = {}

    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw in resp:  # NDJSON stream
                if should_stop and should_stop():
                    raise Cancelled()
                raw = raw.strip()
                if not raw:
                    continue
                chunk = json.loads(raw)
                if ttft_ms is None and chunk.get("response"):
                    ttft_ms = (time.perf_counter() - t0) * 1000.0
                if chunk.get("response"):
                    text_parts.append(chunk["response"])
                if chunk.get("done"):
                    final = chunk
                    break
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace") if e.fp else ""
        raise OllamaError(f"HTTP {e.code} from {url}: {body[:300]}") from e
    except urllib.error.URLError as e:
        raise OllamaError(f"Cannot reach Ollama at {url}: {e.reason}") from e

    def ms(v):
        return round(v / 1e6, 1) if isinstance(v, (int, float)) else 0.0

    return GenerateResult(
        text="".join(text_parts),
        created_at=final.get("created_at", ""),
        total_duration_ms=ms(final.get("total_duration")),
        load_duration_ms=ms(final.get("load_duration")),
        prompt_eval_count=int(final.get("prompt_eval_count") or 0),
        prompt_eval_duration_ms=ms(final.get("prompt_eval_duration")),
        eval_count=int(final.get("eval_count") or 0),
        eval_duration_ms=ms(final.get("eval_duration")),
        ttft_ms=ttft_ms,
        done_reason=final.get("done_reason", ""),
    )
