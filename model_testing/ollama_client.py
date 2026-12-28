"""Ollama HTTP API wrapper (stdlib only)."""
from __future__ import annotations

import http.client
import json
import re
import time
import urllib.request
import urllib.error
from dataclasses import dataclass, field


class OllamaError(Exception):
    pass


class Cancelled(Exception):
    """The user stopped the benchmark."""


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
    except TimeoutError as e:
        raise OllamaError(f"no reply within {timeout:g} s") from e
    except (OSError, http.client.HTTPException) as e:
        raise OllamaError(f"connection to Ollama lost: {e or type(e).__name__}") from e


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
                if chunk.get("error"):
                    raise OllamaError(str(chunk["error"])[:300])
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
    except TimeoutError as e:
        raise OllamaError(f"no reply within {timeout:g} s") from e
    except (OSError, http.client.HTTPException) as e:
        raise OllamaError(f"connection to Ollama lost: {e or type(e).__name__}") from e

    if not final:
        raise OllamaError("the reply ended early")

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


def loaded_model(host: str, name: str) -> dict | None:
    """Where Ollama put a loaded model: total and GPU bytes, and its real context size."""
    body, _ = _request_json("GET", f"{host}/api/ps", timeout=10)
    for m in json.loads(body).get("models") or []:
        if name in (m.get("name"), m.get("model")):
            return {"size_bytes": m.get("size") or 0, "vram_bytes": m.get("size_vram") or 0,
                    "context_length": m.get("context_length")}
    return None


def block_count(host: str, name: str) -> int | None:
    """Number of layers in a model."""
    body, _ = _request_json("POST", f"{host}/api/show", {"model": name}, timeout=30)
    info = json.loads(body).get("model_info") or {}
    return next((v for k, v in info.items()
                 if k.endswith(".block_count") and isinstance(v, int)), None)


MODEL_NAME = re.compile(r"[A-Za-z0-9][\w.-]*(/[\w.-]+)*(:[\w.-]+)?")


def full_name(name: str) -> str:
    """Ollama adds :latest to names without a tag."""
    return name if ":" in name.rsplit("/", 1)[-1] else f"{name}:latest"


REGISTRY = "https://registry.ollama.ai"


def library_path(name: str) -> tuple[str, str]:
    """("library/qwen3.5", "4b") for "qwen3.5:4b". Raises OllamaError for other registries."""
    path, tag = full_name(name).rsplit(":", 1)
    parts = path.split("/")
    if len(parts) == 1:
        parts.insert(0, "library")
    # A dot in the first part of several means a website, such as hf.co/org/model.
    if len(parts) != 2 or "." in parts[0]:
        raise OllamaError(f"{name} is not in the Ollama library.")
    return "/".join(parts), tag


def fetch_manifest(name: str, timeout: float = 15.0) -> bytes:
    """The library's list of files for a model. Raises OllamaError if there is no such model."""
    path, tag = library_path(name)
    req = urllib.request.Request(
        f"{REGISTRY}/v2/{path}/manifests/{tag}",
        headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise OllamaError(f"There is no model called {name} in the Ollama library.") from e
        raise


def download_size(name: str) -> int | None:
    """Bytes to download for a model in the Ollama library, or None if that can't be read.

    Raises OllamaError if the library says there is no such model.
    """
    try:
        library_path(name)
    except OllamaError:
        return None  # another registry, which Ollama itself may still be able to use
    try:
        layers = json.loads(fetch_manifest(name)).get("layers") or []
        return sum(int(layer.get("size") or 0) for layer in layers) or None
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return None


def server_version(host: str) -> str:
    """Version of the Ollama server, or "" if unknown."""
    try:
        body, _ = _request_json("GET", f"{host}/api/version", timeout=10)
        return str(json.loads(body).get("version") or "")
    except (OllamaError, OSError, ValueError, AttributeError):
        return ""


def too_old(version: str, required: str) -> bool:
    """Is an Ollama version older than a model requires? False if either is unknown."""
    have, need = ([int(n) for n in re.findall(r"\d+", v.split("-")[0])] for v in (version, required))
    return bool(have and need) and have < need


def pull_model(host: str, name: str, on_progress=None, should_stop=None,
               timeout: float = 600.0, insecure: bool = False) -> None:
    """Download a model. `on_progress(status, done_bytes, total_bytes)` is called often.

    Stopping raises Cancelled; Ollama keeps what it has and resumes next time.
    """
    req = urllib.request.Request(f"{host}/api/pull", method="POST",
                                 data=json.dumps(
                                     {"model": name, "stream": True, "insecure": insecure}).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    layers: dict[str, tuple[int, int]] = {}
    status = ""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw in resp:
                if should_stop and should_stop():
                    raise Cancelled()
                if not raw.strip():
                    continue
                chunk = json.loads(raw)
                if chunk.get("error"):
                    raise OllamaError(str(chunk["error"])[:300])
                status = chunk.get("status") or status
                if chunk.get("digest") and chunk.get("total"):
                    layers[chunk["digest"]] = (chunk.get("completed") or 0, chunk["total"])
                if on_progress:
                    on_progress(status, sum(d for d, _ in layers.values()),
                                sum(t for _, t in layers.values()))
    except urllib.error.HTTPError as e:
        raise OllamaError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}") from e
    except (OSError, http.client.HTTPException) as e:
        raise OllamaError(f"The download was interrupted: {getattr(e, 'reason', e)}") from e
    if status != "success":
        raise OllamaError("The download ended early. Try again; it continues where it stopped.")


def delete_model(host: str, name: str) -> None:
    _request_json("DELETE", f"{host}/api/delete", {"model": name}, timeout=60)
