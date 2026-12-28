"""Install Ollama, Python and Node.js for this user, straight away or from the offline folder.

The files come from the makers' own downloads, and each has a published checksum: Ollama's
releases on GitHub, python.org (Windows), python-build-standalone on GitHub (Python for Linux and
Mac, which python.org only offers with an administrator installer or as source) and nodejs.org.
In the offline folder they live in `programs/<program>/<version>/`, and
`programs/<program>/<computer>.json` says which ones belong to a kind of computer.

Nothing here needs admin rights, with one exception: an Ollama that was installed for the whole
system on Linux can only be updated with them. The launch scripts also know this folder layout,
because this app can't install the Python it needs to start.
"""
from __future__ import annotations

import contextlib
import glob
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from . import pi, pi_offline, pi_places
from .offline import CHUNK, download_files, write_file
from .ollama_client import Cancelled, OllamaError, _request_json, server_version
from .pi_offline import link_commands, place_folder

PROGRAMS = {"ollama": "Ollama", "python": "Python", "node": "Node.js", "pi": "Pi"}
AMD = "Linux with AMD GPU"
COMPUTERS = ("Windows", "Windows (ARM)", "Linux", AMD, "Linux (ARM)", "Mac (Apple chip)", "Mac (Intel)")
OLLAMA = {
    "Windows": ("OllamaSetup.exe",), "Windows (ARM)": ("OllamaSetup.exe",),
    "Linux": ("ollama-linux-amd64.tar.zst",),
    AMD: ("ollama-linux-amd64.tar.zst", "ollama-linux-amd64-rocm.tar.zst"),
    "Linux (ARM)": ("ollama-linux-arm64.tar.zst",),
    "Mac (Apple chip)": ("Ollama-darwin.zip",), "Mac (Intel)": ("Ollama-darwin.zip",)}
PYTHON_LINE = "3.14"
PYTHON_WINDOWS = {"Windows": "amd64", "Windows (ARM)": "arm64"}
PYTHON_OTHERS = {
    "Linux": "x86_64-unknown-linux-gnu", AMD: "x86_64-unknown-linux-gnu",
    "Linux (ARM)": "aarch64-unknown-linux-gnu", "Mac (Apple chip)": "aarch64-apple-darwin",
    "Mac (Intel)": "x86_64-apple-darwin"}
NODE = {
    "Windows": "win-x64.zip", "Windows (ARM)": "win-arm64.zip", "Linux": "linux-x64.tar.gz",
    AMD: "linux-x64.tar.gz", "Linux (ARM)": "linux-arm64.tar.gz",
    "Mac (Apple chip)": "darwin-arm64.tar.gz", "Mac (Intel)": "darwin-x64.tar.gz"}

GITHUB = "https://api.github.com/repos/{}/releases/latest"
PYTHON_ORG = "https://www.python.org/api/v2/downloads"
NODE_ORG = "https://nodejs.org/dist"
SAFE = {"ollama": ("https://github.com/ollama/ollama/releases/download/",),
        "python": ("https://www.python.org/ftp/python/",
                   "https://github.com/astral-sh/python-build-standalone/releases/download/"),
        "node": (NODE_ORG + "/",)}
_VERSION = re.compile(r"\d+(\.\d+)+[\w.-]*")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_FILE = re.compile(r"[A-Za-z0-9][\w.+-]*")


@dataclass
class Release:
    version: str
    files: dict[str, list[tuple[str, str, int, str]]]  # computer -> (name, url, size, digest)

    def size(self, computer: str) -> int:
        return sum(size for _, _, size, _ in self.files.get(computer, []))


@dataclass
class Copy:
    """A program saved in the offline folder."""
    version: str
    files: list[tuple[str, int, str]]  # (path, size, digest)
    complete: bool
    pi: pi_offline.Saved | None = None  # Pi is kept with its packages, in a layout of its own
    folder: str = ""

    @property
    def size(self) -> int:
        return sum(size for _, size, _ in self.files)


@dataclass
class Installed:
    version: str = ""  # "" if not installed, "?" if it doesn't say
    path: str = ""
    ours: bool = False  # installed for this user, where this app puts it


# ---- this computer ----

