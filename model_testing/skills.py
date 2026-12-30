"""Skills of the Pi coding agent: folders with a SKILL.md that teach it a kind of work.

They are found on skills.sh, downloaded from GitHub, and saved as plain folders in
<offline folder>/pi/skills/. A small file in each installed skill remembers where it came from.
"""
from __future__ import annotations

import contextlib
import functools
import hashlib
import io
import json
import os
import re
import shutil
import stat
import tempfile
import urllib.parse
import zipfile
from dataclasses import dataclass

from . import pi
from .pi import PiError, PiStopped
from .pi_offline import _get, _open

DIRECTORY = "https://skills.sh"
SOURCE_FILE = ".source.json"
REPO = re.compile(r"[A-Za-z0-9][\w.-]*/[\w.-]+")
NAME = re.compile(r"[A-Za-z0-9][\w.-]{0,63}")
MOST_BYTES = 300 * 10**6   # of a repository, packed or not
SKIP = {".git", "node_modules", "__pycache__", ".venv"}


@dataclass
class Skill:
    name: str
    about: str
    folder: str            # as Pi finds it; may be a link
    package: str = ""      # the Pi package it belongs to
    shared: bool = False   # in ~/.agents/skills, which other programs use too
    repo: str = ""         # on GitHub, if known
    path: str = ""         # inside that repository
    original: str = ""     # contents() when it was installed
    needs: str = ""

    @property
    def linked(self) -> bool:
        return os.path.islink(self.folder)

    @property
    def id(self) -> str:
        return f"skill|{self.folder}"

    @property
    def changed(self) -> bool:
        """Was it edited after it was installed?"""
        return bool(self.original) and self.original != contents(self.folder)


# ---- reading a skill ----

def _describe(text: str) -> dict:
    """The simple `key: value` lines at the top of a SKILL.md, including folded ones."""
    top = re.match(r"\ufeff?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(\r?\n|$)", text, re.S)
    found, key = {}, None
    for line in (top[1].splitlines() if top else []):
        start = re.match(r"([\w-]+):(?:\s+(.*))?$", line)
        if start:
            key, value = start[1], (start[2] or "").strip()
            found[key] = "" if re.fullmatch(r"[|>][+-]?\d?", value) else value
        elif key and line[:1] in " \t":
            found[key] = f"{found[key]} {line.strip()}".strip()
    for key, value in found.items():
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
            quote, value = value[0], value[1:-1]
            found[key] = value.replace("''", "'") if quote == "'" else value.replace('\\"', '"')
    return found


def read_skill(folder: str, **more) -> Skill | None:
    try:
        with open(os.path.join(folder, "SKILL.md"), encoding="utf-8", errors="replace") as f:
            top = _describe(f.read(20000))
    except OSError:
        return None
    try:
        with open(os.path.join(folder, SOURCE_FILE), encoding="utf-8") as f:
            source = {k: v for k, v in dict(json.load(f)).items() if isinstance(v, str)}
    except (OSError, ValueError, TypeError):
        source = {}
    name = top.get("name") or os.path.basename(folder)
    if not NAME.fullmatch(name):
        name = re.sub(r"[^\w.-]+", "-", name).strip("-.")[:64] or "skill"
    repo = source.get("repo", "")
    return Skill(name, top.get("description", ""), folder, repo=repo if REPO.fullmatch(repo) else "",
                 path=source.get("path", ""), original=source.get("contents", ""),
                 needs=top.get("compatibility", ""), **more)


def _find(root: str, depth: int = 5) -> list[str]:
    """Folders with a SKILL.md, as Pi looks for them: not inside one another."""
    if os.path.isfile(os.path.join(root, "SKILL.md")):
        return [root]
    try:
        inside = sorted(e.path for e in os.scandir(root) if e.is_dir() and e.name not in SKIP
                        and not e.name.startswith((".new-", ".old-", ".was-")))  # being replaced
    except OSError:
        return []
    return [found for folder in inside for found in _find(folder, depth - 1)] if depth else []


