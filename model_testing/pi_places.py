"""Where Pi keeps its files, which environment variables decide.

On Windows these are user environment variables. Elsewhere they are lines in the startup file of
the user's shell, which an app started from an icon doesn't see, so those files are read here.
"""
from __future__ import annotations

import contextlib
import glob
import os
import re
import shlex
import shutil
import tempfile

from .pi import PiError

AGENT, SESSIONS = "PI_CODING_AGENT_DIR", "PI_CODING_AGENT_SESSION_DIR"
VARIABLES = (AGENT, SESSIONS)
NO_CERTIFICATES = "NODE_TLS_REJECT_UNAUTHORIZED"
SYSTEM_CERTIFICATES = "NODE_USE_SYSTEM_CA"  # for Node.js 22.19, 24.6 and newer; older ones ignore it
ABOUT_CERTIFICATES = (f"It also sets your user variable {SYSTEM_CERTIFICATES} to 1, so Node.js programs trust the same certificates "
                      "as Windows. Some company networks need that.")
WINDOWS = os.name == "nt"
VALUE = r"""(?P<value>'[^']*'|"[^"]*"|[^\s'";&|]*)[ \t]*(?:\#.*)?$"""
_from_windows = set()  # variables that load() took from the registry


def default(name: str) -> str:
    return os.path.expanduser("~/.pi/agent") if name == AGENT else ""


# ---- startup files of shells ----

def _shell() -> str:
    return os.path.basename(os.environ.get("SHELL") or "")


def _files() -> list[str]:
    """Files that can set a variable. The last one wins."""
    home, config = os.path.expanduser("~"), os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    if _shell() == "fish":
        names = [*sorted(glob.glob(f"{config}/fish/conf.d/*.fish")), f"{config}/fish/config.fish"]
    elif _shell() == "zsh":
        folder = os.environ.get("ZDOTDIR") or home
        names = [os.path.join(folder, n) for n in (".zshenv", ".zprofile", ".zshrc")]
    else:
        names = [os.path.join(home, n) for n in (".profile", ".bash_profile", ".bash_login", ".bashrc")]
    return [n for n in [*sorted(glob.glob(f"{config}/environment.d/*.conf")), *names] if os.path.isfile(n)]


def _new_line_file() -> str:
    """The startup file to add a line to."""
    config = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    if _shell() == "fish":
        return f"{config}/fish/config.fish"
    if _shell() == "zsh":
        return os.path.join(os.environ.get("ZDOTDIR") or os.path.expanduser("~"), ".zshenv")
    return os.path.expanduser("~/.bashrc" if _shell() == "bash" else "~/.profile")


def _simple(name: str):
    """A line that only sets the variable."""
    return re.compile(rf"^(?P<start>[ \t]*(?:(?:export[ \t]+)?{name}=|set[ \t]+(?:-+[\w-]+[ \t]+)*{name}[ \t]+)){VALUE}")


def _any(name: str):
    return re.compile(rf"^[^#]*(?:(?<![\w${{]){name}=|\bset[ \t]+(?:-+[\w-]+[ \t]+)*{name}[ \t]+\S)")


def _lines(path: str) -> list[str]:
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return f.read().splitlines(keepends=True)
    except (OSError, UnicodeDecodeError):
        return []


def _expand(value: str) -> str:
    """What a shell makes of a value, or nothing if that takes running something."""
    if value[:1] == "'":
        return value[1:-1]
    quoted = value[:1] == '"'
    value = os.path.expandvars(value[1:-1] if quoted else value)
    return "" if "$" in value or "`" in value else value if quoted else os.path.expanduser(value)


def _from_files(name: str) -> tuple[str, str]:
    found = ("", "")
    for path in _files():
        for line in _lines(path):
            match = _simple(name).match(line.rstrip("\r\n"))
            if match and _expand(match["value"]):
                found = _expand(match["value"]), path
    return found


def _write_file(path: str, lines: list[str]) -> None:
    path = os.path.realpath(path)  # it may be a link into a dotfiles folder
    os.makedirs(os.path.dirname(path), exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=os.path.dirname(path))
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as f:
            f.writelines(lines)
        if os.path.exists(path):
            shutil.copymode(path, temporary)
        else:
            os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.remove(temporary)
        raise


def _to_files(name: str, value: str) -> str:
    """Set a variable, or with no value remove it. Returns the file that has it now."""
    changes, simple = {}, _simple(name)
    for path in _files():
        lines, new = _lines(path), []
        for line in lines:
            text = line.rstrip("\r\n")
            match, end = simple.match(text), line[len(text):]
            if match and value:
                new.append(match["start"] + shlex.quote(value) + end)
            elif match:
                # Something must stay inside an if block.
                new += [text[:len(text) - len(text.lstrip())] + ":" + end] if text[:1] in " \t" else []
            elif _any(name).match(text):
                raise PiError(f"{path} sets {name} in a way this app can't change safely. Edit it by hand.")
            else:
                new.append(line)
        if any(simple.match(line.rstrip("\r\n")) for line in lines):
            changes[path] = new
    if value and not changes:
        path = _new_line_file()
        if os.path.exists(path) and not _lines(path) and os.path.getsize(path):
            raise PiError(f"Could not read {path}.")
        lines = _lines(path)
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        quoted = shlex.quote(value)
        lines.append(f"set -gx {name} {quoted}\n" if _shell() == "fish" else f"export {name}={quoted}\n")
        changes[path] = lines
    for path, lines in changes.items():
        _write_file(path, lines)
    return list(changes)[-1] if value else ""


