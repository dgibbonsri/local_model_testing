"""Report writers: JSON / Markdown / CSV."""
from __future__ import annotations

import csv
import json
import os
from datetime import datetime, timezone

from .metrics import aggregate_model
from .html_report import write_html


def write_reports(results: list[dict], out_dir: str, host: str, runs: int) -> dict:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_path = os.path.join(out_dir, ts)
    os.makedirs(out_path, exist_ok=True)

    json_path = os.path.join(out_path, "results.json")
    md_path = os.path.join(out_path, "report.md")
    html_path = os.path.join(out_path, "report.html")
    csv_path = os.path.join(out_path, "summary.csv")

    payload = {
        "timestamp": ts,
        "host": host,
        "runs_per_prompt": runs,
        "models": results,
    }
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    # CSV: one row per model
    summaries = []
    for r in results:
        summaries.append(aggregate_model(r))
    summaries.sort(key=lambda s: (s["overall_median_tokens_per_sec"] is None, -(s["overall_median_tokens_per_sec"] or 0)))

    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["model", "family", "parameter_size", "quantization",
                    "context_length", "overall_median_tokens_per_sec",
                    "warmup_ms", "total_runs", "sanity_pass_count",
                    "sanity_pass_rate", "smartness_accuracy", "error"])

        for s in summaries:
            w.writerow([s["model"], s["family"], s["parameter_size"], s["quantization"],
                        s["context_length"], s["overall_median_tokens_per_sec"],
                        s["warmup_ms"], s["total_runs"], s["sanity_pass_count"],
                        s["sanity_pass_rate"], s.get("smartness_accuracy", ""), s["error"] or ""])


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
        "| Model | Family | Params | Quant | Ctx | tok/s | Warmup (ms) | Sanity | Accuracy (%) | Error |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in summaries:
        err = (s["error"] or "")[:60]
        lines.append(
            f"| {s['model']} | {s['family'] or '?'} | {s['parameter_size'] or '?'} | "
            f"{s['quantization'] or '?'} | {s['context_length'] or '?'} | "
            f"{s['overall_median_tokens_per_sec'] if s['overall_median_tokens_per_sec'] is not None else '—'} | "
            f"{s['warmup_ms'] if s['warmup_ms'] is not None else '—'} | "
            f"{s['sanity_pass_count']}/{s['total_runs']} | "
            f"{s.get('smartness_accuracy', '')} | "
            f"{err if err else '—'} |"
        )


    lines += ["", "## Per-prompt detail", ""]
    for s in summaries:
        lines.append(f"### {s['model']}")
        if s["error"]:
            lines.append(f"> Warmup error: {s['error']}")
            lines.append("")
            continue
        lines.append("")
        lines.append("| Prompt | Runs | Median tok/s | Median TTFT (ms) | Median latency (ms) | Sanity |")
        lines.append("|---|---|---|---|---|---|")
        for p in s["prompts"]:
            lines.append(
                f"| {p['label']} | {p['runs_completed']} | "
                f"{p['median_eval_tokens_per_sec'] if p['median_eval_tokens_per_sec'] is not None else '—'} | "
                f"{p['median_ttft_ms'] if p['median_ttft_ms'] is not None else '—'} | "
                f"{p['median_latency_ms'] if p['median_latency_ms'] is not None else '—'} | "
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
