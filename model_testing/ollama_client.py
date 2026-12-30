"""Ollama HTTP API wrapper (stdlib only)."""
from __future__ import annotations

import contextlib
import functools
import http.client
import json
import re
import socket
import time
import urllib.parse
import urllib.request
import urllib.error
from dataclasses import dataclass, field


class OllamaError(Exception):
    pass


class Cancelled(Exception):
    """The user stopped the test."""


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
    thinking: str = ""  # some models think even when told not to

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


def direct(url: str) -> list:
    """What urllib's build_opener needs to leave out a proxy, which can't reach servers on this computer."""
    local = urllib.parse.urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1", "0.0.0.0")
    return [urllib.request.ProxyHandler({})] if local else []


def _request_json(method: str, url: str, payload: dict | None = None, timeout: float = 180.0):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    try:
        with _opener(url).open(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace"), resp.status
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace") if e.fp else ""
        raise OllamaError(f"HTTP {e.code} from {url}: {body[:300]}") from e
    except urllib.error.URLError as e:
        raise OllamaError(f"Cannot reach {url}: {e.reason}") from e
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


@functools.cache
def _https():
    """Made once, because it reads all certificates of the computer."""
    return urllib.request.HTTPSHandler()


def _opener(url: str, should_stop=None):
    """An opener for Ollama. It checks should_stop() while it waits for data, and then raises Cancelled.

    A model that loads or reads a long text sends nothing for minutes. Ollama stops when we hang up.
    """
    class Socket(socket.socket):
        def recv_into(self, *args):
            limit = self.gettimeout()
            end = None if limit is None else time.monotonic() + limit
            self.settimeout(0.3 if limit is None else min(0.3, limit))
            try:
                while True:
                    try:
                        return super().recv_into(*args)
                    except TimeoutError:
                        if should_stop():
                            raise Cancelled() from None
                        if end is not None and time.monotonic() >= end:
                            raise
            finally:
                self.settimeout(limit)

    class Connection(http.client.HTTPConnection):
        def connect(self):
            super().connect()
            limit = self.sock.gettimeout()
            self.sock = Socket(fileno=self.sock.detach())
            self.sock.settimeout(limit)

    class Handler(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(Connection, req)

    return urllib.request.build_opener(*([Handler] if should_stop else []), _https(), *direct(url))


def generate(host: str, model: str, prompt: str, timeout: float = 180.0,
             options: dict | None = None, should_stop=None, think: bool | str = False) -> GenerateResult:
    """Stream a generation; capture TTFT from the first chunk.

    `should_stop` is polled all the time, also while waiting; closing the stream makes Ollama stop too.
    """
    if should_stop and should_stop():
        raise Cancelled()
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": True,
        "think": think,
        "options": options or {},
    }
    url = f"{host}/api/generate"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")

    text_parts: list[str] = []
    thinking: list[str] = []
    ttft_ms: float | None = None
    final: dict = {}

    t0 = time.perf_counter()
    try:
        with _opener(url, should_stop).open(req, timeout=timeout) as resp:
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
                thinking.append(chunk.get("thinking") or "")
                if chunk.get("done"):
                    final = chunk
                    break
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace") if e.fp else ""
        raise OllamaError(f"HTTP {e.code} from {url}: {body[:300]}") from e
    except urllib.error.URLError as e:
        raise OllamaError(f"Cannot reach {url}: {e.reason}") from e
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
        thinking="".join(thinking),
    )


def loaded_model(host: str, name: str, file_bytes: int = 0) -> dict | None:
    """Where Ollama put a loaded model: total and GPU bytes, and its real context size."""
    return loaded_models(host, {name: file_bytes}).get(name)


def loaded_models(host: str, file_sizes: dict[str, int]) -> dict[str, dict]:
    """Where Ollama put each model that is in memory now, by name.

    Ollama's total leaves out weights the CPU reads straight from the model file, so a split
    model can look as if it is all on the GPU. The size of the file corrects that.
    """
    body, _ = _request_json("GET", f"{host}/api/ps", timeout=10)
    found = {}
    for m in json.loads(body).get("models") or []:
        name = next((n for n in (m.get("name"), m.get("model")) if n in file_sizes), m.get("name"))
        size, vram, file_bytes = m.get("size") or 0, m.get("size_vram") or 0, file_sizes.get(name, 0)
        # Even with every layer on the GPU, a small part of the file stays off it.
        if not (vram >= 0.99 * size and vram >= 0.85 * file_bytes):
            size = max(size, file_bytes)
        found[name] = {"size_bytes": size, "vram_bytes": vram, "context_length": m.get("context_length"),
                       "expires": m.get("expires_at")}  # moves each time the model is used
    return found


