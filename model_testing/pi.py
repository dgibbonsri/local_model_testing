"""The Pi coding agent on this computer: its version, packages and models.

Packages and updates go through Pi's own commands. Only models.json and the default model in
settings.json are changed here, because Pi has no command for those.
"""
from __future__ import annotations

import contextlib
import glob
import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .ollama_client import direct

NPM = "https://registry.npmjs.org"
PI_PACKAGE = "@earendil-works/pi-coding-agent"
WEBSITE = "https://pi.dev"
LOCAL = ("localhost", "127.0.0.1", "::1", "0.0.0.0")
NPM_NAME = re.compile(r"(@[a-z0-9~-][\w.~-]*/)?[a-z0-9~-][\w.~-]*", re.I)
SOURCE = re.compile(r"npm:(@[a-z0-9~-][\w.~-]*/)?[a-z0-9~][\w.~-]*(@[\w.^~+-]+)?"
                    r"|(git:|https://|ssh://)[\w.@:/~+-]+", re.I)
ANSI = re.compile(r"\x1b(\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\))")


class PiError(Exception):
    pass


class PiStopped(Exception):
    pass


@dataclass
class Package:
    source: str
    name: str
    version: str = ""
    about: str = ""
    homepage: str = ""
    installed: bool = True

    @property
    def npm_name(self) -> str | None:
        return _npm_name(self.source)

    @property
    def pinned(self) -> bool:
        """Is it held at one version, so that updating leaves it alone?"""
        return bool(self.npm_name) and "@" in self.source.removeprefix("npm:")[1:]


def replace_folder(new: str, target: str) -> None:
    """Move the folder `new` to `target`. What was there is deleted last, and put back if there is a problem."""
    parent, name = os.path.split(target)
    for old in glob.glob(os.path.join(glob.escape(parent), f".old-{glob.escape(name)}-*")):
        shutil.rmtree(old, ignore_errors=True)  # was still in use the last time
    if not os.path.lexists(target):
        _move(new, target)
        return
    aside = tempfile.mkdtemp(dir=parent, prefix=f".was-{name}-")
    old = os.path.join(aside, name)
    try:
        _move(target, old)
        try:
            _move(new, target)
        except OSError:
            try:
                _move(old, target)
            except OSError as e:
                raise OSError(f"{target} could not be put back. It is in {old} now.") from e
            raise
    except OSError:
        with contextlib.suppress(OSError):
            os.rmdir(aside)  # only if it is empty
        raise
    done = os.path.join(parent, ".old-" + os.path.basename(aside).removeprefix(".was-"))
    with contextlib.suppress(OSError):
        os.rename(aside, done)
        aside = done
    shutil.rmtree(aside, ignore_errors=True)


def _move(source: str, target: str) -> None:
    """Rename a folder. On Windows a virus scanner can hold on to new files for a moment."""
    for wait in (0.1, 0.3, 0.6) if os.name == "nt" else ():
        try:
            os.rename(source, target)
            return
        except PermissionError:
            time.sleep(wait)
    os.rename(source, target)


# ---- the program ----

def agent_dir() -> str:
    return os.path.expanduser(os.environ.get("PI_CODING_AGENT_DIR") or "~/.pi/agent")


def find_pi() -> str | None:
    # An app started from an icon often doesn't have ~/.local/bin on its PATH.
    # The program stays where it was installed when Pi's settings folder is changed.
    folders = [os.path.expanduser("~/.local/bin"), os.path.join(agent_dir(), "bin"),
               os.path.expanduser("~/.pi/agent/bin")]
    if os.environ.get("APPDATA"):
        folders.append(os.path.join(os.environ["APPDATA"], "npm"))
    return shutil.which("pi") or shutil.which("pi", path=os.pathsep.join(folders))


def node_folder() -> str:
    """Where Pi's installer, and this app, put Node.js if the computer has none."""
    if os.name == "nt":
        return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/AppData/Local"), "pi-node")
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "pi-node")