def _inside(top: str, path: str) -> bool:
    try:
        return os.path.commonpath([top, path]) == top
    except ValueError:  # on another drive
        return False


def _files(folder: str) -> list[tuple[str, str]]:
    """(relative path, full path) of its files. Links that lead out of the skill are left out."""
    top, found = os.path.realpath(folder), []
    for place, folders, names in os.walk(top):
        folders[:] = sorted(f for f in folders if f not in SKIP)
        for name in sorted(names):
            path = os.path.join(place, name)
            real = os.path.realpath(path)
            if name != SOURCE_FILE and os.path.isfile(real) and _inside(top, real):
                found.append((os.path.relpath(path, top).replace(os.sep, "/"), path))
    return found


@functools.lru_cache(512)
def _hash(files: tuple) -> str:
    digest = hashlib.sha256()
    for relative, path, _size, _time in files:
        with open(path, "rb") as f:
            data = f.read()
        digest.update(f"{relative}\0{len(data)}\0".encode() + data)
    return digest.hexdigest()


def contents(folder: str) -> str:
    """Changes when any file in the skill does."""
    try:
        return _hash(tuple((relative, path, os.stat(path).st_size, os.stat(path).st_mtime_ns)
                           for relative, path in _files(folder)))
    except OSError:
        return ""


def size(folder: str) -> int:
    total = 0
    for _relative, path in _files(folder):
        with contextlib.suppress(OSError):
            total += os.path.getsize(path)
    return total


# ---- installed ----

def skills_dir() -> str:
    return os.path.join(pi.agent_dir(), "skills")


def installed() -> list[Skill]:
    """Every skill Pi loads for this user. With equal names, Pi keeps the first."""
    settings = pi._read("settings.json")
    places = [(skills_dir(), {}), (os.path.expanduser("~/.agents/skills"), {"shared": True})]
    extra = settings.get("skills")
    for path in extra if isinstance(extra, list) else []:
        if isinstance(path, str) and path and path[0] not in "!+-":
            places.append((os.path.normpath(os.path.join(pi.agent_dir(), os.path.expanduser(path))), {}))
    filtered = {item.get("source") for item in settings.get("packages") or []
                if isinstance(item, dict) and item.get("skills") == []}
    for package in pi.packages():
        if package.source in filtered:
            continue
        folder = pi._package_folder(package.source)
        try:
            with open(os.path.join(folder, "package.json"), encoding="utf-8") as f:
                parts = (json.load(f).get("pi") or {}).get("skills", ["skills"])
        except (OSError, ValueError, AttributeError):
            continue
        for part in parts if isinstance(parts, list) else []:
            if isinstance(part, str) and part[:1] not in "!+-":
                part = part.split("*")[0]
                places.append((os.path.normpath(os.path.join(folder, part)), {"package": package.name}))
    found, seen = [], set()
    for root, more in places:
        for folder in _find(root):
            skill = read_skill(folder, **more)
            real = os.path.realpath(folder)
            if skill and real not in seen:
                seen.add(real)
                found.append(skill)
    return sorted(found, key=lambda s: (bool(s.package), s.name.lower()))


def _copy(source: str, target: str, origin: dict) -> None:
    """Put a copy of a skill at `target`, replacing what is there in one step."""
    parent = os.path.dirname(target)
    try:
        os.makedirs(parent, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=parent, prefix=".new-") as work:
            new = os.path.join(work, "new")
            for relative, path in _files(source):
                place = os.path.join(new, *relative.split("/"))
                os.makedirs(os.path.dirname(place), exist_ok=True)
                shutil.copyfile(path, place)
                if os.access(path, os.X_OK):
                    os.chmod(place, 0o755)
            if origin.get("repo"):
                with open(os.path.join(new, SOURCE_FILE), "w", encoding="utf-8") as f:
                    json.dump(origin, f, indent=2)
            pi.replace_folder(new, target)
    except OSError as e:
        raise PiError(f"Could not save the skill in {parent}. {e.strerror or e}") from e