# ---- Windows ----

def _registry(name: str) -> tuple[str, str]:
    import winreg
    for root, path, where in (
            (winreg.HKEY_CURRENT_USER, "Environment", "Windows user variable"),
            (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
             "Windows system variable")):
        with contextlib.suppress(OSError), winreg.OpenKey(root, path) as key:
            value = os.path.expandvars(str(winreg.QueryValueEx(key, name)[0]))
            if value:
                return value, where
    return "", ""


def _to_registry(name: str, value: str) -> None:
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
        if value:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        else:
            with contextlib.suppress(FileNotFoundError):
                winreg.DeleteValue(key, name)
    _announce()


def add_to_path(folders: list[str]) -> None:
    """Add folders to the Windows user's PATH, keeping what is there exactly as it is."""
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, "Environment", 0,
                            winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            value, kind = "", winreg.REG_EXPAND_SZ
        there = {os.path.normcase(os.path.expandvars(p)).rstrip("\\") for p in str(value).split(";")}
        new = [f for f in folders if os.path.normcase(f).rstrip("\\") not in there]
        if new:
            winreg.SetValueEx(key, "Path", 0, kind, ";".join([*filter(None, [str(value).rstrip(";")]), *new]))
    _announce()


def _announce() -> None:
    """Tell running programs, so that new terminals get the new value: WM_SETTINGCHANGE."""
    import ctypes
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 2000, None)


# ---- both ----

def current(name: str) -> tuple[str, str]:
    """(value, where it is set); empty if Pi uses its default."""
    if os.name == "nt":
        found = _registry(name)
        return found if found[0] else (os.environ.get(name) or "", "this app's environment" if os.environ.get(name) else "")
    value, path = _from_files(name)
    here = os.environ.get(name) or ""
    if here and here != value:
        return here, "this app's environment"
    return value, path


def load() -> None:
    """Make this app, and the Pi it starts, use what new terminals use."""
    for name in VARIABLES:
        if os.name == "nt":
            value = _registry(name)[0]
            if value:
                _from_windows.add(name)
            elif name in _from_windows:  # removed while this app was open
                _from_windows.discard(name)
                os.environ.pop(name, None)
        else:
            value = os.environ.get(name) or _from_files(name)[0]
        if value:
            os.environ[name] = value


def save(name: str, value: str) -> str:
    """Set or, without a value, remove a variable for good. Returns where it was set."""
    try:
        if os.name == "nt":
            _to_registry(name, value)
            where = "Windows user variable"
            _from_windows.add(name)
        else:
            where = _to_files(name, value)
    except OSError as e:
        raise PiError(f"Could not save {name}. {e}") from e
    if value:
        os.environ[name] = value
    else:
        os.environ.pop(name, None)
        load()  # a system variable may still set it
    return where


def accepts_any_certificate() -> bool:
    return current(NO_CERTIFICATES)[0] == "0"


def accept_any_certificate(on: bool) -> None:
    """Whether Node.js accepts any certificate, for networks that replace them with their own.

    Everything that runs on Node.js then stops noticing fake servers. "1" means the normal check. Only the
    user turns this on, where trust_system_certificates() is not enough.
    """
    save(NO_CERTIFICATES, "0" if on else "1")


def installing_sets_certificates() -> bool:
    """Will trust_system_certificates() change something? Not if the user already chose."""
    return WINDOWS and not current(SYSTEM_CERTIFICATES)[0]


def trust_system_certificates() -> None:
    """Let Node.js trust what Windows trusts, which includes the certificates a company adds. Fake ones are still refused."""
    if installing_sets_certificates():
        save(SYSTEM_CERTIFICATES, "1")


def will_change() -> str:
    """Where save() puts a variable, in words."""
    if os.name == "nt":
        return "your Windows user environment variables"
    paths = [path for name in VARIABLES for path in [_from_files(name)[1]] if path]
    return paths[0] if paths else _new_line_file()


def copy_settings(old: str, new: str) -> None:
    """Copy Pi's files, without the program itself, leaving out what the new folder already has."""
    old, new = os.path.realpath(old), os.path.realpath(new)
    if old == new or new.startswith(old + os.sep) or old.startswith(new + os.sep):
        raise PiError("One folder is inside the other, so the files can't be copied. Choose another folder.")

    def skip(folder, names):
        there = os.path.join(new, os.path.relpath(folder, old))
        top = {"install", "bin"} if folder == old else set()
        return [n for n in names if n in top or n.endswith(".lock") and folder == old
                or os.path.lexists(os.path.join(there, n)) and not os.path.isdir(os.path.join(folder, n))
                or os.path.islink(os.path.join(there, n))]
    try:
        shutil.copytree(old, new, symlinks=True, ignore=skip, dirs_exist_ok=True)
    except (OSError, shutil.Error) as e:
        raise PiError(f"Could not copy every file, so Pi still uses {old}. {str(e)[:300]}") from e
