"""Save Pi and its packages in a folder, and install them from it without internet.

Installing serves the folder to npm as its library, on 127.0.0.1, and then runs Pi's own
installer or `pi install`. The result is the same as an online install, so it can be updated
online later.

<folder>/pi/saved/<name>--<computer>.json   what was saved, with every npm package it needs
<folder>/pi/files/                          npm packages, Node.js and tools, shared by all of them
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import platform
import re
import shutil
import sys
import tarfile
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import pi, pi_places
from .pi import PiError, PiStopped

RELEASES = "https://pi.dev/api/installer/releases"
INSTALLERS = {"install.sh": "https://pi.dev/install.sh", "install.ps1": "https://pi.dev/install.ps1"}
NODE = "https://nodejs.org/dist"
NODE_LINE = "latest-v22.x"  # the one Pi's installer uses
GITHUB = "https://github.com"
# name -> (npm's names for the system and processor)
COMPUTERS = {
    "Linux": ("linux", "x64"), "Windows": ("win32", "x64"), "Mac (Apple chip)": ("darwin", "arm64"),
    "Mac (Intel)": ("darwin", "x64"), "Linux (ARM)": ("linux", "arm64"), "Windows (ARM)": ("win32", "arm64")}
TOOLS = {"fd": ("sharkdp/fd", "v", "fd-v{}-{}"), "rg": ("BurntSushi/ripgrep", "", "ripgrep-{}-{}")}
MANIFEST = ("dependencies", "optionalDependencies", "peerDependencies", "peerDependenciesMeta", "bin",
            "engines", "os", "cpu", "libc", "bundleDependencies", "hasInstallScript")
VERSION = re.compile(r"\d[\w.+-]*")
FILE = re.compile(r"[\w@][\w.@+~-]*")


@dataclass
class Saved:
    name: str
    version: str
    computer: str
    source: str = ""       # for `pi install`; empty for Pi itself
    about: str = ""
    size: int = 0
    complete: bool = True
    data: dict = field(default_factory=dict, repr=False)

    @property
    def is_pi(self) -> bool:
        return not self.source

    @property
    def id(self) -> str:
        return f"{self.name}|{self.computer}"


def this_computer() -> str:
    system = {"win32": "win32", "darwin": "darwin"}.get(sys.platform, "linux")
    chip = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    return next(name for name, kind in COMPUTERS.items() if kind == (system, chip))


def _files(folder: str) -> str:
    return os.path.join(folder, "pi", "files")


def _file(folder: str, name) -> str:
    """Path of a saved file. The name comes from the folder, so it is checked."""
    if not isinstance(name, str) or not FILE.fullmatch(name):
        raise PiError(f"The download folder has an unexpected file name: {str(name)[:80]}")
    return os.path.join(_files(folder), name)


# ---- reading from the internet ----

def _open(url: str, timeout: float = 30):
    if not url.startswith("https://"):
        raise PiError(f"{url} is not a safe address.")
    try:
        return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "model-testing"}),
                                      timeout=timeout)
    except urllib.error.HTTPError as e:
        raise PiError(f"{url} answered with error {e.code}.") from e
    except OSError as e:
        raise PiError(f"Could not reach {urllib.parse.urlsplit(url).hostname}. {getattr(e, 'reason', e)}") from e


def _get(url: str) -> bytes:
    try:
        with _open(url) as reply:
            return reply.read()
    except OSError as e:
        raise PiError(f"The connection to {urllib.parse.urlsplit(url).hostname} was lost. {e}") from e


def _matches(path: str, integrity: str) -> bool:
    """Does the file have this checksum? It is written as npm does: sha512-<base64>."""
    kind, _, expected = integrity.split()[-1].partition("-")
    if kind not in ("sha512", "sha384", "sha256", "sha1"):
        return False
    digest = hashlib.new(kind)
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return base64.b64encode(digest.digest()).decode() == expected.partition("?")[0]


def _checksum(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return "sha256-" + base64.b64encode(digest.digest()).decode()


def _download(url: str, path: str, integrity: str | None, stopped, count) -> str:
    """Save a file unless it is there already. Returns its checksum."""
    if os.path.exists(path) and (not integrity or _matches(path, integrity)):
        return integrity or _checksum(path)
    partial = f"{path}.{threading.get_ident()}.partial"
    try:
        for attempt in range(3):
            got = 0
            try:
                with _open(url) as reply, open(partial, "wb") as f:
                    while chunk := reply.read(1 << 18):
                        if stopped():
                            raise PiStopped()
                        f.write(chunk)
                        got += len(chunk)
                        count(len(chunk))
                    expected = reply.headers.get("Content-Length")
                if (integrity and _matches(partial, integrity)) or (
                        not integrity and (not expected or int(expected) == got)):
                    os.replace(partial, path)
                    return integrity or _checksum(path)
                problem = PiError(f"{os.path.basename(path)} arrived damaged. Try again.")
            except PiError as e:
                problem = e
                if isinstance(e.__cause__, urllib.error.HTTPError) and e.__cause__.code < 500:
                    break  # asking again won't help
            except OSError as e:
                if e.errno is not None and e.errno in (27, 28, 30, 13):  # full, read-only or too big
                    raise PiError(f"Could not save to the folder. {e.strerror}.") from e
                problem = PiError(f"The connection was lost. {e}")
            count(-got)
        raise problem
    finally:
        with contextlib.suppress(OSError):
            os.remove(partial)


def _download_all(jobs: list[tuple], folder: str, on_line, stopped) -> list[str | None]:
    """jobs: (url, file name, checksum or None, may it be missing?). Returns the checksums."""
    lock, state = threading.Lock(), {"bytes": 0, "files": 0}
    cancel = threading.Event()

    def count(number):
        with lock:
            state["bytes"] += number

    def fetch(job):
        url, name, integrity, optional = job
        if cancel.is_set() or stopped():
            raise PiStopped()
        try:
            return _download(url, _file(folder, name), integrity,
                             lambda: cancel.is_set() or stopped(), count)
        except PiError as e:
            if optional and isinstance(e.__cause__, urllib.error.HTTPError):
                return None
            raise

    results = [None] * len(jobs)
    with ThreadPoolExecutor(6) as pool:
        waiting = {pool.submit(fetch, job): i for i, job in enumerate(jobs)}
        try:
            for done in as_completed(waiting):
                results[waiting[done]] = done.result()
                state["files"] += 1
                on_line(f"Downloading: {state['files']} of {len(jobs)} files, {state['bytes'] / 1e6:,.0f} MB")
        except BaseException:
            cancel.set()
            raise
    return results


# ---- saving ----

def _suits(entry: dict, computer: str) -> bool:
    """Is this npm package meant for that kind of computer?"""
    system, chip = COMPUTERS[computer]
    for key, mine in (("os", system), ("cpu", chip), ("libc", "glibc" if system == "linux" else None)):
        wanted = entry.get(key) or []
        wanted = [wanted] if isinstance(wanted, str) else wanted
        if mine is None or not wanted:
            continue
        if f"!{mine}" in wanted or (any(not w.startswith("!") for w in wanted)
                                    and mine not in wanted and "any" not in wanted):
            return False
    return True


def _npm_packages(lock: dict, computer: str, checksums=None) -> dict[str, dict]:
    """name@version -> details, for everything in a package-lock.json.

    checksums: name@version -> checksum, for those the lock file has none for.
    """
    found = {}
    for path, entry in (lock.get("packages") or {}).items():
        if not path or entry.get("link") or entry.get("inBundle"):
            continue
        name = entry.get("name") or path.rpartition("node_modules/")[2]
        version, url = str(entry.get("version") or ""), str(entry.get("resolved") or "")
        integrity = entry.get("integrity") or (checksums or {}).get(f"{name}@{version}")
        if not url.startswith("https://") or not integrity:
            raise PiError(f"It needs {name}, which is not in the npm library, so it can't be saved.")
        if not pi.NPM_NAME.fullmatch(name) or not VERSION.fullmatch(version):
            raise PiError(f"npm gave an unexpected name: {name[:80]} {version[:40]}")
        manifest = {key: entry[key] for key in MANIFEST if key in entry}
        if entry.get("hasShrinkwrap"):
            manifest["_hasShrinkwrap"] = True
        found[f"{name}@{version}"] = {
            "name": name, "version": version, "url": url, "integrity": integrity,
            # Kept in the list without its file, so npm knows it can be skipped.
            "file": f"{name.replace('/', '+')}-{version}.tgz" if _suits(entry, computer) else None,
            "manifest": manifest}
    return found


def _jobs(packages: dict) -> list[tuple]:
    return [(p["url"], p["file"], p["integrity"], False) for p in packages.values() if p["file"]]


def _record(folder: str, name: str, computer: str) -> str:
    system, chip = COMPUTERS[computer]
    return os.path.join(folder, "pi", "saved", f"{name.replace('/', '+')}--{system}-{chip}.json")


def _save_record(folder: str, name: str, computer: str, data: dict) -> None:
    path = _record(folder, name, computer)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".partial", "w", encoding="utf-8") as f:
        json.dump({"name": name, "computer": computer, **data}, f)
    before = {f for s in list_saved(folder) if (s.name, s.computer) == (name, computer)
              for f in _used_files(s.data)}
    os.replace(path + ".partial", path)
    # Files of the version this replaces, unless something else needs them too.
    for old in before - {f for s in list_saved(folder) for f in _used_files(s.data)}:
        with contextlib.suppress(OSError, PiError):
            os.remove(_file(folder, old))


@contextlib.contextmanager
def _saving(folder: str):
    try:
        os.makedirs(_files(folder), exist_ok=True)
        yield
    except OSError as e:
        raise PiError(f"Could not save to {folder}. {e.strerror or e}") from e


def _latest_tag(repo: str) -> str:
    with _open(f"{GITHUB}/{repo}/releases/latest") as reply:  # leads to the newest release
        tag = urllib.parse.unquote(urllib.parse.urlsplit(reply.geturl()).path.rpartition("/")[2])
    if not re.fullmatch(r"v?\d[\w.]*", tag):
        raise PiError(f"Could not find the newest version of {repo}.")
    return tag.removeprefix("v")


def latest_pi() -> str:
    """Version of the newest Pi. Needs internet."""
    try:
        version = str(json.loads(_get(f"{RELEASES}/latest"))["version"])
    except (ValueError, KeyError, TypeError) as e:
        raise PiError("Pi's website gave an unexpected answer. Try again later.") from e
    if not VERSION.fullmatch(version):
        raise PiError("Pi's website gave an unexpected answer. Try again later.")
    return version


def save_pi(folder: str, computer: str, on_line, stopped) -> str:
    """Save Pi, Node.js and the two search tools Pi downloads when it first starts."""
    system, chip = COMPUTERS[computer]
    with _saving(folder):
        on_line("Looking up the newest Pi…")
        try:
            release = json.loads(_get(f"{RELEASES}/latest"))
            version = str(release["version"])
            if not VERSION.fullmatch(version):
                raise ValueError(version)
            data = {"version": version, "about": "The Pi coding agent, with Node.js", "release": release,
                    "package": json.loads(_get(f"{RELEASES}/{version}/package.json")),
                    "lock": json.loads(_get(f"{RELEASES}/{version}/package-lock.json"))}
            checksums = {f"{p['name']}@{p['version']}": p["integrity"] for p in release["packages"]}
        except (ValueError, KeyError, TypeError) as e:
            raise PiError("Pi's website gave an unexpected answer. Try again later.") from e
        data["packages"] = _npm_packages(data["lock"], computer, checksums)

        kind = "win" if system == "win32" else system
        ending = ".zip" if system == "win32" else ".tar.gz"
        sums = _get(f"{NODE}/{NODE_LINE}/SHASUMS256.txt").decode()
        node = re.search(rf"^([0-9a-f]{{64}})\s+(node-v[\d.]+-{kind}-{chip}{re.escape(ending)})$", sums, re.M)
        if not node:
            raise PiError(f"There is no Node.js for {computer}.")
        extras = [(f"{NODE}/{NODE_LINE}/{node[2]}", node[2],
                   "sha256-" + base64.b64encode(bytes.fromhex(node[1])).decode(), False)]
        long_chip = "aarch64" if chip == "arm64" else "x86_64"
        target = {"linux": f"{long_chip}-unknown-linux-musl.tar.gz", "darwin": f"{long_chip}-apple-darwin.tar.gz",
                  "win32": f"{long_chip}-pc-windows-msvc.zip"}[system]
        for tool, (repo, prefix, asset) in TOOLS.items():
            number = "10.3.0" if (tool, system, chip) == ("fd", "darwin", "x64") else _latest_tag(repo)
            name = asset.format(number, target)
            extras.append((f"{GITHUB}/{repo}/releases/download/{prefix}{number}/{name}", name, None, True))
        script = "install.ps1" if system == "win32" else "install.sh"
        text = _get(INSTALLERS[script])
        # The checksum is in the name, so that a changed script doesn't replace the one of an earlier copy.
        script_name = f"{version}-{hashlib.sha256(text).hexdigest()[:12]}-{script}"
        with open(_file(folder, script_name), "wb") as f:
            f.write(text)
        jobs = _jobs(data["packages"])
        sums = _download_all(jobs + extras, folder, on_line, stopped)[len(jobs):]
        data["node"], *tools = [{"file": job[1], "integrity": checksum}
                                for job, checksum in zip(extras, sums)]
        data["tools"] = {name: tool for name, tool in zip(TOOLS, tools) if tool["integrity"]}
        data["installer"] = {"file": script_name, "integrity": _checksum(_file(folder, script_name))}
        _save_record(folder, pi.PI_PACKAGE, computer, data)
    return version


def _npm() -> tuple[str, dict]:
    env = pi.environment()
    npm = shutil.which("npm", path=env["PATH"])
    if not npm:
        raise PiError("Saving packages needs npm, which comes with Node.js. Install Pi or Node.js first.")
    return npm, env


def _compiled_parts(packages: dict, computer: str) -> list[tuple[str, str]]:
    """(address, name) of ready-made binaries that packages fetch from GitHub while installing."""
    system, chip = COMPUTERS[computer]
    wanted = [p for p in packages.values() if p["file"] and p["manifest"].get("hasInstallScript")
              and "prebuild-install" in (p["manifest"].get("dependencies") or {})]
    if not wanted:
        return []
    # They differ per Node.js version; the other computer may have any of the current ones.
    numbers = {}
    for release in json.loads(_get(f"{NODE}/index.json")):
        major = int(release["version"][1:].partition(".")[0])
        if major >= 22 and major % 2 == 0:
            numbers.setdefault(major, release["modules"])
    found = []
    for p in wanted:
        info = json.loads(_get(f"{pi.NPM}/{p['name'].replace('/', '%2F')}/{p['version']}"))
        repository = info.get("repository")
        repository = repository.get("url") if isinstance(repository, dict) else repository
        repo = re.search(r"github\.com[/:]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", str(repository or ""))
        if not repo:
            continue
        for number in numbers.values():
            name = f"{p['name'].rpartition('/')[2]}-v{p['version']}-node-v{number}-{system}-{chip}.tar.gz"
            found.append((f"{GITHUB}/{repo[1]}/releases/download/v{p['version']}/{name}", name))
    return found


def save_package(source: str, folder: str, computer: str, on_line, stopped) -> str:
    """Save a Pi package with everything it needs. Returns its version."""
    name = pi._npm_name(source)
    if not name:
        raise PiError("Only packages from npm can be saved, not ones from git or a folder.")
    npm, env = _npm()
    with _saving(folder), tempfile.TemporaryDirectory() as work:
        on_line(f"Looking up what {name} needs…")
        with open(os.path.join(work, "package.json"), "w", encoding="utf-8") as f:
            f.write('{"name": "saved", "private": true}')
        # The same choices as Pi makes when it installs a package.
        pi.execute([npm, "install", source.removeprefix("npm:"), "--package-lock-only", "--ignore-scripts",
                    "--legacy-peer-deps", "--no-audit", "--no-fund"], work, env, None, stopped)
        try:
            with open(os.path.join(work, "package-lock.json"), encoding="utf-8") as f:
                lock = json.load(f)
            version = lock["packages"][f"node_modules/{name}"]["version"]
        except (OSError, ValueError, KeyError) as e:
            raise PiError(f"npm could not work out what {name} needs.") from e
        packages = _npm_packages(lock, computer)
        try:
            parts = _compiled_parts(packages, computer)
        except (ValueError, KeyError, TypeError) as e:
            raise PiError(f"Could not look up the compiled parts of {name}.") from e
        jobs = _jobs(packages)
        sums = _download_all(jobs + [(url, part, None, True) for url, part in parts], folder, on_line, stopped)
        with contextlib.suppress(PiError, ValueError):
            about = str(json.loads(_get(f"{pi.NPM}/{name.replace('/', '%2F')}/{version}")).get("description") or "")
            parts_saved = [{"url": url, "file": part, "integrity": checksum}
                           for (url, part), checksum in zip(parts, sums[len(jobs):]) if checksum]
            _save_record(folder, name, computer, {"version": version, "source": source, "about": about,
                                                  "packages": packages, "parts": parts_saved})
            return version
        raise PiError(f"Could not read about {name} on npm. Try again.")


# ---- what is in the folder ----

def _used_files(data: dict) -> list[str]:
    extras = [data.get("node"), data.get("installer"), *(data.get("tools") or {}).values(),
              *(data.get("parts") or [])]
    return [p["file"] for p in data["packages"].values() if p["file"]] + [e["file"] for e in extras if e]


def list_saved(folder: str) -> list[Saved]:
    """Pi first, then packages by name."""
    found = []
    saved = os.path.join(folder, "pi", "saved")
    try:
        names = sorted(os.listdir(saved))
        sizes = {e.name: e.stat().st_size for e in os.scandir(_files(folder))}
    except OSError:
        return []
    for name in names:
        if not name.endswith(".json") or name.startswith("."):
            continue
        try:
            with open(os.path.join(saved, name), encoding="utf-8") as f:
                data = json.load(f)
            files = set(_used_files(data))
            item = Saved(str(data["name"]), str(data["version"]), str(data["computer"]),
                         str(data.get("source") or ""), str(data.get("about") or ""),
                         sum(sizes.get(f, 0) for f in files), all(f in sizes for f in files), data)
            if item.computer not in COMPUTERS or (item.is_pi and item.name != pi.PI_PACKAGE) or (
                    item.source and pi._npm_name(item.source) != item.name):
                continue
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        found.append(item)
    return sorted(found, key=lambda s: (not s.is_pi, s.name.lower(), s.computer))


def saved_pi(folder: str, computer: str) -> Saved | None:
    return next((s for s in list_saved(folder) if s.is_pi and s.computer == computer), None)


def delete_saved(folder: str, item: Saved) -> int:
    """Delete a saved copy, except files that others also use. Returns the bytes freed."""
    freed = 0
    try:
        os.remove(_record(folder, item.name, item.computer))
        for name in set(_used_files(item.data)) - {f for s in list_saved(folder) for f in _used_files(s.data)}:
            path = _file(folder, name)
            if os.path.isfile(path):
                size = os.path.getsize(path)
                os.remove(path)
                freed += size
    except OSError as e:
        raise PiError(f"Could not delete {item.name} for {item.computer}. {e.strerror or e}") from e
    return freed


# ---- installing ----

class _Library:
    """Serves the saved packages the way registry.npmjs.org and Pi's website do."""

    def __init__(self, folder: str, data: dict):
        self.documents, self.files = {}, {}
        by_name = {}
        for p in data["packages"].values():
            by_name.setdefault(p["name"], []).append(p)
            if p["file"]:
                self.files[urllib.parse.urlsplit(p["url"]).path] = _file(folder, p["file"])
        for name, versions in by_name.items():
            newest = versions[0]["version"]
            for p in versions:
                if pi.is_newer(p["version"], newest):
                    newest = p["version"]
            self.documents[f"/{name}"] = {
                "name": name, "dist-tags": {"latest": newest},
                "versions": {p["version"]: {
                    **p["manifest"], "name": name, "version": p["version"],
                    # The real address, so that it is the one npm remembers.
                    "dist": {"tarball": p["url"], "integrity": p["integrity"]}} for p in versions}}
        root = data["name"]
        if root in by_name:
            self.documents[f"/{root}"]["dist-tags"]["latest"] = data["version"]
        if "release" in data:
            self.documents["/pi-release/latest"] = data["release"]
            self.documents[f"/pi-release/{data['version']}/package.json"] = data["package"]
            self.documents[f"/pi-release/{data['version']}/package-lock.json"] = data["lock"]

    def __enter__(self) -> str:
        library = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
                try:
                    if path in library.documents:
                        body = json.dumps(library.documents[path]).encode()
                        self.reply(200, "application/json", len(body))
                        self.wfile.write(body)
                    elif path in library.files:
                        with open(library.files[path], "rb") as f:
                            self.reply(200, "application/octet-stream", os.fstat(f.fileno()).st_size)
                            shutil.copyfileobj(f, self.wfile, 1 << 20)
                    else:
                        self.reply(404, "application/json", 2)
                        self.wfile.write(b"{}")
                except OSError:
                    self.close_connection = True  # npm went away, or the drive was unplugged

            def reply(self, code, kind, length):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(length))
                self.end_headers()

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self.server.server_port}"

    def __exit__(self, *_args):
        self.server.shutdown()
        self.server.server_close()


