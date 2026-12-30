"""Ollama's own settings on this computer: reading, changing and undoing them, or commands to do that by hand."""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys

from .ollama_client import OllamaError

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
     "Matters little once each model has its own context, which Apply on the Model Tuning page stores.",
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

MEMORY = {"OLLAMA_FLASH_ATTENTION", "OLLAMA_KV_CACHE_TYPE"}  # change how much memory a model takes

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


def _windows_environment(whole_computer: bool) -> dict[str, str]:
    """The settings among Windows' environment variables, of this user or of the whole computer."""
    import winreg
    root, path = ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")
                  if whole_computer else (winreg.HKEY_CURRENT_USER, "Environment"))
    env = {}
    try:
        with winreg.OpenKey(root, path) as key:
            for name, *_ in SETTINGS:
                try:
                    env[name] = str(winreg.QueryValueEx(key, name)[0])
                except OSError:
                    pass
    except OSError:
        pass
    return env


def _ollama_environment(system: str) -> dict[str, str]:
    """Variables Ollama gets on this computer, as saved in the system's own settings.

    This app's environment counts only where there are none: it misses changes made since it started.
    """
    if system in SERVICES:
        return _service_environment(SERVICES[system]) or {}
    if system == "windows":
        return {**_windows_environment(True), **_windows_environment(False)}  # the user's value wins
    names = [name for name, *_ in SETTINGS]
    if system == "macos":
        env = {}
        try:
            for name in names:
                value = subprocess.run(["launchctl", "getenv", name], capture_output=True,
                                       text=True, timeout=5).stdout.strip()
                if value:
                    env[name] = value
            return env
        except (OSError, subprocess.SubprocessError):
            pass
    return {name: os.environ[name] for name in names if os.environ.get(name)}


def command_note(system: str | None = None) -> str:
    """What a copied command does, and what is left to do."""
    return {
        "systemd": "Each one saves the setting and restarts Ollama, which stops any model that "
                   "is running. It asks for your password.",
        "systemd-user": "Each one saves the setting and restarts Ollama, which stops any model that "
                        "is running.",
        "linux": "Use the same terminal that starts 'ollama serve', then restart it.",
    }.get(system or this_system(), "Then quit and reopen Ollama.")


def check_value(value: str) -> str:
    """The value, if it is safe in a command and a configuration file. Raises ValueError."""
    if not re.fullmatch(r"-?\w[\w.:-]*", value, re.ASCII):
        raise ValueError("Use only letters, digits and . : - _ in the value.")
    return value


def setting_commands(name: str, value: str, system: str) -> tuple[str, str]:
    """Ready-to-paste commands that (set, undo) one server setting."""
    check_value(value)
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


# ---- changing them from this app ----

# Arguments: the folder for the files, "system" or "user", then a name and value for each setting; an empty value
# removes the file. One small file per setting, as in setting_commands.
SERVICE_SCRIPT = r"""
set -eu
umask 022
folder=$1
scope=$2
shift 2
mkdir -p "$folder"
while [ $# -gt 0 ]; do
    file=$folder/zz-$(printf %s "$1" | tr A-Z a-z).conf
    if [ -n "$2" ]; then
        printf '[Service]\nEnvironment="%s=%s"\n' "$1" "$2" > "$file"
    else
        rm -f "$file"
    fi
    shift 2
done
systemctl "--$scope" daemon-reload
systemctl "--$scope" restart ollama
"""


def _folder(system: str) -> str:
    return ("/etc/systemd/system/ollama.service.d" if system == "systemd" else
            os.path.expanduser("~/.config/systemd/user/ollama.service.d"))


def cannot_apply(system: str) -> str:
    """Why this app can't change the settings itself, or ""."""
    if system == "linux":
        return "Ollama does not run as a service here, so its settings belong in the terminal that starts it."
    if system == "systemd" and os.geteuid() != 0 and not shutil.which("pkexec"):
        return "Changing these needs admin rights, and there is no pkexec here to ask for your password."
    return ""


def restarts(system: str) -> bool:
    """Does applying a setting also restart Ollama?"""
    return system in SERVICES


def own_value(name: str, system: str) -> str | None:
    """The value stored where this app stores it, which is not always the only place. None if there is none."""
    if system == "windows":
        return _windows_environment(False).get(name)
    if system not in SERVICES:
        return _ollama_environment(system).get(name)
    try:
        with open(os.path.join(_folder(system), f"zz-{name.lower()}.conf"), encoding="utf-8") as f:
            found = re.search(rf'^Environment="{name}=(.*)"$', f.read(), re.MULTILINE)
    except (OSError, ValueError):
        return None
    return found[1] if found else None


def apply_settings(changes: dict[str, str | None], system: str, keep=None) -> dict[str, str | None]:
    """Change server settings, None to remove this app's value. Returns what was stored before, to undo it.

    keep(before) gets the same for the settings that did change, also if there is a problem afterwards. Restarts Ollama where it is a service. Raises OllamaError, or ValueError for a value that can't be used.
    """
    known = {name for name, *_ in SETTINGS}
    for name, value in changes.items():
        if name not in known:
            raise ValueError(f"{name} is not a setting this app changes.")
        if value is not None:
            check_value(value)
    problem = cannot_apply(system)
    if problem:
        raise OllamaError(problem)
    before = {name: own_value(name, system) for name in changes}
    try:
        if system in SERVICES:
            _change_service(changes, system)
        else:
            _change_variables(changes, before, system)
    except (OSError, subprocess.SubprocessError) as e:
        raise OllamaError(f"The settings could not be changed. {e}") from e
    finally:
        changed = {name: value for name, value in before.items() if own_value(name, system) != value}
        if keep and changed:
            keep(changed)
    after = _ollama_environment(system)
    wrong = [name for name, value in changes.items() if value is not None and after.get(name) != value]
    if wrong:
        raise OllamaError(f"{', '.join(wrong)} was stored, but another setting on this computer is used instead.")
    return before


def _change_service(changes, system):
    ask = ["pkexec"] if system == "systemd" and os.geteuid() != 0 else []
    pairs = [text for name, value in changes.items() for text in (name, value or "")]
    done = subprocess.run([*ask, "/bin/sh", "-c", SERVICE_SCRIPT, "sh", _folder(system), SERVICES[system], *pairs],
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    if ask and done.returncode in (126, 127):
        raise OllamaError("No admin rights were given, so nothing was changed.")
    if done.returncode:
        raise OllamaError(f"The settings may be changed only partly. {done.stdout.strip()[-300:]}")


def _change_variables(changes, before, system):
    for name, value in changes.items():
        if system == "macos":
            command = ["launchctl", "setenv", name, value] if value is not None else ["launchctl", "unsetenv", name]
        elif value is not None:
            command = ["setx", name, value]
        elif before[name] is None:
            continue
        else:
            command = ["reg", "delete", r"HKCU\Environment", "/v", name, "/f"]
        subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=30)


def suggested(items: list[dict]) -> dict[str, str]:
    """Settings with a clear advice that this computer does not follow: name -> value."""
    return {i["name"]: i["advised"] for i in items if i["advised"] not in ("any", "default") and i["value"] != i["advised"]}


def collect_ollama_settings() -> list[dict]:
    """Ollama's performance-related server settings on this computer; no example means set it elsewhere."""
    system = this_system()
    env = _ollama_environment(system)
    return [{"name": name, "value": env.get(name) or None, "effect": effect, "advised": advised, "advice": advice, "example": example,
             "system": system}
            for name, effect, advised, advice, example in SETTINGS]
