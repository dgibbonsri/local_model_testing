"""Report writers: JSON / Markdown / CSV."""
from __future__ import annotations

import csv
import json
import os
from datetime import datetime, timezone

from .metrics import aggregate_model, fmt_seconds, fmt_size_gb
from .html_report import collect_ollama_settings, write_html
from .origins import lookup_origin
from .release_dates import add_release_dates, known_release_date
from .tuning import describe, detect_hardware, find_oom, is_local, recommend


def _summarize(results: list[dict]) -> list[dict]:
    """Aggregate every model, fastest first."""
    summaries = [aggregate_model(r) for r in results]
    summaries.sort(key=lambda s: (s["overall_median_tokens_per_sec"] is None,
                                  -(s["overall_median_tokens_per_sec"] or 0)))
    return summaries


def _fill_missing(results: list[dict]) -> None:
    """Add details that sweeps saved by older versions lack."""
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
    """Load a saved sweep folder, in the same shape write_reports() returns.

    Raises OSError, ValueError, KeyError, TypeError or AttributeError if unreadable.
    """
    with open(os.path.join(path, "results.json"), encoding="utf-8") as f:
        payload = json.load(f)
    results = payload["models"]
    _fill_missing(results)
    return {"dir": path, "json": os.path.join(path, "results.json"),
            "md": os.path.join(path, "report.md"), "html": os.path.join(path, "report.html"),
            "csv": os.path.join(path, "summary.csv"), "summaries": _summarize(results),
            "server_settings": payload.get("server_settings"),  # None in older sweeps
            "runs_per_prompt": payload.get("runs_per_prompt")}


def current_html(path: str) -> str:
    """HTML report to open for a saved sweep.

    Reports made before the copyable commands existed are rendered again into
    report-updated.html; the original report.html is left alone.
    """
    original = os.path.join(path, "report.html")
    try:
        with open(original, encoding="utf-8") as f:
            if 'class="copy"' in f.read():
                return original
    except OSError:
        pass
    with open(os.path.join(path, "results.json"), encoding="utf-8") as f:
        payload = json.load(f)
    _fill_missing(payload["models"])
    _add_recommendations(payload["models"], os.path.dirname(path), payload["host"])
    return write_html(payload, os.path.join(path, "report-updated.html"))


def sweep_time(path: str) -> datetime:
    """When a sweep was saved, in local time, from its folder name."""
    when = datetime.strptime(os.path.basename(path), "%Y%m%dT%H%M%SZ")
    return when.replace(tzinfo=timezone.utc).astimezone()


def list_reports(out_dir: str) -> list[tuple[str, str]]:
    """Saved sweeps as (label, folder), newest first. Labels use local time."""
    found = []
    try:
        names = os.listdir(out_dir)
    except OSError:
        return []
    for name in sorted(names, reverse=True):
        path = os.path.join(out_dir, name)
        try:
            when = sweep_time(path)
            with open(os.path.join(path, "results.json"), encoding="utf-8") as f:
                payload = json.load(f)
            count, runs = len(payload["models"]), payload.get("runs_per_prompt", "?")
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        found.append((f"{when:%Y-%m-%d %H:%M:%S}   "
                      f"({count} model{'' if count == 1 else 's'}, runs per prompt: {runs})", path))
    return found


def _add_recommendations(results: list[dict], out_dir: str, host: str) -> None:
    # Hardware is read from this computer, so it says nothing about a remote server.
    if not is_local(host):
        return
    hw, oom = detect_hardware(), find_oom(out_dir, results)
    for r in results:
        options, reason = recommend(r["model"], r.get("size_bytes") or 0,
                                    r.get("context_length"), hw, oom)
        r["recommended"] = {"options": options, "reason": reason}


