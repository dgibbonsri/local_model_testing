"""Self-contained HTML report writer (stdlib only, no external assets)."""
from __future__ import annotations

import html
import os
import shlex
import subprocess
import sys

from .catalog import can_do, good_for
from .metrics import aggregate_model, best_picks, fmt_gpu, fmt_seconds, fmt_size_gb, fmt_spread
from .questions import CATEGORIES, TEST_VERSION
from .tuning import describe

LEADER_HEADERS = [
    ("Model", "Ollama model identifier (name:tag) exactly as reported by the local server."),
    ("Good for", "What the model is best used for, from this app's list of recommended models. — means it isn't on the list."),
    ("Can do", "What the model handles besides text: calling tools, reading images, hearing audio, thinking before it answers."),
    ("Released", "Public release date of the model. A ~ marks an approximate date: when its Hugging Face page was created."),
    ("Country", "Country where the developer of the original model is based."),
    ("Family", "Underlying model family (e.g. qwen35, gpt-oss, llama) as reported by the server."),
    ("Params", "Parameter count as reported by the server (e.g. 27.3B)."),
    ("Quant", "Weight quantization (e.g. IQ3_XXS, MXFP4). Lower precision generally speeds inference on the same hardware."),
    ("Size (GB)", "Size of the installed model on disk, in gigabytes (1 GB = 1,000,000,000 bytes, as in `ollama list`)."),
    ("Ctx", "Maximum context window in tokens, as reported by the server."),
    ("Tok/s", "Overall median generation tokens per second: equal-weighted mean of per-prompt medians. ± is how much repeated runs varied; differences of that size are chance."),
    ("On GPU", "Share of the loaded model that was in GPU memory. The rest ran on the CPU, which is slower."),
    ("Long input (s)", "Time in seconds to read about 3,000 tokens and answer a question about them. 'failed' means no answer or a wrong one."),
    ("Warmup (s)", "Time in seconds for the first uncounted warmup call to load the model into memory."),
    ("Sanity", "Runs whose reply answered the prompt, shown as passed/total."),
    ("Accuracy (%)", "Correct answers in the smartness test, if it was run. Scores marked (old) used an earlier, easier set of questions."),
    ("Settings", "Tuning settings used in this benchmark: ctx = context size, gpu = layers on the GPU, threads = CPU threads."),
    ("Error", "Warmup or run error message, if any. Models with errors are ranked last."),
]

DETAIL_HEADERS = [
    ("Prompt", "The fixed prompt used for this run series (short factual / medium summarization / code generation)."),
    ("Runs", "Measured runs completed for this prompt (capped by timeout/errors)."),
    ("Median tok/s", "Median generation tokens per second across the measured runs for this prompt."),
    ("Median TTFT (s)", "Median time in seconds from request start to the first generated token."),
    ("Median latency (s)", "Median total request latency in seconds, wall-clock from request start to the final response."),
    ("Sanity", "Runs that passed the sanity check for this prompt, shown as passed/total."),
]

SETTINGS = [
    ("OLLAMA_FLASH_ATTENTION",
     "Enable flash attention for faster attention computation.",
     "1"),
    ("OLLAMA_KV_CACHE_TYPE",
     "Key/value cache quantization (e.g. q8_0, f16). q8_0 is a common speed/memory win.",
     "q8_0"),
    ("OLLAMA_CONTEXT_LENGTH",
     "Default context window size in tokens applied when a model does not specify one.",
     "8192"),
    ("OLLAMA_NUM_PARALLEL",
     "Maximum number of parallel requests served by the server. Higher can speed up multi-user workloads but increases memory pressure.",
     "1"),
    ("OLLAMA_MAX_LOADED_MODELS",
     "Maximum number of models kept resident in memory at once.",
     "2"),
    ("OLLAMA_KEEP_ALIVE",
     "Duration a loaded model stays in memory after a request (e.g. 5m, or -1 to keep it forever).",
     "5m"),
    ("OLLAMA_HOST",
     "Address of the Ollama server. Set via Ollama config or the server environment, not through this report.",
     None),
]


def _esc(v) -> str:
    return html.escape(str(v)) if v is not None and str(v) != "" else "—"