def environment(program: str | None = None) -> dict:
    """Settings for running Pi, node or npm."""
    env = dict(os.environ, NO_COLOR="1")
    env.pop("FORCE_COLOR", None)
    folders = [os.path.dirname(program)] if program else []
    own = os.path.join(node_folder(), "current", "" if os.name == "nt" else "bin").rstrip("\\/")
    if os.path.isdir(own):
        folders.append(own)
    elif not shutil.which("node"):  # nvm only adds it to the PATH of terminals
        def version(path):
            return [int(n) for n in re.findall(r"\d+", path.split("node")[-1])]
        folders += sorted(glob.glob(os.path.expanduser("~/.nvm/versions/node/*/bin")),
                          key=version)[-1:]
    env["PATH"] = os.pathsep.join([*folders, env.get("PATH", "")])
    return env


def run(args: list[str], on_line=None, should_stop=None, timeout: float = 900, env=None) -> str:
    """Run a Pi command and return what it printed. `env` has extra settings for it."""
    pi = find_pi()
    if not pi:
        raise PiError("Pi was not found on this computer.")
    folder = agent_dir()  # relative package paths in settings.json start here
    os.makedirs(folder, exist_ok=True)
    return execute([pi, *args], folder, {**environment(pi), **(env or {})}, on_line, should_stop, timeout)


