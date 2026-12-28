"""Saved benchmarks: results.json holds the data, report.html shows it."""
from __future__ import annotations

import html
import json
import os
from datetime import datetime, timezone

from .metrics import aggregate_model
from .html_report import FORMAT_TAG, collect_ollama_settings, write_html
from .origins import lookup_origin
from .release_dates import add_release_dates, known_release_date
from .tuning import detect_hardware, is_local, recommend_all


def _summarize(results: list[dict]) -> list[dict]:
    """Aggregate every model, fastest first."""
    summaries = [aggregate_model(r) for r in results]
    summaries.sort(key=lambda s: (s["overall_median_tokens_per_sec"] is None,
                                  -(s["overall_median_tokens_per_sec"] or 0)))
    return summaries


def _fill_missing(results: list[dict]) -> None:
    """Add details that benchmarks saved by older versions lack."""
    for r in results:
        if not r.get("country"):
            r["developer"], r["country"] = lookup_origin(r["model"], r.get("family"))
        if not r.get("release_date"):
            r["release_date"] = known_release_date(r["model"])


def _server_settings(host: str) -> dict | None:
    """Ollama server settings that are set, or None for a server on another computer."""
    if not is_local(host):
        return None
    return {i["name"]: i["value"] for i in collect_ollama_settings()
            if i["value"] and i["name"] != "OLLAMA_HOST"}


def load_report(path: str) -> dict:
    """Load a saved benchmark folder, in the same shape write_reports() returns.

    Raises OSError, ValueError, KeyError, TypeError or AttributeError if unreadable.
    """
    with open(os.path.join(path, "results.json"), encoding="utf-8") as f:
        payload = json.load(f)
    results = payload["models"]
    _fill_missing(results)
    return {"dir": path, "json": os.path.join(path, "results.json"),
            "html": os.path.join(path, "report.html"), "summaries": _summarize(results),
            "server_settings": payload.get("server_settings"),  # None in older benchmarks
            "runs_per_prompt": payload.get("runs_per_prompt"), "note": payload.get("note") or ""}


def save_note(path: str, note: str) -> None:
    """Change a benchmark's label. The measurements are written back untouched."""
    target = os.path.join(path, "results.json")
    with open(target, encoding="utf-8") as f:
        payload = json.load(f)
    payload["note"] = " ".join(note.split())
    _write_json(payload, target)


def _write_json(payload: dict, path: str) -> None:
    # Written beside the target, then swapped in, so a crash cannot damage saved results.
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(path + ".tmp", path)


def current_html(path: str) -> str:
    """HTML report to open for a saved benchmark.

    report.html is made again from results.json if it is missing, came from an older
    version of the app, or shows an outdated note.
    """
    with open(os.path.join(path, "results.json"), encoding="utf-8") as f:
        payload = json.load(f)
    note, target = payload.get("note"), os.path.join(path, "report.html")
    try:
        with open(target, encoding="utf-8") as f:
            page = f.read()
        if FORMAT_TAG in page and (f"Note <code>{html.escape(note)}</code>" in page if note
                                   else "Note <code>" not in page):
            return target
    except (OSError, ValueError):
        pass
    _fill_missing(payload["models"])
    if not any(m.get("recommended") for m in payload["models"]):
        _add_recommendations(payload["models"], os.path.dirname(path), payload["host"], {})
    return write_html(payload, target)


def benchmark_time(path: str) -> datetime:
    """When a benchmark was saved, in local time, from its folder name."""
    when = datetime.strptime(os.path.basename(path), "%Y%m%dT%H%M%SZ")
    return when.replace(tzinfo=timezone.utc).astimezone()


def list_reports(out_dir: str) -> list[tuple[str, str]]:
    """Saved benchmarks as (label, folder), newest first. Labels use local time."""
    found = []
    try:
        names = os.listdir(out_dir)
    except OSError:
        return []
    for name in sorted(names, reverse=True):
        path = os.path.join(out_dir, name)
        try:
            when = benchmark_time(path)
            with open(os.path.join(path, "results.json"), encoding="utf-8") as f:
                payload = json.load(f)
            count, runs = len(payload["models"]), payload.get("runs_per_prompt", "?")
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        found.append((f"{when:%Y-%m-%d %H:%M:%S}   "
                      f"({count} model{'' if count == 1 else 's'}, runs per prompt: {runs})", path))
    return found


def _add_recommendations(results: list[dict], out_dir: str, host: str, measured: dict) -> None:
    # Hardware is read from this computer, so it says nothing about a remote server.
    if not is_local(host):
        return
    found = recommend_all([(r["model"], r.get("size_bytes") or 0, r.get("context_length"))
                           for r in results], detect_hardware(), out_dir, measured, results)
    for r in results:
        rec = found[r["model"]]
        r["recommended"] = {"options": rec.options, "reason": rec.reason}


def write_reports(results: list[dict], out_dir: str, host: str, runs: int,
                  note: str = "", measured: dict | None = None) -> dict:
    """Save a benchmark. `measured` holds auto-tune results, used as recommendations."""
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = os.path.join(out_dir, ts)
    os.makedirs(out_path, exist_ok=True)

    json_path = os.path.join(out_path, "results.json")
    html_path = os.path.join(out_path, "report.html")

    add_release_dates(results, host)
    payload = {
        "timestamp": ts,
        "host": host,
        "runs_per_prompt": runs,
        "server_settings": _server_settings(host),
        "note": " ".join(note.split()),
        "models": results,
    }
    for r in results:
        r["developer"], r["country"] = lookup_origin(r["model"], r.get("family"))
    _add_recommendations(results, out_dir, host, measured or {})
    _write_json(payload, json_path)
    write_html(payload, html_path)

    return {"dir": out_path, "json": json_path, "html": html_path,
            "summaries": _summarize(results)}