def _num(v, fmt="{:.1f}") -> str:
    return fmt.format(v) if v is not None else "—"


def _fmt_ctx(v) -> str:
    if v is None:
        return '<span class="muted">not reported</span>'
    try:
        return f"{int(v):,}"
    except (TypeError, ValueError):
        return _esc(v)


def _tip(text: str, tip: str) -> str:
    return f'<span class="tip" data-tip="{html.escape(tip, quote=True)}">{html.escape(text)}</span>'


def _bar(value, max_value) -> str:
    if value is None or not max_value:
        return ""
    pct = max(2.0, min(100.0, (value / max_value) * 100.0))
    return f'<div class="bar"><div class="bar-fill" style="width:{pct:.1f}%"></div></div>'


# Raise the number when the page changes, so reports saved earlier are made again.
FORMAT_TAG = '<meta name="report-format" content="4">'

# How this computer runs Ollama -> name shown in the report's picker.
SYSTEMS = {"systemd": "Linux (Ollama service)", "systemd-user": "Linux (Ollama in your account)",
           "linux": "Linux (ollama serve by hand)",
           "windows": "Windows", "macos": "macOS"}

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


def _ollama_environment(system: str) -> dict[str, str]:
    """Variables Ollama gets on this computer, as saved in the system's own settings.

    This app's environment is only a fallback: it misses changes made since it started.
    """
    names = [name for name, _, _ in SETTINGS]
    env = {name: os.environ[name] for name in names if os.environ.get(name)}
    if system in SERVICES:
        return _service_environment(SERVICES[system]) or {}
    if system == "windows":
        import winreg
        for root, path in (
                (winreg.HKEY_LOCAL_MACHINE,
                 r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                (winreg.HKEY_CURRENT_USER, "Environment")):  # the user's value wins
            try:
                with winreg.OpenKey(root, path) as key:
                    for name in names:
                        try:
                            env[name] = str(winreg.QueryValueEx(key, name)[0])
                        except OSError:
                            pass
            except OSError:
                pass
    elif system == "macos":
        for name in names:
            try:
                value = subprocess.run(["launchctl", "getenv", name], capture_output=True,
                                       text=True, timeout=5).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                break
            if value:
                env[name] = value
    return env


def command_note(system: str | None = None) -> str:
    """What a copied command does, and what is left to do."""
    return {
        "systemd": "Each one saves the setting and restarts Ollama, which stops any model that "
                   "is running. It asks for your password.",
        "systemd-user": "Each one saves the setting and restarts Ollama, which stops any model that "
                        "is running.",
        "linux": "Use the same terminal that starts 'ollama serve', then restart it.",
    }.get(system or this_system(), "Then quit and reopen Ollama.")


def _setting_commands(name: str, value: str, system: str) -> tuple[str, str]:
    """Ready-to-paste commands that (set, undo) one server setting."""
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


def _tuned_model_command(model: str, options: dict, windows: bool = False) -> str | None:
    """Command that creates a copy of `model` with `options` built in."""
    if not options or model.endswith("-tuned"):
        return None
    copy = f"{model}-tuned" if ":" in model.rsplit("/", 1)[-1] else f"{model}:tuned"
    lines = [f"FROM {model}"] + [f"PARAMETER {k} {v}" for k, v in options.items()]
    if windows:  # PowerShell
        def quote(s):
            return "'" + s.replace("'", "''") + "'"
        return (f"$f = New-TemporaryFile; Set-Content $f {', '.join(map(quote, lines))}; "
                f"ollama create {quote(copy)} -f $f; Remove-Item $f")
    quoted = " ".join(map(shlex.quote, lines))
    return (f"f=$(mktemp) && printf '%s\\n' {quoted} > \"$f\" && "
            f"ollama create {shlex.quote(copy)} -f \"$f\"; rm -f \"$f\"")


def _per_system(render) -> str:
    """One block per system; the picker at the top of the report shows the right one."""
    return "".join(f'<div class="os os-{key}">{render(key)}</div>' for key in SYSTEMS)


def fmt_long_input(result: dict | None) -> str:
    if not result:
        return "—"
    return fmt_seconds(result["total_ms"]) if result["passed"] else "failed"


def fmt_accuracy(summary: dict) -> str:
    score = summary["smartness_accuracy"]
    if score is None:
        return "—"
    return f"{score:.0f}" + (" (old)" if summary["test_version"] < TEST_VERSION else "")


def _smartness_html(s: dict) -> str:
    parts = []
    if s["smartness_categories"]:
        scores = " · ".join(f"{_esc(CATEGORIES.get(c, c))} {v:.0f}%"
                            for c, v in s["smartness_categories"].items())
        parts.append(f'<p class="note">Smartness: {scores}</p>')
    if s["smartness_failed"]:
        items = "".join(f"<li><b>{_esc(t['id'])}</b>: {_esc(t['reason'])}. Reply: "
                        f"<code>{_esc((t['response'] or '(nothing)')[-160:])}</code></li>"
                        for t in s["smartness_failed"])
        parts.append(f'<details><summary>Failed questions ({len(s["smartness_failed"])})</summary>'
                     f'<ul class="note">{items}</ul></details>')
    long_input = s["long_input"]
    if long_input and not long_input["passed"]:
        parts.append(f'<p class="error-note">Long input: {_esc(long_input["reason"])}</p>')
    return "".join(parts)


def _copy_box(command: str | None) -> str:
    if not command:
        return '<span class="muted">—</span>'
    return (f'<div class="cmd"><code>{html.escape(command)}</code>'
            f'<button type="button" class="copy">Copy</button></div>')


def collect_ollama_settings() -> list[dict]:
    """Ollama's performance-related server settings on this computer, with their commands."""
    system = this_system()
    env = _ollama_environment(system)
    return [{"name": name, "value": env.get(name) or None, "effect": effect, "example": example,
             "commands": _setting_commands(name, example, system) if example else None}
            for name, effect, example in SETTINGS]


def render_html(payload: dict) -> str:
    ts = payload["timestamp"]
    host = payload["host"]
    runs = payload["runs_per_prompt"]
    models = payload["models"]

    summaries = [aggregate_model(r) for r in models]
    summaries.sort(key=lambda s: (s["overall_median_tokens_per_sec"] is None,
                                  -(s["overall_median_tokens_per_sec"] or 0)))
    max_overall = max((s["overall_median_tokens_per_sec"] for s in summaries
                       if s["overall_median_tokens_per_sec"] is not None), default=None)

    n_ok = sum(1 for s in summaries if not s["error"] and s["overall_median_tokens_per_sec"] is not None)

    rows = []
    for s in summaries:
        err = s["error"]
        err_cell = f'<span class="err">{_esc(err)}</span>' if err else '<span class="ok">—</span>'
        row_class = ' class="row-error"' if err else ''
        sanity = f"{s['sanity_pass_count']}/{s['total_runs']}" if s["total_runs"] else "—"
        rows.append(f"""
        <tr{row_class}>
          <td class="model">{_esc(s['model'])}</td>
          <td>{_esc(good_for(s['model']))}</td>
          <td>{_esc(can_do(s['model'], s['capabilities']))}</td>
          <td style="white-space:nowrap">{_esc(s['release_date'])}</td>
          <td>{_esc(s['country'])}</td>
          <td>{_esc(s['family'])}</td>
          <td>{_esc(s['parameter_size'])}</td>
          <td>{_esc(s['quantization'])}</td>
          <td class="num">{fmt_size_gb(s['size_bytes'])}</td>
          <td>{_fmt_ctx(s['context_length'])}</td>
          <td class="num">{_num(s['overall_median_tokens_per_sec'])}
            <span class="muted">{fmt_spread(s['spread_percent'])}</span>
            {_bar(s['overall_median_tokens_per_sec'], max_overall)}</td>
          <td class="num">{fmt_gpu(s['memory'])}</td>
          <td class="num">{_esc(fmt_long_input(s['long_input']))}</td>
          <td class="num">{fmt_seconds(s['warmup_ms'])}</td>
          <td class="num">{_esc(sanity)}</td>
          <td class="num">{_esc(fmt_accuracy(s))}</td>
          <td>{_esc(describe(s['tuning']))}</td>
          <td class="err-col">{err_cell}</td>
        </tr>""")

    model_sections = []
    for s in summaries:
        err = s["error"]
        prompt_rows = []
        for p in s["prompts"]:
            prompt_rows.append(f"""
            <tr>
              <td>{_esc(p['label'])}</td>
              <td class="num">{p['runs_completed']}</td>
              <td class="num">{_num(p['median_eval_tokens_per_sec'])}</td>
              <td class="num">{fmt_seconds(p['median_ttft_ms'])}</td>
              <td class="num">{fmt_seconds(p['median_latency_ms'])}</td>
              <td class="num">{p['sanity_pass_count']}/{p['runs_completed']}</td>
            </tr>""")
        err_note = f'<p class="error-note">Warmup error: {_esc(err)}</p>' if err else ''
        prompt_err = ''.join(
            f'<p class="error-note">Error on <code>{_esc(p["prompt_id"])}</code>: {_esc(p["error"])}</p>'
            for p in s["prompts"] if p.get("error"))
        ctx_note = ('<span class="muted">context not reported by server</span>'
                    if s["context_length"] is None else '')
        model_sections.append(f"""
        <section class="model-card" id="model-{_esc(s['model'].replace('/', '_').replace(':', '_'))}">
          <header>
            <h3>{_esc(s['model'])}</h3>
            <span class="badge">released {_esc(s['release_date'])}</span>
            <span class="badge">{_esc(s['developer'])}, {_esc(s['country'])}</span>
            <span class="badge">{_esc(s['family'])}</span>
            <span class="badge">{_esc(s['parameter_size'])}</span>
            <span class="badge">{_esc(s['quantization'])}</span>
            <span class="badge">{fmt_size_gb(s['size_bytes'])} GB</span>
            <span class="badge">{_fmt_ctx(s['context_length'])} ctx</span>
            {ctx_note}
          </header>
          {err_note}{prompt_err}
          <table class="detail">
            <thead><tr>{''.join(f'<th>{_tip(t, d)}</th>' for t, d in DETAIL_HEADERS)}</tr></thead>
            <tbody>{''.join(prompt_rows) if prompt_rows else '<tr><td colspan="6">No runs recorded</td></tr>'}</tbody>
          </table>
          {_smartness_html(s)}
        </section>""")

    settings_rows = []
    settings = collect_ollama_settings()
    for st in settings:
        if st["commands"]:
            def commands(system, st=st):
                set_cmd, undo_cmd = _setting_commands(st["name"], st["example"], system)
                return (f'{_copy_box(set_cmd)}<details><summary>Undo</summary>'
                        f'{_copy_box(undo_cmd)}</details>')
            set_via_cell = _per_system(commands)
        else:
            set_via_cell = '<span class="muted">managed via Ollama config</span>'
        if st["value"] is not None:
            value_cell = f'<code class="val">{_esc(st["value"])}</code>'
        else:
            value_cell = '<span class="warn">not set — using server default</span>'
        settings_rows.append(f"""
        <tr>
          <td class="model">{_tip(st['name'], st['effect'])}</td>
          <td>{value_cell}</td>
          <td class="effect">{_esc(st['effect'])}</td>
          <td>{set_via_cell}</td>
        </tr>""")

    rec_rows = []
    for s in summaries:
        rec = s["recommended"]
        if rec:
            rec_rows.append(f"""
        <tr>
          <td class="model">{_esc(s['model'])}</td>
          <td>{_esc(describe(s['tuning']))}</td>
          <td><code class="val">{_esc(describe(rec['options']))}</code></td>
          <td class="effect">{_esc(rec['reason'])}</td>
          <td>{_per_system(lambda system, s=s, rec=rec: _copy_box(
              _tuned_model_command(s['model'], rec['options'], system == "windows")))}</td>
        </tr>""")
    rec_section = f"""
  <section style="margin-top:1.5rem;">
    <h2>Recommended settings <span class="h-sub">— measured by auto-tune, or estimated from this computer's hardware</span></h2>
    <p class="note">Set these on the app's Tuning page, or paste a command into a terminal (PowerShell on Windows) to create a copy of the model with the settings built in (its name ends in <code>-tuned</code>; the original is unchanged). Then benchmark again to confirm they help. ctx = <code>num_ctx</code>, gpu = <code>num_gpu</code>, threads = <code>num_thread</code>.</p>
    <table class="settings">
      <thead><tr><th>Model</th><th>Used in this benchmark</th><th>Recommended</th><th>Why</th><th>Command: create a tuned copy</th></tr></thead>
      <tbody>{''.join(rec_rows)}</tbody>
    </table>
  </section>""" if rec_rows else ""

    picks = "".join(
        f'<div class="stat"><div class="k">{_esc(p["job"])}</div><div class="v">'
        f'{_esc(p["model"] or "—")}</div><div class="note" style="margin:.2rem 0 0">'
        f'{_esc(p["why"])}</div></div>' for p in best_picks(summaries))
    system = this_system()
    system_options = "".join(
        f'<option value="{key}"{" selected" if key == system else ""}>{_esc(label)}</option>'
        for key, label in SYSTEMS.items())
    note = payload.get("note")
    note_html = f' · Note <code>{_esc(note)}</code>' if note else ""
    model_count = len(models)
    fastest = None
    for s in summaries:
        if s["overall_median_tokens_per_sec"] is not None:
            fastest = s["model"]
            break

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
{FORMAT_TAG}
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Local Model Performance Report — {_esc(ts)}</title>
<style>
  :root {{
    --bg: #0f1216; --card: #171c23; --card2: #1e242d; --line: #2a323d;
    --text: #e6e9ee; --muted: #9aa5b3; --accent: #4cc2a5; --accent2: #6aa9ff;
    --warn: #ffb454; --err: #ff6b6b; --ok: #57d98a;
  }}
  * {{ box-sizing: border-box; }}
  body {{ background: var(--bg); color: var(--text); font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; margin: 0; line-height: 1.55; }}
  .wrap {{ max-width: 1440px; margin: 0 auto; padding: 2rem 1.5rem 4rem; }}
  header.hero {{ border-bottom: 1px solid var(--line); padding-bottom: 1.5rem; margin-bottom: 1.5rem; }}
  h1 {{ font-size: 1.9rem; margin: 0 0 .4rem; letter-spacing: -0.02em; }}
  h1 .sub {{ color: var(--muted); font-weight: 400; font-size: 1.05rem; }}
  .meta {{ color: var(--muted); font-size: .92rem; }} .meta code {{ color: var(--accent2); }}
  .stats {{ display: flex; gap: 0.75rem; flex-wrap: wrap; margin: 1rem 0 0; }}
  .stat {{ background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: .7rem 1rem; min-width: 130px; }}
  .stat .k {{ color: var(--muted); font-size: .72rem; text-transform: uppercase; letter-spacing: .07em; }}
  .stat .v {{ font-size: 1.25rem; font-weight: 650; margin-top: .15rem; }}

  table {{ width: 100%; border-collapse: collapse; font-size: .92rem; margin: 0; }}
  th, td {{ text-align: left; vertical-align: middle; }}
  table.leader {{ font-size: .9rem; }}
  table.leader th {{ color: var(--muted); font-size: .72rem; text-transform: uppercase; letter-spacing: .05em; font-weight: 600; padding: .55rem .6rem; border-bottom: 1px solid var(--line); }}
  table.leader td {{ padding: .6rem; border-bottom: 1px solid var(--line); }}
  table.detail {{ font-size: .88rem; }}
  table.detail th {{ color: var(--muted); font-size: .7rem; text-transform: uppercase; letter-spacing: .05em; font-weight: 600; padding: .4rem .5rem; border-bottom: 1px solid var(--line); }}
  table.detail td {{ padding: .45rem .5rem; border-bottom: 1px solid var(--line); }}
  table.settings {{ font-size: .9rem; }}
  table.settings th {{ color: var(--muted); font-size: .72rem; text-transform: uppercase; letter-spacing: .05em; font-weight: 600; padding: .55rem .6rem; border-bottom: 1px solid var(--line); }}
  table.settings td {{ padding: .55rem .6rem; border-bottom: 1px solid var(--line); }}

  table.leader tr:hover td, table.detail tr:hover td, table.settings tr:hover td {{ background: var(--card2); }}
  .model {{ font-weight: 600; overflow-wrap: anywhere; min-width: 150px; }}
  .muted {{ color: var(--muted); font-style: italic; }}
  .warn {{ color: var(--warn); }}
  .val {{ color: var(--accent2); font-size: .85rem; word-break: break-all; }}
  .err {{ color: var(--err); font-size: .82rem; word-break: break-all; }}
  .err-col {{ max-width: 280px; }} .err-col .err {{ display: block; min-width: 170px; max-height: 9em; overflow-y: auto; }}
  .row-error td {{ opacity: .78; }}
  .row-error:hover td {{ background: rgba(255,107,107,.06); }}

  .tip {{ color: inherit; border-bottom: 1px dotted var(--muted); cursor: help; }}
  th .tip {{ color: var(--muted); }}
  .tip {{ position: relative; }}
  .tip:hover::after {{
    content: attr(data-tip);
    position: absolute; left: 0; bottom: calc(100% + 8px);
    background: #0b0e13; color: #e6e9ee; border: 1px solid var(--line);
    padding: .55rem .75rem; border-radius: 8px; font-size: .78rem; line-height: 1.45;
    font-weight: 400; text-transform: none; letter-spacing: normal; text-align: left;
    width: max-content; max-width: 300px; white-space: normal;
    z-index: 50; box-shadow: 0 8px 24px rgba(0,0,0,.5); pointer-events: none;
  }}
  .tip:hover::before {{
    content: ""; position: absolute; left: 12px; bottom: calc(100% + 2px);
    border: 6px solid transparent; border-top-color: #0b0e13; z-index: 50; pointer-events: none;
  }}

  .bar {{ height: 6px; background: #232a34; border-radius: 3px; margin-top: .35rem; overflow: hidden; min-width: 70px; max-width: 130px; }}
  .bar-fill {{ height: 100%; background: linear-gradient(90deg, var(--accent), var(--accent2)); border-radius: 3px; }}

  .model-card {{ background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: 1.1rem 1.25rem; margin: 1rem 0; }}
  .model-card header {{ display: flex; align-items: center; gap: .5rem; flex-wrap: wrap; margin-bottom: .7rem; }}
  .model-card h3 {{ font-size: 1.05rem; margin: 0; font-weight: 650; }}
  .badge {{ background: var(--card2); border: 1px solid var(--line); color: var(--muted); padding: .15rem .5rem; border-radius: 999px; font-size: .75rem; }}
  .error-note {{ color: var(--warn); font-size: .82rem; background: rgba(255,180,84,.08); border: 1px solid rgba(255,180,84,.25); border-radius: 8px; padding: .45rem .7rem; margin: .4rem 0; }}

  .cmd {{ display: flex; align-items: flex-start; gap: .5rem; min-width: 340px; }}
  .cmd code {{ flex: 1; background: #0b0e13; border: 1px solid var(--line); border-radius: 6px; padding: .4rem .55rem; font-size: .76rem; line-height: 1.45; white-space: pre-wrap; overflow-wrap: anywhere; user-select: all; }}
  .copy {{ background: var(--card2); color: var(--text); border: 1px solid var(--line); border-radius: 6px; padding: .35rem .7rem; font-size: .78rem; cursor: pointer; min-width: 74px; }}
  .copy:hover {{ border-color: var(--accent); }}
  details {{ margin-top: .4rem; }} summary {{ color: var(--muted); font-size: .76rem; cursor: pointer; margin-bottom: .3rem; }}

  .os {{ display: none; }}
  {' '.join(f'body[data-os="{key}"] .os-{key}' + (',' if key != list(SYSTEMS)[-1] else '') for key in SYSTEMS)} {{ display: block; }}
  .picker {{ margin: 1.5rem 0 0; color: var(--muted); font-size: .88rem; }}
  .picker select {{ background: var(--card2); color: var(--text); border: 1px solid var(--line); border-radius: 6px; padding: .3rem .5rem; margin-left: .4rem; }}

  footer {{ margin-top: 2rem; color: var(--muted); font-size: .8rem; border-top: 1px solid var(--line); padding-top: 1rem; }}
  .legend {{ display: flex; align-items: center; gap: .4rem; color: var(--muted); font-size: .75rem; margin: .3rem 0 1.2rem; }}
  .legend .swatch {{ width: 46px; height: 6px; background: linear-gradient(90deg, var(--accent), var(--accent2)); border-radius: 3px; }}
  h2 {{ font-size: 1.15rem; margin: 0 0 .4rem; }}
  h2 .h-sub {{ color: var(--muted); font-weight: 400; font-size: .85rem; }}
  .note {{ color: var(--muted); font-size: .78rem; margin: .35rem 0 1.2rem; }}
  .effect {{ max-width: 460px; font-size: .82rem; color: var(--muted); }}
</style>
</head>
<body data-os="{system}">
<div class="wrap">
  <header class="hero">
    <h1>Local Model Performance Report <span class="sub">— Ollama</span></h1>
    <div class="meta">Host <code>{_esc(host)}</code> · Runs per prompt <code>{runs}</code> · Timestamp <code>{_esc(ts)}</code>{note_html}</div>
    <div class="stats">
      <div class="stat"><div class="k">Models tested</div><div class="v">{model_count}</div></div>
      <div class="stat"><div class="k">Successful</div><div class="v">{n_ok}</div></div>
      <div class="stat"><div class="k">With errors</div><div class="v">{model_count - n_ok}</div></div>
      <div class="stat"><div class="k">Fastest</div><div class="v">{_esc(fastest)}</div></div>
    </div>
  </header>

  <section>
    <h2>Leaderboard <span class="h-sub">by overall median tokens/sec — hover any column title for its definition</span></h2>
    <div class="legend"><span class="swatch"></span><span>relative speed (scaled to fastest successful model)</span></div>
    <table class="leader">
      <thead><tr>{''.join(f'<th>{_tip(t, d)}</th>' for t, d in LEADER_HEADERS)}</tr></thead>
      <tbody>{''.join(rows)}</tbody>
    </table>
  </section>

  <section style="margin-top:1.5rem;">
    <h2>Best model for… <span class="h-sub">— from this benchmark only</span></h2>
    <div class="stats" style="margin:.4rem 0 1rem;">{picks}</div>
  </section>

  <p class="picker"><label>Show commands for <select id="os">{system_options}</select></label></p>
{rec_section}
  <section style="margin-top:1.5rem;">
    <h2>Ollama server settings <span class="h-sub">— apply to every model</span></h2>
    <p class="note">Copy a command and paste it into a terminal. The values are examples, so change them first if you want something else. Unset values are shown as <em>not set</em>; the server uses its own default.</p>
    {_per_system(lambda system: f'<p class="note">{_esc(command_note(system))}</p>')}
    <table class="settings">
      <thead><tr><th>Setting</th><th>Value</th><th>Effect</th><th>Command</th></tr></thead>
      <tbody>{''.join(settings_rows)}</tbody>
    </table>
  </section>

  <section style="margin-top:1.5rem;">
    <h2>Per-model detail</h2>
    <p class="note">Hover any column title for its definition. Context length is shown only when the server reports it.</p>
    {''.join(model_sections)}
  </section>

  <footer>
    Generated by <b>model_testing</b> · <a href="results.json" style="color:var(--accent2);">results.json</a>
  </footer>
</div>
<script>
document.getElementById("os").addEventListener("change", (event) => {{
  document.body.dataset.os = event.target.value;
}});
document.addEventListener("click", async (event) => {{
  const button = event.target.closest(".copy");
  if (!button) return;
  const code = button.previousElementSibling;
  let ok = false;
  try {{
    await navigator.clipboard.writeText(code.textContent);
    ok = true;
  }} catch (e) {{  // clipboard API unavailable: select the text and use the old way
    const range = document.createRange();
    range.selectNodeContents(code);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    ok = document.execCommand("copy");
  }}
  button.textContent = ok ? "Copied" : "Press Ctrl+C";
  setTimeout(() => {{ button.textContent = "Copy"; }}, 1800);
}});
</script>
</body>
</html>"""


def write_html(payload: dict, out_path: str) -> str:
    page = render_html(payload)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(page)
    return out_path