def this_computer() -> str:
    arm = platform.machine().lower() in ("arm64", "aarch64")
    if sys.platform.startswith("win"):
        return "Windows (ARM)" if arm else "Windows"
    if sys.platform == "darwin":
        return "Mac (Apple chip)" if arm else "Mac (Intel)"
    if arm:
        return "Linux (ARM)"
    for path in glob.glob("/sys/class/drm/card*/device/vendor"):
        with contextlib.suppress(OSError), open(path) as f:
            if f.read().strip() == "0x1002":
                return AMD
    return "Linux"


def suits(computer: str) -> bool:
    """Can a copy for this kind of computer be installed here?"""
    mine = this_computer()
    return computer == mine or {computer, mine} == {"Linux", AMD}


def _home(*parts: str) -> str:
    return os.path.join(os.path.expanduser("~"), *parts)


def python_folder() -> str:
    """Where Python for this user goes on Linux and Mac. launch.sh looks here too."""
    return os.path.join(os.environ.get("XDG_DATA_HOME") or _home(".local", "share"), "local-model-manager",
                        "python")


def find_ollama() -> str | None:
    usual = {"win32": [os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe")],
             "darwin": [os.path.join(apps, "Ollama.app/Contents/Resources/ollama")
                        for apps in ("/Applications", _home("Applications"))]}.get(
                 sys.platform, ["/usr/local/bin/ollama", _home(".local", "bin", "ollama")])
    return shutil.which("ollama") or next((p for p in usual if os.path.isfile(p)), None)


def _ask_version(command: list[str], pattern: str) -> str:
    try:
        out = subprocess.run(command, capture_output=True, text=True, timeout=15,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return "?"
    found = re.findall(pattern, out.stdout + out.stderr)
    return found[-1] if found else "?"


def _system_wide(program: str | None) -> bool:
    """Is this the Ollama that Ollama's own Linux installer put there for all users?"""
    return bool(program) and os.path.realpath(program) == "/usr/local/bin/ollama"


def installed(program: str) -> Installed:
    if program == "python":  # the one that runs this app
        path = os.path.realpath(sys.executable)
        return Installed(platform.python_version(), path,
                         os.name == "nt" or path.startswith(os.path.realpath(python_folder()) + os.sep))
    if program == "node":
        path = shutil.which("node", path=pi.environment()["PATH"])
        if not path:
            return Installed()
        return Installed(_ask_version([path, "--version"], r"v(\d[\w.-]*)"), path,
                         os.path.realpath(path).startswith(os.path.realpath(pi.node_folder()) + os.sep))
    if program == "pi":
        path = pi.find_pi()
        if not path:
            return Installed()
        try:
            return Installed(pi.version() or "?", path, True)
        except pi.PiError:
            return Installed("?", path, True)
    path = find_ollama()
    if not path:
        return Installed()
    # With an older server running it prints two; the last is the program's own.
    return Installed(_ask_version([path, "--version"], r"version is (\S+)"), path, not _system_wide(path))


# ---- the newest versions ----

def _json(url: str):
    body, _ = _request_json("GET", url, timeout=20)
    return json.loads(body)


def _assets(repository: str) -> tuple[str, dict[str, tuple]]:
    data = _json(GITHUB.format(repository))
    return str(data["tag_name"]), {str(a["name"]): (
        str(a["name"]), str(a["browser_download_url"]), int(a["size"]), str(a["digest"])) for a in data["assets"]}


def _latest_ollama() -> Release:
    tag, assets = _assets("ollama/ollama")
    return Release(tag.removeprefix("v"), {c: [assets[n] for n in names] for c, names in OLLAMA.items()})


def _latest_python() -> Release:
    _tag, assets = _assets("astral-sh/python-build-standalone")
    wanted = re.compile(rf"cpython-({re.escape(PYTHON_LINE)}\.\d+)\+\d+-(.+)-install_only_stripped\.tar\.gz")
    builds = {m[2]: (m[1], a) for n, a in assets.items() if (m := wanted.fullmatch(n))}
    version = builds[PYTHON_OTHERS["Linux"]][0]
    files = {c: [builds[kind][1]] for c, kind in PYTHON_OTHERS.items()}
    release = _json(f"{PYTHON_ORG}/release/?slug=python-{version.replace('.', '')}")[0]["resource_uri"]
    listed = {f["url"].rsplit("/", 1)[-1]: f for f in _json(
        f"{PYTHON_ORG}/release_file/?release={int(release.rstrip('/').rsplit('/', 1)[-1])}")}
    for computer, chip in PYTHON_WINDOWS.items():
        name = f"python-{version}-{chip}.exe"
        f = listed[name]
        files[computer] = [(name, str(f["url"]), int(f["filesize"]), "sha256:" + str(f["sha256_sum"]))]
    return Release(version, files)


def _file_size(url: str) -> int:
    with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=20) as reply:
        return int(reply.headers["Content-Length"])


def _latest_node() -> Release:
    """The newest long-term version."""
    version = next(str(r["version"]) for r in _json(f"{NODE_ORG}/index.json") if r["lts"])
    sums, _ = _request_json("GET", f"{NODE_ORG}/{version}/SHASUMS256.txt", timeout=20)
    digests = {name: digest for digest, name in re.findall(r"^([0-9a-f]{64})\s+(\S+)$", sums, re.M)}
    names = {c: f"node-{version}-{ending}" for c, ending in NODE.items()}
    different = sorted(set(names.values()))
    with ThreadPoolExecutor(max_workers=6) as pool:
        sizes = dict(zip(different, pool.map(lambda n: _file_size(f"{NODE_ORG}/{version}/{n}"), different)))
    return Release(version.removeprefix("v"), {
        c: [(n, f"{NODE_ORG}/{version}/{n}", sizes[n], "sha256:" + digests[n])] for c, n in names.items()})


def _latest_pi() -> Release:
    return Release(pi_offline.latest_pi(), {c: [] for c in COMPUTERS})  # it doesn't say how big it is


def latest(program: str) -> Release:
    """The newest version, with its files for each kind of computer. Needs internet."""
    title = PROGRAMS[program]
    try:
        release = {"ollama": _latest_ollama, "python": _latest_python, "node": _latest_node, "pi": _latest_pi}[program]()
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, StopIteration) as e:
        raise OllamaError(f"The list of {title} downloads could not be read.") from e
    except (OllamaError, pi.PiError, OSError) as e:
        raise OllamaError(f"Could not look up the newest {title}. {e}") from e
    if not _VERSION.fullmatch(release.version) or not all(
            _FILE.fullmatch(name) and url.startswith(SAFE[program]) and _DIGEST.fullmatch(digest)
            for files in release.files.values() for name, url, _, digest in files):
        raise OllamaError(f"The list of {title} downloads could not be read.")
    return release