def _add(skill: Skill, origin: dict) -> None:
    """Install a copy of `skill`, unless something else has its name."""
    same = [s for s in installed() if s.name == skill.name]
    if same:
        raise PiError(f"A skill named {skill.name} is already installed, in {same[0].folder}.")
    target = os.path.join(skills_dir(), skill.name)
    if os.path.lexists(target):
        raise PiError(f"{target} already exists.")
    _copy(skill.folder, target, origin)


def remove(skill: Skill) -> None:
    """Delete a skill. For a link, only the link goes."""
    if skill.package:
        raise PiError(f"{skill.name} belongs to the package {skill.package}.")
    try:
        if skill.linked:
            os.unlink(skill.folder)
        else:
            shutil.rmtree(skill.folder)
    except OSError as e:
        raise PiError(f"Could not remove {skill.name}. {e.strerror or e}") from e


# ---- finding and downloading ----

def repo_of(text: str) -> str | None:
    """owner/name, if that or a GitHub address was typed."""
    text = re.sub(r"^(git:)?(https://)?(www\.)?github\.com/", "", text.strip())
    text = "/".join(text.split("/")[:2]).removesuffix(".git")
    return text if REPO.fullmatch(text) else None


def search(words: str) -> list[dict]:
    """Skills on skills.sh, most used first."""
    try:
        listed = json.loads(_get(f"{DIRECTORY}/api/search?{urllib.parse.urlencode({'q': words, 'limit': 50})}"))
        found = []
        for item in listed["skills"]:
            name, repo = str(item.get("skillId") or item.get("name") or ""), str(item.get("source") or "")
            if REPO.fullmatch(repo) and name:  # a few come from other websites
                found.append({"id": f"{repo}|{name}", "name": name, "repo": repo, "path": "", "about": "",
                              "installs": int(item.get("installs") or 0),
                              "page": f"{DIRECTORY}/{repo}/{urllib.parse.quote(name)}"})
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise PiError("skills.sh gave an unexpected answer. Try again later.") from e
    return sorted({f["id"]: f for f in found}.values(), key=lambda f: -f["installs"])


@contextlib.contextmanager
def repository(repo: str, on_line, stopped):
    """Download a GitHub repository for a moment; gives its folder."""
    if not REPO.fullmatch(repo):
        raise PiError(f"{repo[:80]} is not a GitHub repository.")
    data = io.BytesIO()
    try:
        with _open(f"https://codeload.github.com/{repo}/zip/HEAD") as reply:
            while chunk := reply.read(1 << 18):
                if stopped():
                    raise PiStopped()
                data.write(chunk)
                on_line(f"Downloading {repo}: {data.tell() / 1e6:.1f} MB")
                if data.tell() > MOST_BYTES:
                    raise PiError(f"{repo} is too big to be a collection of skills.")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
            with zipfile.ZipFile(data) as archive:
                items = archive.infolist()
                if sum(i.file_size for i in items) > MOST_BYTES:
                    raise PiError(f"{repo} is too big to be a collection of skills.")
                for item in items:
                    mode = item.external_attr >> 16
                    if stat.S_ISLNK(mode):
                        continue
                    path = archive.extract(item, work)  # drops unsafe paths itself
                    if mode & 0o100 and not item.is_dir():
                        os.chmod(path, 0o755)
            inside = os.listdir(work)
            yield os.path.join(work, inside[0]) if len(inside) == 1 else work
    except zipfile.BadZipFile as e:
        raise PiError(f"{repo} arrived damaged. Try again.") from e
    except OSError as e:
        raise PiError(f"Could not download {repo}. {e.strerror or e}") from e