def _npm_settings(library: str, cache: str) -> dict:
    here = ",".join(filter(None, [os.environ.get("NO_PROXY") or os.environ.get("no_proxy"), "127.0.0.1"]))
    return {"npm_config_registry": library + "/", "npm_config_replace_registry_host": "npmjs",
            "npm_config_cache": cache, "npm_config_audit": "false", "npm_config_fund": "false",
            "npm_config_update_notifier": "false", "npm_config_fetch_retries": "0",
            "npm_config_offline": "false", "npm_config_prefer_offline": "false",
            "NO_PROXY": here, "no_proxy": here}


def _unpack(path: str, target: str) -> None:
    try:
        if path.endswith(".zip"):
            with zipfile.ZipFile(path) as archive:
                archive.extractall(target)  # drops unsafe paths itself
            return
        with tarfile.open(path) as archive:
            if hasattr(tarfile, "data_filter"):
                archive.extractall(target, filter="data")
            else:
                archive.extractall(target)
    except (tarfile.TarError, zipfile.BadZipFile, EOFError, OSError) as e:
        raise PiError(f"Could not unpack {os.path.basename(path)}. {e}") from e


def _checked(folder: str, item: dict) -> str:
    path = _file(folder, item["file"])
    if not _matches(path, item["integrity"]):
        raise PiError(f"{item['file']} in the download folder is damaged. Copy the folder again.")
    return path