# ---- the offline folder ----

def _pi_computer(computer: str) -> str:
    return "Linux" if computer == AMD else computer


@contextlib.contextmanager
def _pi_errors():
    try:
        yield
    except pi.PiStopped as e:
        raise Cancelled() from e
    except pi.PiError as e:
        raise OllamaError(str(e)) from e


def _pi_progress(on_progress):
    return lambda line: on_progress(line, 0, 0) if on_progress else None


def _record(folder: str, program: str, computer: str) -> str:
    slug = re.sub(r"\W+", "-", computer.lower()).strip("-")
    return os.path.join(folder, "programs", program, f"{slug}.json")


def download(program: str, computer: str, folder: str, release: Release, on_progress=None,
             should_stop=None) -> None:
    """Save a program for a kind of computer in the folder, replacing an older copy."""
    if program == "pi":
        with _pi_errors():
            pi_offline.save_pi(folder, _pi_computer(computer), _pi_progress(on_progress),
                               should_stop or (lambda: False))
        return
    chosen = release.files.get(computer)
    if not chosen:
        raise OllamaError(f"{PROGRAMS[program]} {release.version} has no download for {computer}.")
    before = saved(folder).get((program, computer))
    download_files([(url, digest, size, os.path.join(folder, "programs", program, release.version, name))
                    for name, url, size, digest in chosen], folder, on_progress, should_stop)
    write_file(_record(folder, program, computer), json.dumps({
        "version": release.version,
        "files": [{"name": name, "size": size, "digest": digest} for name, _, size, digest in chosen],
    }, indent=2).encode(), folder)
    with contextlib.suppress(OSError):  # an old copy left behind only takes space
        _drop_unused(folder, before)


