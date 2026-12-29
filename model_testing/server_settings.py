"""Ollama's own settings on this computer, and commands that change them."""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys

# name, what it does, the suggested value, why (from Ollama's documentation), a value to start with
SETTINGS = [
    ("OLLAMA_FLASH_ATTENTION",
     "Uses less memory as the context grows.",
     "1",
     "The smaller KV cache needs it, and 1 makes sure it is on. By default Ollama turns it on by itself where it works.",
     "1"),
    ("OLLAMA_KV_CACHE_TYPE",
     "How precisely the context is kept in memory.",
     "q8_0",
     "q8_0 takes about half the memory of the default, f16, and usually has no noticeable effect on answers. q4_0 takes "
     "a quarter, but answers can suffer, most of all with a large context.",
     "q8_0"),
    ("OLLAMA_CONTEXT_LENGTH",
     "Context for models that have none of their own.",
     "any",
     "Matters little once each model has its own context, which Apply on “Per model” stores.",
     "8192"),
    ("OLLAMA_NUM_PARALLEL",
     "Requests each model answers at the same time.",
     "1",
     "1 suits one person. Each extra request takes a whole extra context of memory.",
     "1"),
    ("OLLAMA_MAX_LOADED_MODELS",
     "Models kept in memory at the same time.",
     "default",
     "Default is fine: Ollama keeps several only if they fit in memory. 1 always leaves the most room for the model you use.",
     "1"),
    ("OLLAMA_KEEP_ALIVE",
     "How long a model stays in memory after its last answer.",
     "default",
     "The default is 5m. Longer saves the wait for loading it again, but holds on to the memory; -1 keeps it forever.",
     "5m"),
    ("OLLAMA_HOST",
     "The address where Ollama listens.",
     "default",
     "Default is fine, unless other computers should use this Ollama.",
     None),
]

# How this computer runs Ollama.
SYSTEMS = ("systemd", "systemd-user", "linux", "windows", "macos")
SERVICES = {"systemd": "system", "systemd-user": "user"}


def _service_environment(scope: str) -> dict[str, str] | None:
    """Environment of the Ollama service of the "system" or "user", or None if there is none."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        text = subprocess.run(
            ["systemctl", f"--{scope}", "show", "ollama", "-p", "LoadState", "-p", "Environment"],
            capture_output=True, text=True, timeout=5, check=True).stdout
        props = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
        if props.get("LoadState") != "loaded":
            return None
        return dict(v.split("=", 1) for v in shlex.split(props.get("Environment", "")) if "=" in v)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def this_system() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return next((name for name, scope in SERVICES.items() if _service_environment(scope) is not None), "linux")


def _ollama_environment(system: str) -> dict[str, str]:
    """Variables Ollama gets on this computer, as saved in the system's own settings.

    This app's environment is only a fallback: it misses changes made since it started.
    """
    names = [name for name, *_ in SETTINGS]
    env = {name: os.environ[name] for name in names if os.environ.get(name)}
    if system in SERVICES:
        return _service_environment(SERVICES[system]) or {}
    if system == "windows":
        import winreg
        for root, path in (
                (winreg.HKEY_LOCAL_MACHINE,
                 r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                (winreg.HKEY_CURRENT_USER, "Environment")):  # the user's value wins
            try:
                with winreg.OpenKey(root, path) as key:
                    for name in names:
                        try:
                            env[name] = str(winreg.QueryValueEx(key, name)[0])
                        except OSError:
                            pass
            except OSError:
                pass
    elif system == "macos":
        for name in names:
            try:
                value = subprocess.run(["launchctl", "getenv", name], capture_output=True,
                                       text=True, timeout=5).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                break
            if value:
                env[name] = value
    return env


def command_note(system: str | None = None) -> str:
    """What a copied command does, and what is left to do."""
    return {
        "systemd": "Each one saves the setting and restarts Ollama, which stops any model that "
                   "is running. It asks for your password.",
        "systemd-user": "Each one saves the setting and restarts Ollama, which stops any model that "
                        "is running.",
        "linux": "Use the same terminal that starts 'ollama serve', then restart it.",
    }.get(system or this_system(), "Then quit and reopen Ollama.")


def setting_commands(name: str, value: str, system: str) -> tuple[str, str]:
    """Ready-to-paste commands that (set, undo) one server setting."""
    if not re.fullmatch(r"-?\w[\w.:-]*", value):  # it ends up in a terminal
        raise ValueError("Use only letters, digits and . : - _ in the value.")
    if system == "systemd":
        # One small file per setting: never touches the user's own override.conf,
        # and "zz-" sorts last so this value wins.
        folder = "/etc/systemd/system/ollama.service.d"
        path = f"{folder}/zz-{name.lower()}.conf"
        restart = "sudo systemctl daemon-reload && sudo systemctl restart ollama"
        line = shlex.quote(f'Environment="{name}={value}"')
        return (f"sudo mkdir -p {folder} && printf '%s\\n' '[Service]' {line} | "
                f"sudo tee {path} && {restart}",
                f"sudo rm -f {path} && {restart}")
    if system == "systemd-user":
        folder = "~/.config/systemd/user/ollama.service.d"
        path = f"{folder}/zz-{name.lower()}.conf"
        restart = "systemctl --user daemon-reload && systemctl --user restart ollama"
        line = shlex.quote(f'Environment="{name}={value}"')
        return (f"mkdir -p {folder} && printf '%s\\n' '[Service]' {line} > {path} && {restart}",
                f"rm -f {path} && {restart}")
    if system == "windows":
        return f"setx {name} {value}", f"reg delete HKCU\\Environment /v {name} /f"
    if system == "macos":
        return f"launchctl setenv {name} {value}", f"launchctl unsetenv {name}"
    return f"export {name}={value}", f"unset {name}"


def collect_ollama_settings() -> list[dict]:
    """Ollama's performance-related server settings on this computer; no example means set it elsewhere."""
    system = this_system()
    env = _ollama_environment(system)
    return [{"name": name, "value": env.get(name) or None, "effect": effect, "advised": advised, "advice": advice, "example": example,
             "system": system}
            for name, effect, advised, advice, example in SETTINGS]