def _node_is_ready() -> bool:
    env = pi.environment()
    node = shutil.which("node", path=env["PATH"])
    if not node or not shutil.which("npm", path=env["PATH"]):
        return False
    try:
        found = re.search(r"v(\d+)\.(\d+)", pi.execute([node, "--version"], tempfile.gettempdir(), env, timeout=20))
    except PiError:
        return False
    return bool(found) and (int(found[1]), int(found[2])) >= (22, 19)


def _install_node(folder: str, item: dict) -> None:
    """Put Node.js where Pi's own installer does, for this user only."""
    place_folder(_checked(folder, item), pi.node_folder(), re.sub(r"\.(zip|tar\.gz)$", "", item["file"]))


def place_folder(archive: str, base: str, inside: str, name: str = "") -> str:
    """Unpack the folder `inside` an archive as base/name, and point base/current at it."""
    os.makedirs(base, exist_ok=True)
    name = name or inside
    current = os.path.join(base, "current")
    with tempfile.TemporaryDirectory(dir=base) as work:
        _unpack(archive, work)
        if os.name == "nt":
            try:
                pi.replace_folder(os.path.join(work, inside), current)
            except PermissionError as e:
                raise PiError(f"{current} is in use. Close Pi and other programs that run on it, then try again.") from e
            return current
        target = os.path.join(base, name)
        if not os.path.isdir(target):
            os.replace(os.path.join(work, inside), target)
        link = os.path.join(work, "current")
        os.symlink(target, link)
        os.replace(link, current)
    return current