def saved(folder: str) -> dict[tuple[str, str], Copy]:
    """Copies in a folder, by (program, computer). Unreadable ones are left out."""
    found = {}
    for program, computer in ((p, c) for p in PROGRAMS for c in COMPUTERS):
        try:
            with open(_record(folder, program, computer), encoding="utf-8") as f:
                data = json.load(f)
            version = str(data["version"])
            files = [(str(f["name"]), int(f["size"]), str(f["digest"])) for f in data["files"]]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if not files or not _VERSION.fullmatch(version) or not all(
                _FILE.fullmatch(name) and _DIGEST.fullmatch(digest) for name, _, digest in files):
            continue
        files = [(os.path.join(folder, "programs", program, version, name), size, digest)
                 for name, size, digest in files]
        found[program, computer] = Copy(version, files, all(
            os.path.isfile(path) and os.path.getsize(path) == size for path, size, _ in files))
    for computer in COMPUTERS:
        item = pi_offline.saved_pi(folder, _pi_computer(computer))
        if item:
            found["pi", computer] = Copy(item.version, [("", item.size, "")], item.complete, item, folder)
    return found


def _drop_unused(folder: str, copy: Copy | None) -> int:
    """Delete the files of a former copy that no other copy needs. Returns the bytes freed."""
    needed = {path for other in saved(folder).values() for path, _, _ in other.files}
    freed = 0
    for path, _, _ in copy.files if copy else []:
        if path not in needed and os.path.isfile(path):
            freed += os.path.getsize(path)
            os.remove(path)
            with contextlib.suppress(OSError):
                os.rmdir(os.path.dirname(path))
    return freed


def delete_saved(folder: str, program: str, computer: str) -> int:
    """Delete a saved copy. Files another kind of computer shares are kept."""
    copy = saved(folder).get((program, computer))
    if copy and copy.pi:
        with _pi_errors():
            return pi_offline.delete_saved(folder, copy.pi)
    try:
        os.remove(_record(folder, program, computer))
        return _drop_unused(folder, copy)
    except OSError as e:
        raise OllamaError(f"Could not delete {PROGRAMS[program]} for {computer}: {e.strerror or e}") from e


# ---- install ----

def needs_admin(program: str) -> bool:
    return program == "ollama" and sys.platform.startswith("linux") and _system_wide(find_ollama())


def cannot_install(program: str) -> str:
    """Why this app can't install or update a program here, or ""."""
    if program != "ollama" or not sys.platform.startswith("linux"):
        return ""
    path = find_ollama()
    if needs_admin(program):
        return "" if os.geteuid() == 0 or shutil.which("pkexec") else (
            "Ollama is installed for the whole system, so updating it needs admin rights, and there is no "
            "pkexec here to ask for your password. Use Ollama's own command from ollama.com/download.")
    if path and os.path.realpath(path) != os.path.realpath(_home(".local", "bin", "ollama")):
        return (f"Ollama was installed another way ({os.path.realpath(path)}). Update it the same way, "
                "for example with your system's software updates.")
    return ""


def _check(copy: Copy, on_progress, should_stop) -> None:
    done = 0
    for path, _size, digest in copy.files:
        checksum = hashlib.sha256()
        with open(path, "rb") as f:
            while data := f.read(CHUNK):
                if should_stop and should_stop():
                    raise Cancelled()
                checksum.update(data)
                done += len(data)
                if on_progress:
                    on_progress("checking", done, copy.size)
        if "sha256:" + checksum.hexdigest() != digest:
            raise OllamaError(f"{os.path.basename(path)} is damaged. Delete this copy and download it again.")


def install(program: str, copy: Copy, on_progress=None, should_stop=None) -> str:
    """Install from a saved copy and return a remark for the user, or "".

    It can be stopped until the installing itself starts.
    """
    problem = cannot_install(program)
    if problem:
        raise OllamaError(problem)
    if copy.pi:
        with _pi_errors():
            return pi_offline.install(copy.pi, copy.folder, _pi_progress(on_progress),
                                      should_stop or (lambda: False))
    paths = [path for path, _, _ in copy.files]
    try:
        _check(copy, on_progress, should_stop)
        if on_progress:
            on_progress("installing; this can take a few minutes"
                        + (". Enter your password when asked" if needs_admin(program) else ""), 0, 0)
        if program == "node":
            return _install_node(paths[0])
        if program == "python":
            return _install_python(paths[0], copy.version)
        if sys.platform.startswith("win"):
            return _install_ollama_windows(paths[0])
        if sys.platform == "darwin":
            return _install_ollama_mac(paths[0])
        return _install_ollama_linux(paths)
    except (OSError, subprocess.SubprocessError, pi.PiError) as e:
        raise OllamaError(str(e)) from e