def used_by_others(name: str, context: int | None, before: dict[str, dict], after: dict[str, dict]) -> bool:
    """Did another program use Ollama while `name` was tested? Goes by loaded_models() before and after the test."""
    mine = after.get(name)
    if after and not mine:
        return True  # it made room for another model
    if mine and context and (mine["context_length"] or 0) > context:
        return True  # loaded again with other settings
    return any(model != name and (model not in before or before[model]["expires"] != info["expires"])
               for model, info in after.items())


def block_count(host: str, name: str) -> int | None:
    """Number of layers in a model."""
    return layers_of(show_model(host, name))


def layers_of(shown: dict) -> int | None:
    info = shown.get("model_info") or {}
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
        with _opener(host).open(req, timeout=timeout) as resp:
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


def show_model(host: str, name: str) -> dict:
    body, _ = _request_json("POST", f"{host}/api/show", {"model": name}, timeout=30)
    return dict(json.loads(body))


def create_model(host: str, name: str, source: str, parameters: dict) -> None:
    """Make a model from another one with other parameters. It shares the big files."""
    shown = show_model(host, source)
    # Ollama may choose another chat format for the new model unless it is told.
    same = {key: shown[key] for key in ("renderer", "parser") if shown.get(key)}
    _request_json("POST", f"{host}/api/create", {"model": name, "from": source, "parameters": parameters,
                                                 "stream": False, **same}, timeout=120)


def _parameters(shown: dict) -> list[list[str]]:
    return sorted(line.split(None, 1) for line in (shown.get("parameters") or "").splitlines() if line.strip())


def built_in(shown: dict, key: str) -> int | None:
    """A whole-number setting stored in the model itself."""
    value = next((int(p[1]) for p in _parameters(shown) if p[0] == key and p[-1].strip().isdigit()), None)
    return None if value == NOT_SET.get(key) else value


def context_of(shown: dict) -> int | None:
    """Tokens a model reads when a program doesn't ask for a number, or None if not known."""
    value = shown.get("serving_context_length")  # older versions of Ollama don't tell
    if not isinstance(value, int):
        value = built_in(shown, "num_ctx")
    return value or None


DRAFT = "draft_num_predict"
NOT_SET = {"num_gpu": -1, "num_thread": 0}  # what makes Ollama decide, as if nothing was stored


def draft_of(shown: dict) -> int | None:
    """Words the model guesses ahead at each step, 0 if it could but doesn't, None if it has no part that can."""
    value = built_in(shown, DRAFT)
    if value is None and any(key.endswith(".nextn_predict_layers") and layers
                             for key, layers in (shown.get("model_info") or {}).items()):
        return 0  # Ollama wants to be told how many for these
    return value


def let_ollama_decide(host: str, name: str, options: dict) -> dict:
    """The options, plus what it takes to ignore GPU layers and threads stored in the model."""
    if not options:
        return options
    try:
        shown = show_model(host, name)
    except (OllamaError, ValueError, TypeError):
        return options
    return {**{key: value for key, value in NOT_SET.items() if built_in(shown, key) is not None}, **options}


def store_options(host: str, name: str, options: dict) -> None:
    """Store settings in an installed model, for every program that uses it. None means Ollama decides,
    except for draft tokens, which then stay as they are.

    The changed model is made and checked under another name first, so a problem leaves
    the model as it was.
    """
    options = {key: value for key, value in options.items() if key != DRAFT or value is not None}

    def rest(shown):
        return ([shown.get(key) for key in ("template", "system", "renderer", "parser", "capabilities", "messages")],
                [p for p in _parameters(shown) if p[0] not in options])

    def stored(shown):
        return {key: context_of(shown) if key == "num_ctx" else built_in(shown, key) for key in options}
    before = show_model(host, name)
    if stored(before) == options and built_in(before, "num_ctx") == options.get("num_ctx"):
        return
    wanted = {key: NOT_SET.get(key) if value is None else value for key, value in options.items()
              if value is not None or built_in(before, key) is not None}
    temporary = f"settings-change-{time.time_ns()}:tmp"
    try:
        create_model(host, temporary, name, wanted)
        after = show_model(host, temporary)
        if rest(after) != rest(before) or stored(after) != options:
            raise OllamaError(f"Ollama could not change only these settings of {name}, so it was left as it was.")
        _request_json("POST", f"{host}/api/copy", {"source": temporary, "destination": name}, timeout=60)
    finally:
        with contextlib.suppress(OllamaError):  # not there if making it failed
            delete_model(host, temporary)