def link_commands(folder: str, names: tuple[str, ...]) -> str:
    """Make commands available in ~/.local/bin, unless the computer already has them."""
    target = os.path.expanduser("~/.local/bin")
    os.makedirs(target, exist_ok=True)
    for name in names:
        link = os.path.join(target, name)
        source = os.path.join(folder, name)
        # Never replace or hide a command that came from somewhere else.
        if not os.path.exists(source) or shutil.which(name) or os.path.lexists(link):
            continue
        os.symlink(source, link)
    return "" if target in os.environ.get("PATH", "").split(os.pathsep) else (
        f"To use it in a terminal, add {target} to your PATH.")


def _install_tools(folder: str, tools: dict) -> None:
    """Search tools that Pi would otherwise download when it first starts."""
    ending = ".exe" if os.name == "nt" else ""
    target = os.path.join(pi.agent_dir(), "bin")
    os.makedirs(target, exist_ok=True)
    for tool, item in tools.items():
        path = os.path.join(target, tool + ending)
        if tool not in TOOLS or os.path.exists(path):
            continue
        with tempfile.TemporaryDirectory(dir=target) as work:
            _unpack(_checked(folder, item), work)
            for place, _folders, files in os.walk(work):
                if tool + ending in files:
                    os.chmod(os.path.join(place, tool + ending), 0o755)
                    os.replace(os.path.join(place, tool + ending), path)
                    break