def write_reports(results: list[dict], out_dir: str, host: str, runs: int) -> dict:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = os.path.join(out_dir, ts)
    os.makedirs(out_path, exist_ok=True)

    json_path = os.path.join(out_path, "results.json")
    md_path = os.path.join(out_path, "report.md")
    html_path = os.path.join(out_path, "report.html")
    csv_path = os.path.join(out_path, "summary.csv")

    add_release_dates(results, host)
    payload = {
        "timestamp": ts,
        "host": host,
        "runs_per_prompt": runs,
        "server_settings": _server_settings(host),
        "models": results,
    }
    for r in results:
        r["developer"], r["country"] = lookup_origin(r["model"], r.get("family"))
    _add_recommendations(results, out_dir, host)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    # CSV: one row per model
    summaries = _summarize(results)

    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["model", "release_date", "developer", "country", "family", "parameter_size", "quantization",
                    "size_gb", "context_length", "overall_median_tokens_per_sec",
                    "warmup_s", "total_runs", "sanity_pass_count",
                    "sanity_pass_rate", "smartness_accuracy", "settings", "error"])

        for s in summaries:
            size_gb = fmt_size_gb(s["size_bytes"]) if s["size_bytes"] else ""
            warmup_s = fmt_seconds(s["warmup_ms"]) if s["warmup_ms"] is not None else ""
            w.writerow([s["model"], s["release_date"] or "", s["developer"] or "", s["country"] or "", s["family"], s["parameter_size"], s["quantization"],
                        size_gb, s["context_length"], s["overall_median_tokens_per_sec"],
                        warmup_s, s["total_runs"], s["sanity_pass_count"],
                        s["sanity_pass_rate"], s.get("smartness_accuracy", ""), describe(s["tuning"]), s["error"] or ""])


    # Markdown report
    lines = [
        "# Local Model Performance Report",
        "",
        f"- Host: `{host}`",
        f"- Runs per prompt: {runs}",
        f"- Timestamp (UTC): {ts}",
        f"- Models tested: {len(results)}",
        "",
        "## Leaderboard (by overall median tokens/sec)",
        "",
        "Release dates marked `~` are approximate (Hugging Face page creation date).",
        "",
        "| Model | Released | Country | Family | Params | Quant | Size (GB) | Ctx | tok/s | Warmup (s) | Sanity | Accuracy (%) | Settings | Error |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in summaries:
        err = (s["error"] or "")[:60]
        lines.append(
            f"| {s['model']} | {s['release_date'] or '—'} | {s['country'] or '—'} | {s['family'] or '?'} | {s['parameter_size'] or '?'} | "
            f"{s['quantization'] or '?'} | {fmt_size_gb(s['size_bytes'])} | {s['context_length'] or '?'} | "
            f"{s['overall_median_tokens_per_sec'] if s['overall_median_tokens_per_sec'] is not None else '—'} | "
            f"{fmt_seconds(s['warmup_ms'])} | "
            f"{s['sanity_pass_count']}/{s['total_runs']} | "
            f"{s.get('smartness_accuracy', '')} | {describe(s['tuning'])} | "
            f"{err if err else '—'} |"
        )


    if any(s["recommended"] for s in summaries):
        lines += ["", "## Recommended settings", "",
                  "Starting points based on this computer's hardware. Sweep again to confirm they help.", "",
                  "| Model | Used in this sweep | Recommended | Why |", "|---|---|---|---|"]
        for s in summaries:
            rec = s["recommended"] or {"options": {}, "reason": ""}
            lines.append(f"| {s['model']} | {describe(s['tuning'])} | "
                         f"{describe(rec['options'])} | {rec['reason']} |")

    lines += ["", "## Per-prompt detail", ""]
    for s in summaries:
        lines.append(f"### {s['model']}")
        if s["error"]:
            lines.append(f"> Warmup error: {s['error']}")
            lines.append("")
            continue
        lines.append("")
        lines.append("| Prompt | Runs | Median tok/s | Median TTFT (s) | Median latency (s) | Sanity |")
        lines.append("|---|---|---|---|---|---|")
        for p in s["prompts"]:
            lines.append(
                f"| {p['label']} | {p['runs_completed']} | "
                f"{p['median_eval_tokens_per_sec'] if p['median_eval_tokens_per_sec'] is not None else '—'} | "
                f"{fmt_seconds(p['median_ttft_ms'])} | "
                f"{fmt_seconds(p['median_latency_ms'])} | "
                f"{p['sanity_pass_count']}/{p['runs_completed']} |"
            )
        if any(p.get("error") for p in s["prompts"]):
            for p in s["prompts"]:
                if p.get("error"):
                    lines.append(f"- Error on `{p['prompt_id']}`: {p['error']}")
        lines.append("")

    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    write_html(payload, html_path)

    return {"dir": out_path, "json": json_path, "md": md_path, "html": html_path,
            "csv": csv_path, "summaries": summaries}