def execute(command: list[str], folder: str, env: dict, on_line=None, should_stop=None,
            timeout: float = 900) -> str:
    """Run a program in `folder` and return what it printed."""
    what = os.path.splitext(os.path.basename(command[0]))[0]
    what = "Pi" if what == "pi" else what
    extra = ({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt"
             else {"start_new_session": True})
    with tempfile.TemporaryFile() as output:  # a file never blocks, so Stop always works
        try:
            process = subprocess.Popen(command, cwd=folder, env=env,
                                       stdin=subprocess.DEVNULL, stdout=output,
                                       stderr=subprocess.STDOUT, **extra)
        except OSError as e:
            raise PiError(f"{what} could not be started. {e}") from e

        def text():
            output.seek(0)
            return ANSI.sub("", output.read().decode("utf-8", errors="replace")).replace("\r", "\n")

        end, shown = time.monotonic() + timeout, ""
        while process.poll() is None:
            stopped = should_stop and should_stop()
            if stopped or time.monotonic() > end:
                _kill(process)
                if stopped:
                    raise PiStopped()
                raise PiError(f"{what} did not finish within {timeout / 60:.0f} minutes.")
            time.sleep(0.1)
            if on_line:
                line = _last_line(_peek(output))
                if line and line != shown:
                    shown = line
                    on_line(line)
        printed = text()
    if process.returncode:
        if re.search(r"\bE404\b", printed):
            raise PiError("There is no such package on npm. Check the name.")
        lines = [line.strip() for line in printed.splitlines() if line.strip()]
        raise PiError(" ".join(lines[-3:])[:500] or f"{what} stopped with code {process.returncode}.")
    return printed


def _peek(output) -> str:
    """The end of the output so far, without moving the position Pi writes at."""
    if not hasattr(os, "pread"):
        return ""
    size = os.fstat(output.fileno()).st_size
    return ANSI.sub("", os.pread(output.fileno(), 2000, max(0, size - 2000)).decode(
        "utf-8", errors="replace"))


def _last_line(text: str) -> str:
    lines = [line.strip() for line in re.split(r"[\r\n]", text) if line.strip()]
    return lines[-1][:200] if lines else ""


def _kill(process) -> None:
    """Stop Pi and the npm or git it started."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, 15)
    try:
        process.wait(5)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            process.kill()
        else:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, 9)
        process.wait(5)


def version() -> str:
    printed = run(["--version"], timeout=30)
    found = re.search(r"\d+\.\d+\.\d+\S*", printed)
    return found.group() if found else ""


# ---- its files ----

def _path(name: str) -> str:
    return os.path.join(agent_dir(), name)


def _read(name: str) -> dict:
    try:
        with open(_path(name), encoding="utf-8-sig") as f:
            text = f.read()
        data = json.loads(text) if text.strip() else {}
    except FileNotFoundError:
        return {}
    except OSError as e:
        raise PiError(f"Could not read {name}. {e}") from e
    except ValueError as e:
        # Pi allows comments. Saving would lose them, so leave such a file alone.
        raise PiError(f"{name} has comments or a mistake in it, so this app can't change it. {e}") from e
    if not isinstance(data, dict):
        raise PiError(f"{name} is not in the expected form.")
    return data


def _write(name: str, data: dict, private: bool = False) -> None:
    """Replace the file in one step, keeping its permissions and the previous version.

    `private` takes away other users' access, for files with a token in them.
    """
    path = os.path.realpath(_path(name))  # it may be a link into a dotfiles folder
    folder = os.path.dirname(path)
    temporary = None
    try:
        os.makedirs(folder, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=folder, prefix=f".{name}.")  # private: it may hold keys
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        if os.path.exists(path):
            shutil.copymode(path, temporary)
            shutil.copy2(path, path + ".bak")
        if private and os.name != "nt":
            for file in (temporary, path + ".bak"):
                if os.path.exists(file):
                    os.chmod(file, 0o600)
        os.replace(temporary, path)
    except OSError as e:
        if temporary:
            with contextlib.suppress(OSError):
                os.remove(temporary)
        raise PiError(f"Could not save {name}. {e}") from e


@contextlib.contextmanager
def _locked(name: str):
    """Hold the same lock as Pi, which may be running and saving its settings."""
    lock = _path(name) + ".lock"
    try:
        os.makedirs(agent_dir(), exist_ok=True)
        for attempt in range(20):
            try:
                os.mkdir(lock)
                break
            except FileExistsError:
                with contextlib.suppress(OSError):
                    if time.time() - os.path.getmtime(lock) > 10:  # left by a crash; Pi's own rule
                        os.rmdir(lock)
                time.sleep(0.1)
        else:
            raise PiError(f"Pi is using {name}. Try again in a moment.")
    except OSError as e:
        raise PiError(f"Could not save {name}. {e}") from e
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            os.rmdir(lock)


# ---- models ----

def _address(url: str) -> tuple:
    parts = urllib.parse.urlsplit(url if "://" in url else f"http://{url}")
    host = (parts.hostname or "").lower()
    try:
        port = parts.port
    except ValueError:
        port = None
    return "local" if host in LOCAL else host, port or (443 if parts.scheme == "https" else 80)


def _providers(config: dict) -> dict:
    providers = config.get("providers", {})
    if not isinstance(providers, dict) or not all(isinstance(p, dict) for p in providers.values()):
        raise PiError("models.json is not in the expected form.")
    return providers


def _models(provider: dict) -> list[dict]:
    models = provider.get("models") or []
    if not isinstance(models, list) or not all(isinstance(m, dict) for m in models):
        raise PiError("models.json is not in the expected form.")
    return models


def _is_chat(entry: dict) -> bool:
    return entry.get("type", "chat") == "chat"


def _provider_name(providers: dict, host: str) -> str | None:
    """The provider that stands for this Ollama server."""
    return next((name for name, p in providers.items()
                 if isinstance(p.get("baseUrl"), str) and _address(p["baseUrl"]) == _address(host)
                 and p.get("api", "openai-completions") == "openai-completions"), None)


def ollama_models(host: str) -> tuple[str | None, dict[str, dict]]:
    """(provider name, model name -> entry) that Pi has for this Ollama server."""
    providers = _providers(_read("models.json"))
    name = _provider_name(providers, host)
    return name, {str(m.get("id")): m for m in _models(providers[name]) if _is_chat(m)} if name else {}


def entry_for(model, context: int) -> dict:
    """How Pi describes a model. `model` is a ModelInfo."""
    entry = {"id": model.name,
             "input": ["text", "image"] if "vision" in model.capabilities else ["text"],
             "contextWindow": min(context, model.context_length or context)}
    if "thinking" in model.capabilities:
        entry["reasoning"] = True
    return entry


def add_models(host: str, models: list, sizes: dict[str, int]) -> None:
    """Add models to Pi with these context sizes. For those it already has, only the size changes."""
    with _locked("models.json"):
        config = _read("models.json")
        providers = _providers(config)
        name = _provider_name(providers, host)
        if not name:
            name, number = "ollama", 2
            while name in providers:  # stands for another server
                name, number = f"ollama-{number}", number + 1
            url = host if "://" in host else f"http://{host}"
            providers[name] = {"baseUrl": url.rstrip("/") + "/v1", "api": "openai-completions",
                               "apiKey": "ollama", "models": []}  # Pi wants a key; Ollama ignores it
            config["providers"] = providers
        entries = _models(providers[name])
        known = {m.get("id"): m for m in entries if _is_chat(m)}
        for model in models:
            entry = entry_for(model, sizes[model.name])
            if model.name in known:
                known[model.name]["contextWindow"] = entry["contextWindow"]
            else:
                entries.append(entry)
        providers[name]["models"] = entries
        _write("models.json", config)


def context_state(host: str, model: str) -> dict | None:
    """What Pi has about the context of a model: its size, and when to summarize. None if it isn't in Pi."""
    provider, entries = ollama_models(host)
    if model not in entries:
        return None
    rules = _read("settings.json").get("compaction")
    models = rules.get("modelOverrides") if isinstance(rules, dict) else None
    return {"contextWindow": entries[model].get("contextWindow"),
            "compaction": models.get(f"{provider}/{model}") if isinstance(models, dict) else None}


def restore_context(host: str, model: str, state: dict) -> None:
    """Put back what context_state gave. Does nothing for a model that is no longer in Pi."""
    provider = None
    with _locked("models.json"):
        config = _read("models.json")
        providers = _providers(config)
        name = _provider_name(providers, host)
        for entry in _models(providers[name]) if name else ():
            if _is_chat(entry) and entry.get("id") == model:
                provider = name
                if state["contextWindow"] is None:
                    entry.pop("contextWindow", None)
                else:
                    entry["contextWindow"] = state["contextWindow"]
        if provider:
            _write("models.json", config)
    if not provider:
        return
    with _locked("settings.json"):
        settings = _read("settings.json")
        rules = settings.get("compaction")
        models = rules.get("modelOverrides") if isinstance(rules, dict) else None
        key = f"{provider}/{model}"
        if (models.get(key) if isinstance(models, dict) else None) == state["compaction"]:
            return
        if not isinstance(models, dict):
            settings["compaction"] = rules = rules if isinstance(rules, dict) else {}
            models = rules["modelOverrides"] = {}
        if state["compaction"] is None:
            del models[key]
        else:
            models[key] = state["compaction"]
        _write("settings.json", settings)


PI_LEVELS = ("off", "minimal", "low", "medium", "high")  # that Pi knows without being told what to send
MORE_LEVELS = ("xhigh", "max")


def level_name(value) -> str | None:
    """Pi's name for one of Ollama's thinking levels, or None if it has none."""
    name = "off" if value is False else "medium" if value is True else value
    return name if name in (*PI_LEVELS, *MORE_LEVELS) else None


def thinking_level(host: str, model: str) -> tuple[str, bool]:
    """(the level Pi starts this model with, "" if that is Pi's own choice; does "off" really reach Ollama?)"""
    provider, entries = ollama_models(host)
    chosen = _read("settings.json").get("modelThinkingLevels")
    level = chosen.get(f"{provider}/{model}") if isinstance(chosen, dict) else None
    known = entries.get(model, {}).get("thinkingLevelMap")
    return level if isinstance(level, str) else "", isinstance(known, dict) and isinstance(known.get("off"), str)


def set_thinking(host: str, model: str, level: str) -> None:
    """Choose the level Pi starts this model with, "" for Pi's own choice.

    Without a word for "off" in its models.json, Pi sends nothing then, and Ollama lets the model think.
    """
    with _locked("models.json"):
        config = _read("models.json")
        providers = _providers(config)
        provider = _provider_name(providers, host)
        entry = next((m for m in (_models(providers[provider]) if provider else ()) if _is_chat(m) and m.get("id") == model), None)
        if entry is None:
            raise PiError(f"Pi does not have {model}.")
        known = entry.get("thinkingLevelMap")
        known = dict(known) if isinstance(known, dict) else {}
        if not isinstance(known.get("off"), str):
            known["off"] = "none"
        if level in MORE_LEVELS and not isinstance(known.get(level), str):
            known[level] = level
        if level and (entry.get("thinkingLevelMap") != known or not entry.get("reasoning")):
            entry.update(thinkingLevelMap=known, reasoning=True)
            _write("models.json", config)
    with _locked("settings.json"):
        settings = _read("settings.json")
        chosen = settings.get("modelThinkingLevels", {})
        if not isinstance(chosen, dict):
            raise PiError("The modelThinkingLevels part of settings.json is not in the expected form.")
        key = f"{provider}/{model}"
        after = {**{k: v for k, v in chosen.items() if k != key}, **({key: level} if level else {})}
        if after != chosen:
            settings["modelThinkingLevels"] = after
            if not after:
                del settings["modelThinkingLevels"]
            _write("settings.json", settings)


def remove_model(host: str, model: str) -> None:
    with _locked("models.json"):
        config = _read("models.json")
        providers = _providers(config)
        name = _provider_name(providers, host)
        if name:
            providers[name]["models"] = [m for m in _models(providers[name])
                                         if not (_is_chat(m) and m.get("id") == model)]
            _write("models.json", config)


# ---- other servers in models.json ----

APIS = ("openai-completions", "openai-responses", "anthropic-messages", "google-generative-ai")
NO_TOKEN, TOKEN, VARIABLE, WRITTEN = "none", "token", "variable", "written"
VARIABLE_NAME = r"[A-Za-z_][A-Za-z0-9_]*"


def read_key(value) -> tuple[str, str]:
    """(kind, text) of an apiKey. Pi reads $NAME as a variable, !command as a command, $$ as $."""
    if not isinstance(value, str) or value in ("", "none"):
        return NO_TOKEN, ""
    variable = re.fullmatch(rf"\$(?:({VARIABLE_NAME})|\{{({VARIABLE_NAME})\}})", value)
    if variable:
        return VARIABLE, variable[1] or variable[2]
    plain = re.sub(r"\$[$!]", "", value)
    if value.startswith("!") or re.search(rf"\$\{{?{VARIABLE_NAME}", plain):
        return WRITTEN, value
    return TOKEN, re.sub(r"\$([$!])", r"\1", value)


def write_key(kind: str, text: str) -> str:
    if kind == NO_TOKEN:
        return "none"  # Pi hides models without a key; the server ignores it
    if kind == VARIABLE:
        return f"${text}"
    if kind == TOKEN:
        text = text.replace("$", "$$")
        return f"${text}" if text.startswith("!") else text
    return text


def key_value(kind: str, text: str) -> str:
    """The token itself, or nothing if it isn't known here."""
    return text if kind == TOKEN else os.environ.get(text, "") if kind == VARIABLE else ""


def servers() -> dict[str, dict]:
    """Every server, or provider as Pi calls it, in models.json."""
    return _providers(_read("models.json"))


def chat_models(server: dict) -> list[dict]:
    return [m for m in _models(server) if _is_chat(m)]


def signed_in() -> set[str]:
    """Servers with a login in auth.json, which Pi uses instead of the token in models.json."""
    try:
        return set(_read("auth.json"))
    except PiError:
        return set()


def save_server(name: str, url: str, api: str, key: str | None, models: list[dict], new: bool) -> None:
    """Add or change a server. `models` replaces its chat models; fields not given there,
    and everything else about the server, stay as they are. A `key` of None changes nothing."""
    with _locked("models.json"):
        config = _read("models.json")
        providers = _providers(config)
        if new and name in providers:
            raise PiError(f"There already is a server called {name}.")
        server = dict(providers.get(name, {}))
        for field, value in (("baseUrl", url), ("api", api)):
            if value:
                server[field] = value
            else:
                server.pop(field, None)
        if key is not None:
            server["apiKey"] = key
        wanted, kept = {m["id"]: m for m in models}, []
        for entry in _models(server):
            if not _is_chat(entry):
                kept.append(entry)
            elif entry.get("id") in wanted:
                changed = {**entry, **wanted.pop(entry["id"])}
                kept.append({k: v for k, v in changed.items() if v is not None})
        kept += [{k: v for k, v in m.items() if v is not None} for m in wanted.values()]
        if kept or "models" in server:
            server["models"] = kept
        providers[name] = server
        config["providers"] = providers
        _write("models.json", config, private=read_key(server.get("apiKey"))[0] == TOKEN)


def remove_server(name: str) -> None:
    with _locked("models.json"):
        config = _read("models.json")
        if _providers(config).pop(name, None) is not None:
            _write("models.json", config)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args):
        return None  # another website must not get the token


