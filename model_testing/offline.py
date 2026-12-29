"""Keep models in an ordinary folder, and install them from it without internet.

The folder has the layout of Ollama's own model store: `manifests/` lists the files of
each model and `blobs/` holds them, named by checksum. To install, the app acts as a
model library on this computer for a moment and lets Ollama pull from it. That needs no
admin rights, Ollama checks every file, and the result is identical to an online install.
"""
from __future__ import annotations

import contextlib
import errno
import hashlib
import http.client
import json
import os
import re
import shutil
import threading
import time
import urllib.request
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .ollama_client import (
    Cancelled, OllamaError, REGISTRY, _request_json, delete_model, fetch_manifest,
    library_path, pull_model)

CHUNK = 1 << 20
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_PART = re.compile(r"[A-Za-z0-9_][\w.-]*")


@dataclass
class OfflineModel:
    name: str
    size_bytes: int
    complete: bool
    requires: str = ""  # oldest Ollama version that runs it
    params: str = ""    # parameter count, such as "27.3B"


def _store(folder: str) -> str:
    return os.path.join(folder, "manifests", "registry.ollama.ai")


def _manifest_path(folder: str, name: str) -> str:
    path, tag = library_path(name)
    return os.path.join(_store(folder), *path.split("/"), tag)


def _blob_path(folder: str, digest: str) -> str:
    return os.path.join(folder, "blobs", digest.replace(":", "-"))


def _files(manifest: dict) -> list[tuple[str, int]]:
    """(digest, size) of every file of a model, each once."""
    try:
        found = {str(f["digest"]): int(f["size"])
                 for f in [manifest["config"], *manifest["layers"]]}
    except (KeyError, TypeError, ValueError) as e:
        raise OllamaError("The model's file list could not be read.") from e
    if not all(_DIGEST.fullmatch(d) for d in found):
        raise OllamaError("The model's file list could not be read.")
    return list(found.items())


# ---- download ----

def _disk_error(e: OSError, folder: str) -> OllamaError:
    if e.errno == errno.EFBIG:
        return OllamaError(f"{folder} can't hold files over 4 GB. Format the drive as exFAT "
                           "or choose another folder.")
    if e.errno == errno.ENOSPC:
        return OllamaError(f"{folder} is full.")
    return OllamaError(f"Could not write to {folder}: {e.strerror or e}")


def download_model(name: str, folder: str, on_progress=None, should_stop=None) -> None:
    """Download a model into a folder, without Ollama. Raises OllamaError or Cancelled.

    Unfinished files stay behind as `.partial` and are continued next time.
    """
    path, _tag = library_path(name)
    try:
        raw = fetch_manifest(name)
        files = _files(json.loads(raw))
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise OllamaError(f"Can't reach the Ollama library: {getattr(e, 'reason', e)}") from e
    download_files([(f"{REGISTRY}/v2/{path}/blobs/{d}", d, size, _blob_path(folder, d))
                    for d, size in files], folder, on_progress, should_stop)
    # Written last, so a model only shows up in the folder once all its files are there.
    write_file(_manifest_path(folder, name), raw, folder)


def write_file(target: str, data: bytes, folder: str) -> None:
    """Write a file in the offline folder, whole or not at all."""
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target + ".partial", "wb") as f:
            f.write(data)
        os.replace(target + ".partial", target)
    except OSError as e:
        raise _disk_error(e, folder) from e