def update_pi(on_progress=None, should_stop=None) -> None:
    with _pi_errors():
        pi.run(["update", "--self"], _pi_progress(on_progress), should_stop)


def _install_node(path: str) -> str:
    current = place_folder(path, pi.node_folder(), re.sub(r"\.(zip|tar\.gz)$", "", os.path.basename(path)))
    if os.name == "nt":
        pi_places.add_to_path([current, os.path.join(os.environ.get("APPDATA") or _home("AppData", "Roaming"), "npm")])
        if pi_places.installing_skips_certificates():
            pi_places.accept_any_certificate(True)
        return "Open a new terminal to use it there."
    return link_commands(os.path.join(current, "bin"), ("node", "npm", "npx"))


def _install_python(path: str, version: str) -> str:
    if os.name == "nt":
        code = _run_quietly([path, "/quiet", "InstallAllUsers=0", "InstallLauncherAllUsers=0", "PrependPath=1",
                             "Include_test=0"])
        if code not in (0, 3010):  # 3010: done, but Windows wants a restart
            raise OllamaError(f"Python's installer stopped with code {code}.")
        return "Restart this app to use it."
    current = place_folder(path, python_folder(), "python", version)
    link_commands(os.path.join(current, "bin"), ("python3", f"python{PYTHON_LINE}"))
    if installed("python").ours:
        return "Restart this app to use it."
    return ("This app keeps using the Python it was started with. launch.sh uses the new one when the "
            "system has none that works.")


def _run_quietly(command: list[str]) -> int:
    return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode


# Arguments: the folder to install in, and "user" or "system". For the whole system it runs as root,
# with the unpacked archive on standard input so that root never opens the user's files.
LINUX_SCRIPT = r"""
set -eu
umask 022
base=$1
scope=$2
old=$base/lib/ollama.previous
service=
ctl() { systemctl "--$scope" "$@"; }
if command -v systemctl >/dev/null 2>&1 && ctl show-environment >/dev/null 2>&1; then service=yes; fi
finish() {
    code=$?
    if [ "$code" -ne 0 ]; then
        if [ -e "$old/lib" ]; then rm -rf "$base/lib/ollama"; mv "$old/lib" "$base/lib/ollama"; fi
        if [ -e "$old/bin" ]; then rm -f "$base/bin/ollama"; mv "$old/bin" "$base/bin/ollama"; fi
        if [ -n "$service" ]; then ctl start ollama >/dev/null 2>&1 || true; fi
    fi
    rm -rf "$old"
    [ "$code" -eq 0 ] || exit 1  # other numbers would look like an answer from pkexec
}
if [ -e "$old" ]; then echo "$old is left from an install that was cut off. Look at it, then remove it."; exit 1; fi
if [ -n "$service" ]; then ctl stop ollama >/dev/null 2>&1 || true; fi
mkdir -p "$base/bin" "$base/lib"
mkdir "$old"
trap finish EXIT
if [ -e "$base/lib/ollama" ]; then mv "$base/lib/ollama" "$old/lib"; fi
if [ -e "$base/bin/ollama" ]; then mv "$base/bin/ollama" "$old/bin"; fi
tar -x --ignore-zeros --no-same-owner -f - -C "$base"
test -x "$base/bin/ollama"
if [ -n "$service" ] && [ "$scope" = system ]; then
    id ollama >/dev/null 2>&1 || useradd -r -s /bin/false -U -m -d /usr/share/ollama ollama
    for group in render video; do
        if getent group "$group" >/dev/null 2>&1; then usermod -a -G "$group" ollama; fi
    done
fi
if [ -n "$service" ]; then
    if ! ctl cat ollama >/dev/null 2>&1; then
        if [ "$scope" = system ]; then
            unit=/etc/systemd/system/ollama.service
            owner="User=ollama
Group=ollama"
        else
            unit=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/ollama.service
            owner=
            mkdir -p "${unit%/*}"
        fi
        cat > "$unit" <<UNIT
[Unit]
Description=Ollama Service

[Service]
ExecStart="$base/bin/ollama" serve
$owner
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
UNIT
    fi
    ctl daemon-reload
    ctl enable ollama
    ctl restart ollama
else
    echo "no service"
fi
"""
UNZSTD = "import shutil,sys\nfrom compression import zstd\nfor p in sys.argv[1:]:\n" \
         " with zstd.open(p) as f: shutil.copyfileobj(f, sys.stdout.buffer, 1 << 20)"