def _in_repository(root: str) -> list[tuple[str, Skill]]:
    """(path in the repository, skill) for every skill in it."""
    found = []
    for place, folders, names in os.walk(root):
        folders[:] = sorted(f for f in folders if f not in SKIP)
        if "SKILL.md" in names:
            skill = read_skill(place)
            if skill:
                if place == root and not NAME.fullmatch(skill.name):
                    continue
                found.append((os.path.relpath(place, root).replace(os.sep, "/"), skill))
            folders[:] = []
    return found


def list_repository(repo: str, on_line, stopped) -> list[dict]:
    with repository(repo, on_line, stopped) as root:
        return [{"id": f"{repo}|{path}", "name": skill.name, "repo": repo, "path": path, "installs": None,
                 "about": skill.about, "page": f"https://github.com/{repo}/tree/HEAD/{urllib.parse.quote(path)}"}
                for path, skill in _in_repository(root)]


def _pick(root: str, repo: str, name: str, path: str) -> tuple[str, Skill]:
    listed = _in_repository(root)
    for test in (lambda p, s: path and p == path, lambda p, s: s.name == name,
                 lambda p, s: p.rpartition("/")[2] == name):
        for found, skill in listed:
            if test(found, skill):
                return found, skill
    raise PiError(f"{name} was not found in {repo}. It may have been moved or renamed.")


def _origin(repo: str, path: str, skill: Skill) -> dict:
    return {"repo": repo, "path": path, "contents": contents(skill.folder)}


def install(name: str, repo: str, path: str, on_line, stopped) -> str:
    """Install a skill from GitHub. Returns its name."""
    with repository(repo, on_line, stopped) as root:
        path, skill = _pick(root, repo, name, path)
        _add(skill, _origin(repo, path, skill))
        return skill.name


def update(chosen: list[Skill], on_line, stopped) -> list[str]:
    """Get the newest version of skills with a known origin. Returns the names that changed.

    One that fails does not keep the others from being updated. Raises PiError about those afterwards.
    """
    changed, problems = [], []
    for repo in dict.fromkeys(s.repo for s in chosen if s.repo):
        try:
            with repository(repo, on_line, stopped) as root:
                for skill in (s for s in chosen if s.repo == repo):
                    try:
                        path, new = _pick(root, repo, skill.name, skill.path)
                        if contents(new.folder) != contents(skill.folder):
                            _copy(new.folder, skill.folder, _origin(repo, path, new))
                            changed.append(skill.name)
                    except PiError as e:
                        problems.append(str(e))
        except PiError as e:
            problems.append(str(e))
    if problems:
        raise PiError(" ".join([f"Updated {', '.join(changed)}."] * bool(changed) + problems))
    return changed


# ---- the offline folder ----

def _saved_dir(folder: str) -> str:
    return os.path.join(folder, "pi", "skills")


def list_saved(folder: str) -> list[Skill]:
    try:
        names = sorted(n for n in os.listdir(_saved_dir(folder)) if NAME.fullmatch(n))
    except OSError:
        return []
    return [s for s in (read_skill(os.path.join(_saved_dir(folder), n)) for n in names) if s]


def save(skill: Skill, folder: str) -> None:
    """Copy an installed skill, with any changes made to it, to the offline folder."""
    origin = {"repo": skill.repo, "path": skill.path, "contents": skill.original}
    _copy(skill.folder, os.path.join(_saved_dir(folder), skill.name), origin)


def save_from(name: str, repo: str, path: str, folder: str, on_line, stopped) -> str:
    """Save a skill from GitHub without installing it."""
    with repository(repo, on_line, stopped) as root:
        path, skill = _pick(root, repo, name, path)
        _copy(skill.folder, os.path.join(_saved_dir(folder), skill.name), _origin(repo, path, skill))
        return skill.name


def install_saved(skill: Skill) -> None:
    _add(skill, {"repo": skill.repo, "path": skill.path, "contents": skill.original})