def download_files(files: list[tuple[str, str, int, str]], folder: str, on_progress=None,
                   should_stop=None) -> None:
    """Download (url, sha256 digest, size, target) files into a folder and check them."""
    total = sum(size for _, _, size, _ in files)
    try:
        for *_, target in files:
            os.makedirs(os.path.dirname(target), exist_ok=True)
        have = sum(min(size, os.path.getsize(p)) for _, _, size, target in files
                   for p in (target, target + ".partial") if os.path.exists(p))
        free = shutil.disk_usage(folder).free
    except OSError as e:
        raise _disk_error(e, folder) from e
    if total - have > free:
        raise OllamaError(f"Not enough space in {folder}: {(total - have) / 1e9:.1f} GB needed, "
                          f"{free / 1e9:.1f} GB free.")
    done, shown = 0, 0.0
    for url, digest, size, target in files:
        def progress(status, count, before=done):
            nonlocal shown
            if should_stop and should_stop():
                raise Cancelled()
            if on_progress and time.monotonic() - shown > 0.1:
                shown = time.monotonic()
                on_progress(status, before + count, total)
        _download_file(url, digest, size, target, folder, progress)
        done += size
    if on_progress:
        on_progress("success", total, total)


def _hash_file(path: str, progress):
    checksum, count = hashlib.sha256(), 0
    with open(path, "rb") as f:
        while data := f.read(CHUNK):
            checksum.update(data)
            count += len(data)
            progress("checking", count)
    return checksum, count


def _download_file(url, digest, size, target, folder, progress) -> None:
    partial = target + ".partial"
    wanted = digest.split(":")[1]
    try:
        if os.path.exists(target):
            if os.path.getsize(target) == size and _hash_file(target, progress)[0].hexdigest() == wanted:
                return
            os.remove(target)  # damaged: its content does not match its name
        checksum, count = (_hash_file(partial, progress) if os.path.exists(partial)
                           else (hashlib.sha256(), 0))
        if count > size:
            checksum, count = hashlib.sha256(), 0
        failures = 0
        with open(partial, "r+b" if count else "wb") as f:
            f.seek(count)
            while count < size:
                before = count
                try:
                    req = urllib.request.Request(url, headers={"Range": f"bytes={count}-"})
                    resp = urllib.request.urlopen(req, timeout=60)
                    with resp:
                        if count and resp.status != 206:  # server started from the beginning
                            f.seek(0)
                            f.truncate()
                            checksum, count, before = hashlib.sha256(), 0, 0
                        while count < size:
                            data = resp.read(min(CHUNK, size - count))
                            if not data:
                                break
                            try:
                                f.write(data)
                            except OSError as e:
                                raise _disk_error(e, folder) from e
                            checksum.update(data)
                            count += len(data)
                            progress("pulling", count)
                    problem = "the connection was closed"
                except (OSError, http.client.HTTPException) as e:
                    problem = getattr(e, "reason", None) or e
                if count < size:
                    failures = 1 if count > before else failures + 1
                    if failures >= 4:
                        raise OllamaError(f"The download was interrupted: {problem}. "
                                          "Try again; it continues where it stopped.")
                    for _ in range(10 * failures):  # wait a little, but notice Stop
                        progress("pulling", count)
                        time.sleep(0.1)
        if checksum.hexdigest() != wanted:
            os.remove(partial)
            raise OllamaError("A downloaded file was damaged. Try again.")
        os.replace(partial, target)
    except OSError as e:
        raise _disk_error(e, folder) from e


# ---- what is in a folder ----

def list_folder(folder: str) -> list[OfflineModel]:
    """Models in a folder, by name. Unreadable entries are skipped."""
    found, root = [], _store(folder)
    for directory, _dirs, names in os.walk(root):
        parts = os.path.relpath(directory, root).split(os.sep)
        if len(parts) != 2 or not all(_PART.fullmatch(p) for p in parts):
            continue
        for tag in names:
            if tag.endswith(".partial") or not _PART.fullmatch(tag):
                continue
            base = parts[1] if parts[0] == "library" else "/".join(parts)
            try:
                with open(os.path.join(directory, tag), encoding="utf-8") as f:
                    manifest = json.load(f)
                files = _files(manifest)
            except (OSError, ValueError, KeyError, TypeError, OllamaError):
                continue
            found.append(OfflineModel(
                f"{base}:{tag}", sum(size for _, size in files),
                all(_size(_blob_path(folder, d)) == size for d, size in files),
                *_about(folder, manifest)))
    return sorted(found, key=lambda m: m.name.lower())


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return -1