def _unpacker(paths: list[str]) -> list[str]:
    if shutil.which("zstd"):
        return ["zstd", "-dcq", "--", *paths]
    try:
        from compression import zstd  # noqa: F401 - Python 3.14 and newer
    except ImportError:
        raise OllamaError("Unpacking Ollama needs the program zstd. Install the package zstd first.") from None
    return [sys.executable, "-I", "-c", UNZSTD, *paths]


def _install_ollama_linux(paths: list[str]) -> str:
    admin = needs_admin("ollama")
    base = "/usr/local" if admin else _home(".local")
    os.makedirs(_home(".local"), exist_ok=True)
    unpacked = 2 * sum(os.path.getsize(p) for p in paths)  # a careful guess
    if shutil.disk_usage(base).free < unpacked:
        raise OllamaError(f"Not enough space in {base}: about {unpacked / 1e9:.0f} GB needed.")
    ask = ["pkexec"] if admin and os.geteuid() != 0 else []
    with subprocess.Popen(_unpacker(paths), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as unpack:
        done = subprocess.run([*ask, "/bin/sh", "-c", LINUX_SCRIPT, "sh", base, "system" if admin else "user"],
                              stdin=unpack.stdout, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors="replace")
        unpack.stdout.close()  # lets the unpacker end if nobody read all of it
    if done.returncode in (126, 127) and ask:
        raise OllamaError("No admin rights were given, so nothing was changed.")
    if done.returncode:
        lines = [line.strip() for line in done.stdout.splitlines() if line.strip()]
        raise OllamaError("It failed, and any previous version was put back. " + " ".join(lines[-3:])[:400])
    if "no service" in done.stdout:
        return "This system has no user services, so start it with: ~/.local/bin/ollama serve"
    return ""


def _install_ollama_windows(path: str) -> str:
    marker = os.path.join(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()), "Ollama")
    os.makedirs(marker, exist_ok=True)
    with open(os.path.join(marker, "upgraded"), "w"):
        pass  # tells Ollama to start without opening its window
    code = _run_quietly([path, "/VERYSILENT", "/NORESTART", "/SUPPRESSMSGBOXES"])
    if code:
        raise OllamaError(f"Ollama's installer stopped with code {code}.")
    return ""


def _install_ollama_mac(path: str) -> str:
    # Accounts without admin rights can't write to the shared folder.
    shared = os.path.exists("/Applications/Ollama.app") or os.access("/Applications", os.W_OK)
    apps = "/Applications" if shared else _home("Applications")
    os.makedirs(apps, exist_ok=True)
    app = os.path.join(apps, "Ollama.app")
    with tempfile.TemporaryDirectory() as work:
        subprocess.run(["ditto", "-x", "-k", path, work], check=True, capture_output=True)
        subprocess.run(["pkill", "-x", "Ollama"], capture_output=True)
        time.sleep(2)
        previous = os.path.join(work, "previous.app")
        if os.path.exists(app):
            shutil.move(app, previous)
        try:
            shutil.move(os.path.join(work, "Ollama.app"), app)
        except OSError:
            if os.path.exists(previous):
                shutil.move(previous, app)
            raise
    subprocess.run(["open", app, "--args", "hidden"], capture_output=True)
    return ""


def wait_until_ready(host: str, seconds: float = 30) -> str:
    """Version of the server once it answers, or "" if it doesn't in time."""
    end = time.monotonic() + seconds
    while not (version := server_version(host)) and time.monotonic() < end:
        time.sleep(1)
    return version