def install(item: Saved, folder: str, on_line, stopped) -> str:
    """Install Pi or a package from the folder. Returns a remark for the user, or nothing."""
    if item.computer != this_computer():
        raise PiError(f"This copy is for {item.computer}. This computer needs one for {this_computer()}.")
    if not item.complete:
        raise PiError(f"Some files of {item.name} are missing. Copy the whole folder again, or save it again.")
    data = item.data
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as cache, _Library(folder, data) as library:
            env = _npm_settings(library, cache)
            if item.is_pi:
                return _install_pi(data, folder, env, library, on_line, stopped)
            prebuilt = os.path.join(cache, "_prebuilds")
            os.makedirs(prebuilt)
            for part in data.get("parts") or []:
                # Where prebuild-install looks before it goes online.
                key = hashlib.sha512(part["url"].encode()).hexdigest()[:6]
                shutil.copyfile(_checked(folder, part), os.path.join(
                    prebuilt, f"{key}-{re.sub(r'[^a-zA-Z0-9.]+', '-', part['file'])}"))
            on_line(f"Installing {item.name}…")
            try:
                pi.run(["install", item.source], on_line, stopped, env=env)
                return ""
            except PiError:
                if not any(p["manifest"].get("hasInstallScript") for p in data["packages"].values()):
                    raise
                # Something wanted the internet while setting itself up.
                on_line(f"Installing {item.name} without its setup steps…")
                pi.run(["install", item.source], on_line, stopped, env={**env, "npm_config_ignore_scripts": "true"})
                return "Its setup steps need internet and were skipped, so some of it may not work."
    except (OSError, KeyError, TypeError) as e:
        raise PiError(f"Could not install {item.name} from the folder. {e}") from e


def _install_pi(data, folder, env, library, on_line, stopped) -> str:
    pi_places.trust_system_certificates()
    if not _node_is_ready():
        on_line("Installing Node.js…")
        _install_node(folder, data["node"])
    on_line(f"Installing Pi {data['version']}…")
    script = _checked(folder, data["installer"])
    command = (["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script] if os.name == "nt"
               else ["sh", script])
    settings = {**pi.environment(pi.find_pi()), **env, "PI_INSTALLER_API_BASE": f"{library}/pi-release"}
    pi.execute(command, os.path.expanduser("~"), settings, on_line, stopped)
    _install_tools(folder, data.get("tools") or {})
    if not pi.find_pi():
        raise PiError("Pi's installer finished, but Pi was not found.")
    found = pi.version()
    remarks = [] if found == data["version"] else [f"Pi reports version {found}."]
    if os.name != "nt" and not shutil.which("pi"):
        # Without a terminal, Pi's installer doesn't make its command available.
        remarks.append(link_commands(os.path.dirname(pi.find_pi()), ("pi",)))
    return " ".join(filter(None, remarks))
