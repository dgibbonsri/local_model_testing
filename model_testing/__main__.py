"""CLI entry point: python -m model_testing"""
from __future__ import annotations

import argparse
import os
import sys
import time

from .full_context import stored_settings
from .ollama_client import list_models, OllamaError, show_model
from .runner import run_model
from .report import write_reports
from .questions import PROMPTS
from .tuning import describe, detect_hardware, is_local, load_measured, recommend_all


def parse_args():
    ap = argparse.ArgumentParser(description="Cycle through local Ollama models and run a performance test.")
    ap.add_argument("--host", default="http://localhost:11434", help="Ollama host URL")
    ap.add_argument("--runs", type=int, default=3, help="Measured runs per prompt per model (default 3)")
    ap.add_argument("--timeout", type=float, default=180.0, help="Per-request timeout in seconds (default 180)")
    ap.add_argument("--prompts", default="all", help="Comma-separated prompt ids or 'all' (default all)")
    ap.add_argument("--out", default="results", help="Output directory (default results/)")
    ap.add_argument("--keep-going", action="store_true", default=True, help="Continue past per-model errors (default)")
    ap.add_argument("--stop-on-error", action="store_false", dest="keep_going", help="Stop at first model error")
    ap.add_argument("--verbose", action="store_true", help="Print per-run progress")
    ap.add_argument("--exclude", default="", help="Comma-separated model names to skip")
    ap.add_argument("--tuning", choices=["saved", "recommended", "none"], default="saved",
                    help="Settings to use: saved in each model (default), recommended, or none: Ollama decides")
    ap.add_argument("--smartness", action="store_true",
                    help="Also ask the smartness questions (several minutes on slow models)")
    ap.add_argument("--skip-long", action="store_true", help="Skip the long-input test")
    ap.add_argument("--note", default="", help="Label saved with this benchmark")
    return ap.parse_args()


def main() -> int:
    args = parse_args()

    valid_ids = {p["id"] for p in PROMPTS}
    if args.prompts.strip().lower() == "all":
        prompt_filter = None
    else:
        prompt_filter = {x.strip() for x in args.prompts.split(",") if x.strip()}
        unknown = prompt_filter - valid_ids
        if unknown:
            print(f"Unknown prompt id(s): {unknown}. Valid: {sorted(valid_ids)}", file=sys.stderr)
            return 2

    print(f"Connecting to Ollama at {args.host} ...")
    try:
        models = list_models(args.host)
    except OllamaError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    exclude = {x.strip() for x in args.exclude.split(",") if x.strip()}
    models = [m for m in models if m.name not in exclude]
    if not models:
        print("No models to test.", file=sys.stderr)
        return 1

    print(f"Found {len(models)} model(s):")
    for m in models:
        print(f"  - {m.name}  ({m.family}, {m.parameter_size}, {m.quantization})")

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    measured = load_measured(os.path.join(root, "autotune.json"))
    if args.tuning == "saved":
        try:
            tuning = {m.name: stored_settings(show_model(args.host, m.name)) for m in models}
        except (OllamaError, ValueError) as e:
            print(f"Error: {e}", file=sys.stderr)
            return 2
    elif args.tuning == "recommended":
        if not is_local(args.host):
            print("Recommendations need a local Ollama server.", file=sys.stderr)
            return 2
        found = recommend_all([(m.name, m.size_bytes, m.context_length) for m in models],
                              detect_hardware(), os.path.abspath(args.out), measured)
        tuning = {name: rec.options for name, rec in found.items()}
    else:
        try:  # the context has to be named, or else the settings in the model count
            tuning = {m.name: {"num_ctx": stored_settings(show_model(args.host, m.name)).get("num_ctx")} for m in models}
        except (OllamaError, ValueError) as e:
            print(f"Error: {e}", file=sys.stderr)
            return 2
        tuning = {name: options for name, options in tuning.items() if options["num_ctx"]}

    results = []
    for m in models:
        print(f"\n=== {m.name} ===")
        print(f"  settings: {describe(tuning.get(m.name))}")
        t0 = time.perf_counter()
        try:
            res = run_model(args.host, m, runs=args.runs, timeout=args.timeout,
                            prompt_filter=prompt_filter, verbose=args.verbose,
                            tuning=tuning.get(m.name), smartness=args.smartness,
                            long_input=not args.skip_long)
        except Exception as e:  # last-resort guard
            res = {"model": m.name, "family": m.family, "parameter_size": m.parameter_size,
                   "quantization": m.quantization, "context_length": m.context_length,
                   "runner": m.runner, "size_bytes": m.size_bytes,
                   "capabilities": m.capabilities, "tuning": tuning.get(m.name), "warmup_ms": None,
                   "prompts": [], "error": f"unexpected: {e}"}
        results.append(res)
        if args.verbose:
            print(f"  done in {time.perf_counter() - t0:.1f}s")
        if res.get("error") and not args.keep_going:
            print("Stopping after first model error (--keep-going disabled).", file=sys.stderr)
            break

    out_dir = os.path.abspath(args.out)
    report = write_reports(results, out_dir, args.host, args.runs, note=args.note,
                           measured=measured)

    print(f"\nResults saved to: {report['dir']}")
    for s in report["summaries"]:
        speed = s["overall_median_tokens_per_sec"]
        print(f"  {s['model']:<32}" + ("failed" if s["error"] or speed is None else f"{speed:.1f} tok/s"))
    print("See everything on the Results page of the app.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