def server_models(url: str, token: str) -> list[dict]:
    """The models a server with an OpenAI-style API offers, as entries for models.json."""
    request = urllib.request.Request(url.rstrip("/") + "/models",
                                     headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.build_opener(_NoRedirect, *direct(url)).open(request, timeout=15) as reply:
            listed = json.load(reply)["data"]
        found = []
        for m in listed:
            size = next((s for s in ((m.get("meta") or {}).get("n_ctx"), m.get("max_model_len"),
                                     m.get("context_length"), m.get("context_window"))
                         if isinstance(s, int) and s > 0), None)
            inputs = (m.get("architecture") or {}).get("input_modalities") or []
            found.append({"id": str(m["id"]), "contextWindow": size,
                          "input": ["text", "image"] if "image" in inputs else ["text"]})
        return found
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise PiError("The server refused the token." if token else "The server wants a token.") from e
        hint = " Its address often ends in /v1." if e.code == 404 else ""
        raise PiError(f"The server answered with error {e.code}.{hint}") from e
    except (KeyError, TypeError, AttributeError, ValueError) as e:
        raise PiError("The server did not answer with a list of models. Its address often ends in /v1.") from e
    except (OSError, http.client.HTTPException) as e:
        raise PiError(f"Could not reach the server. {getattr(e, 'reason', e)}") from e


def default_model() -> tuple[str, str]:
    """(provider, model) that new Pi sessions start with; empty if not set."""
    settings = _read("settings.json")
    return str(settings.get("defaultProvider") or ""), str(settings.get("defaultModel") or "")


def set_default(provider: str, model: str) -> None:
    with _locked("settings.json"):
        settings = _read("settings.json")
        settings.update(defaultProvider=provider, defaultModel=model)
        _write("settings.json", settings)


def set_budgets(provider: str, budgets: dict[str, tuple[int, int]]) -> None:
    """Tell Pi when to summarize a chat, per model: (free tokens below which it does, tokens to keep).

    Models that do well with the user's or Pi's own numbers are left alone, unless they have some already.
    """
    with _locked("settings.json"):
        settings = _read("settings.json")
        rules = settings.get("compaction", {})
        models = rules.get("modelOverrides", {}) if isinstance(rules, dict) else None
        if not isinstance(models, dict):
            raise PiError("The compaction part of settings.json is not in the expected form.")
        before = json.dumps(models)
        for name, (reserve, keep) in budgets.items():
            key, now = f"{provider}/{name}", (rules.get("reserveTokens", 16384), rules.get("keepRecentTokens", 20000))
            known = models.get(key)
            if isinstance(known, dict) or any(not isinstance(n, int) or n > most for n, most in zip(now, (reserve, keep))):
                models[key] = {**(known if isinstance(known, dict) else {}),
                               "reserveTokens": reserve, "keepRecentTokens": keep}
        if json.dumps(models) != before:
            settings["compaction"] = {**rules, "modelOverrides": models}
            _write("settings.json", settings)


# ---- packages ----

def _npm_name(source: str) -> str | None:
    if not source.startswith("npm:"):
        return None
    found = NPM_NAME.match(source[4:])
    return found.group() if found else None


def clean_source(text: str) -> str:
    """What the user typed, as a source that Pi understands."""
    text = text.strip()
    text = text.removeprefix("pi install ").strip()
    if NPM_NAME.fullmatch(text) and not text.startswith((".", "~", "-")):
        text = f"npm:{text}"
    folder = os.path.expanduser(text)
    if os.path.isabs(folder) and os.path.exists(folder) and not re.search(r'[%"&|<>^\r\n]', folder):
        return folder
    if not SOURCE.fullmatch(text):
        raise PiError("Type a package name, such as pi-subagents, a git address or the full path of a folder.")
    if os.name == "nt" and "^" in text:  # cmd.exe, which starts Pi and npm, drops it
        raise PiError("Windows can't pass on the ^ in a version. Leave the version out, or type an exact one such as @1.2.0.")
    return text


def _package_folder(source: str) -> str:
    name = _npm_name(source)
    if name:
        return os.path.join(agent_dir(), "npm", "node_modules", *name.split("/"))
    git = re.fullmatch(r"(?:git:)?(?:(?:https|ssh)://)?(?:[\w.-]+@)?([\w.-]+)[:/](.+?)(?:\.git)?(?:@[^/@]+)?", source)
    if git and source.startswith(("git:", "https://", "ssh://")):
        return os.path.join(agent_dir(), "git", git[1], *git[2].split("/"))
    return os.path.normpath(os.path.join(agent_dir(), os.path.expanduser(source)))


def read_settings() -> dict:
    return _read("settings.json")


def package_entries(settings: dict) -> list[tuple[str, dict]]:
    """(source, entry with the package's folder as its source) of each package in settings.json."""
    listed, found = settings.get("packages") or [], []
    for item in listed if isinstance(listed, list) else []:
        source = item.get("source") if isinstance(item, dict) else item  # a dict also has filters
        if isinstance(source, str) and source:
            found.append((source, {**(item if isinstance(item, dict) else {}), "source": _package_folder(source)}))
    return found


def packages() -> list[Package]:
    found = []
    for source, entry in package_entries(read_settings()):
        folder = entry["source"]
        try:
            with open(os.path.join(folder, "package.json"), encoding="utf-8") as f:
                info = dict(json.load(f))
        except (OSError, ValueError, TypeError):
            info = {}
        homepage = info.get("homepage")
        found.append(Package(source, _npm_name(source) or source, str(info.get("version") or ""),
                             str(info.get("description") or ""),
                             homepage if isinstance(homepage, str) else "", os.path.exists(folder)))
    return found


# ---- the npm library ----

def _fetch(url: str) -> dict:
    try:
        with urllib.request.urlopen(url, timeout=15) as reply:
            return dict(json.load(reply))
    except urllib.error.HTTPError as e:
        raise PiError(f"The npm library answered with error {e.code}.") from e
    except (OSError, ValueError, TypeError) as e:
        raise PiError(f"Could not reach the npm library. {getattr(e, 'reason', e)}") from e


def latest_version(npm_name: str) -> str:
    return str(_fetch(f"{NPM}/{npm_name.replace('/', '%2F')}/latest").get("version") or "")


def is_newer(latest: str, current: str) -> bool:
    def key(text):
        main, _, pre = text.partition("+")[0].partition("-")
        return [int(n) for n in re.findall(r"\d+", main)], not pre
    return bool(latest and current) and key(latest) > key(current)


def search_packages(words: str) -> list[dict]:
    """Pi packages on npm, most used first when no words are given."""
    query = urllib.parse.urlencode({"text": f"keywords:pi-package {words}".strip(), "size": 50})
    found = []
    for item in _fetch(f"{NPM}/-/v1/search?{query}").get("objects") or []:
        info = item.get("package") or {}
        if not NPM_NAME.fullmatch(str(info.get("name") or "")):
            continue
        links = info.get("links") or {}
        found.append({"name": info["name"], "version": str(info.get("version") or ""),
                      "about": " ".join(str(info.get("description") or "").split()),
                      "date": str(info.get("date") or "")[:10],
                      "by": str((info.get("publisher") or {}).get("username") or ""),
                      "downloads": int((item.get("downloads") or {}).get("monthly") or 0),
                      "page": str(links.get("npm") or f"https://www.npmjs.com/package/{info['name']}")})
    return found