def _about(folder: str, manifest: dict) -> tuple[str, str]:
    """(needed Ollama version, parameter count) from a model's config; "" if unknown."""
    try:
        with open(_blob_path(folder, manifest["config"]["digest"]), encoding="utf-8") as f:
            config = json.load(f)
        return str(config.get("requires") or ""), str(config.get("model_type") or "")
    except (OSError, ValueError, AttributeError):
        return "", ""


# ---- delete ----

def delete_saved_model(folder: str, name: str) -> int:
    """Delete a model from a folder and return the bytes freed. Files that other models in
    the folder also use are kept."""
    target = _manifest_path(folder, name)
    try:
        with open(target, encoding="utf-8") as f:
            mine = {d for d, _ in _files(json.load(f))}
        # Every library counts, not only Ollama's: the folder may hold models from elsewhere.
        for directory, _dirs, names in os.walk(os.path.join(folder, "manifests")):
            for other in (os.path.join(directory, n) for n in names if not n.endswith(".partial")):
                if not os.path.samefile(other, target):
                    with open(other, encoding="utf-8", errors="replace") as f:
                        text = f.read()
                    mine -= {d for d in mine if d in text}
        os.remove(target)  # first, so a half-deleted model is never listed as complete
        freed = 0
        for path in (_blob_path(folder, d) + end for d in mine for end in ("", ".partial")):
            if os.path.exists(path):
                size = os.path.getsize(path)
                os.remove(path)
                freed += size
    except (OSError, ValueError) as e:
        raise OllamaError(f"Could not delete {name} from {folder}: {getattr(e, 'strerror', None) or e}") from e
    with contextlib.suppress(OSError):  # tidy up folders that are now empty
        os.rmdir(os.path.dirname(target))
        os.rmdir(os.path.dirname(os.path.dirname(target)))
    return freed


# ---- install ----

@contextlib.contextmanager
def _library(folder: str, name: str):
    """Offer one model from the folder to programs on this computer. Yields host:port."""
    path, tag = library_path(name)
    manifest_file = _manifest_path(folder, name)
    try:
        with open(manifest_file, encoding="utf-8") as f:
            files = dict(_files(json.load(f)))
    except (OSError, ValueError) as e:
        raise OllamaError(f"{name} can't be read from {folder}.") from e
    offered = {f"/v2/{path}/manifests/{tag}": manifest_file,
               **{f"/v2/{path}/blobs/{d}": _blob_path(folder, d) for d in files}}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            source = offered.get(self.path)
            try:
                with open(source or "", "rb") as f:
                    self._send(f, os.fstat(f.fileno()).st_size)
            except ConnectionError:
                pass  # Ollama asks for a file once just to learn its address, then hangs up
            except OSError:
                self.send_error(404)

        do_HEAD = do_GET

        def _send(self, f, size):
            wanted = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
            start = int(wanted[1]) if wanted else 0
            end = min(int(wanted[2]) if wanted and wanted[2] else size - 1, size - 1)
            if start > end and size:
                self.send_error(416)
                return
            self.send_response(206 if wanted else 200)
            self.send_header("Content-Length", str(end - start + 1))
            if wanted:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Location", self.path)  # Ollama insists on being told an address
            self.end_headers()
            if self.command == "HEAD":
                return
            f.seek(start)
            left = end - start + 1
            while left > 0 and (data := f.read(min(CHUNK, left))):
                self.wfile.write(data)
                left -= len(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def install_model(host: str, name: str, folder: str, on_progress=None, should_stop=None) -> None:
    """Install a model from a folder into Ollama on this computer. No internet needed."""
    path, tag = library_path(name)
    with _library(folder, name) as address:
        temporary = f"{address}/{path}:{tag}"
        pull_model(host, f"http://{temporary}", on_progress, should_stop, insecure=True)
    # The model now carries the temporary library's address; give it its normal name.
    try:
        _request_json("POST", f"{host}/api/copy",
                      {"source": temporary, "destination": name}, timeout=60)
    finally:
        delete_model(host, temporary)
