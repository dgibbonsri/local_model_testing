"""How much context Pi uses before the chat starts, and which context size suits a model in Pi."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import pi
from .tuning import CONTEXTS
from .uses import USES

CHARS_PER_TOKEN = 3.7   # measured with Qwen 3.5: within a few percent of the real count
ROOM = 8192             # tokens the chat itself should have at least: a few files and replies
UNKNOWN = 16384         # suggested when Pi could not be measured
RESERVE, KEEP = 16384, 20000  # Pi's defaults: summarize when less is free, and what stays word for word
OWN_FILES = ("AGENTS.md", "CLAUDE.md", "SYSTEM.md", "APPEND_SYSTEM.md")


@dataclass
class Usage:
    """Estimated tokens Pi sends before anything is typed."""
    total: int
    pi: int                                     # Pi's own instructions and tools
    packages: dict[str, int | None] = field(default_factory=dict)  # source -> tokens, None if it failed
    own: int = 0                                # your skills, extensions and instruction files


def smallest(usage: Usage | None) -> int:
    """The smallest common context size that leaves room to work in Pi."""
    need = usage.total + ROOM if usage else UNKNOWN
    return next((size for size in CONTEXTS if size >= need), need)


def suggest(usage: Usage | None, tuned: int | None, limit: int | None) -> int:
    """The tuned context if Pi fits in it, or else the smallest that does."""
    size = smallest(usage)
    if tuned and tuned >= (usage.total + ROOM if usage else size):
        size = tuned
    return min(size, limit or size)


def needed(use: str, usage: Usage | None, in_use: int | None = None, limit: int | None = None) -> int:
    """The context a model needs for its use. `in_use`: the size it has, if it should not get less than that."""
    size = smallest(usage) if use == "pi" else USES[use].context
    size = max(size, in_use or 0)
    return min(size, limit or size)


def explain(use: str, usage: Usage | None, size: int) -> tuple[str, bool]:
    """(why a model with this use needs its context and what this size means, is it too small?)"""
    least = needed(use, usage)
    if use == "pi" and usage:
        text = (f"Your Pi sends about {usage.total:,} tokens before you type. Files and replies need at least {ROOM:,} more, "
                f"so {least:,} is the smallest common size that works.")
    elif use == "pi":
        text = f"What your Pi sends before you type was not measured yet, so {least:,} is a guess."
    else:
        text = (f"{USES[use].name} needs about {least:,} tokens, which is {_pages(least)}: "
                + {"chat": "a normal conversation.", "best": "hard questions, with room to think before each answer."}.get(
                    use, "a long document and questions about it."))
    if size < least:
        return f"{text} {size:,} is less, so text will be cut off.", True
    return text + (f" {size:,} ({_pages(size)}) leaves more room, but takes more memory." if size > least else ""), False


def _pages(tokens: int) -> str:
    return f"about {round(tokens * 0.75 / 500)} pages of text"  # 0.75 words a token in English, 500 words a page


def budget(context: int, usage: Usage | None) -> tuple[int, int]:
    """(free tokens below which Pi should summarize, recent tokens to keep then) for this size.

    Pi's defaults are for big contexts: in 16K it would summarize after every message.
    """
    third = max(1024, (context - (usage.total if usage else 0)) // 3)
    return min(RESERVE, third), min(KEEP, third)


def measure(should_stop=None) -> Usage:
    """Start Pi with nothing, with each package and with everything, and look at what it sends.

    Pi runs in temporary folders and talks to a server in this program, so no model is used and
    its own files stay as they are. Packages load just as when Pi is started normally.
    """
    program = pi.find_pi()
    if not program:
        raise pi.PiError("Pi was not found on this computer.")
    sent: dict[str, int] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            text = "".join(json.dumps(body.get(key) or [], ensure_ascii=False) for key in ("messages", "tools"))
            sent.setdefault(self.path.split("/")[1], round(len(text) / CHARS_PER_TOKEN))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for delta, reason in (({"role": "assistant", "content": "Hi."}, None), ({}, "stop")):
                chunk = {"id": "x", "object": "chat.completion.chunk",
                         "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}
                self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")

    settings, folder = pi.read_settings(), pi.agent_dir()
    packages = {source: item for source, item in pi.package_entries(settings) if os.path.exists(item["source"])}
    own = {key: [*(settings.get(key) or []), *([os.path.join(folder, key)] if os.path.isdir(
        os.path.join(folder, key)) else [])] for key in ("skills", "extensions")}
    own = {key: [os.path.normpath(os.path.join(folder, os.path.expanduser(p))) if isinstance(p, str) and p[:1] not in "!+-"
                 else p for p in paths] for key, paths in own.items() if isinstance(paths, list)}
    # name -> (settings, extra arguments, with your instruction files?)
    runs = {"pi": ({}, ["--no-skills"], False), "shared": ({}, [], False), "own": (own, [], True),
            "all": ({**own, "packages": list(packages.values())}, [], True),
            **{f"p{n}": ({"packages": [item]}, [], False) for n, item in enumerate(packages.values())}}

    with tempfile.TemporaryDirectory(prefix="pi-measure-", ignore_cleanup_errors=True) as base:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def run(name):
            made, extra, files = runs[name]
            place, work = os.path.join(base, name), os.path.join(base, name + "-work")
            os.makedirs(place)
            os.makedirs(work)
            for file in OWN_FILES if files else ():
                if os.path.isfile(os.path.join(folder, file)):
                    shutil.copy(os.path.join(folder, file), place)
            for file, data in (("settings.json", made), ("models.json", {"providers": {"measure": {
                    "baseUrl": f"http://127.0.0.1:{server.server_port}/{name}/v1", "api": "openai-completions",
                    "apiKey": "x", "models": [{"id": "m", "contextWindow": 131072}]}}})):
                with open(os.path.join(place, file), "w", encoding="utf-8") as f:
                    json.dump(data, f)
            env = {**pi.environment(program), "PI_CODING_AGENT_DIR": place,
                   "PI_CODING_AGENT_SESSION_DIR": os.path.join(place, "sessions")}
            env["NO_PROXY"] = env["no_proxy"] = "127.0.0.1"
            try:
                pi.execute([program, "--provider", "measure", "--model", "m", *extra, "--no-session", "-p", "hi"],
                           work, env, should_stop=should_stop, timeout=60)
            except pi.PiStopped:
                raise
            except pi.PiError as e:
                return None if name in sent else e  # it matters only if nothing was sent
        try:
            with ThreadPoolExecutor(max_workers=3) as pool:
                problems = dict(zip(runs, pool.map(run, runs)))
        finally:
            server.shutdown()
            server.server_close()
    if "pi" not in sent:
        raise pi.PiError(f"Pi's use of context could not be measured. {problems['pi'] or 'It sent nothing.'}")
    alone = sent.get("shared", sent["pi"])  # includes the skills in ~/.agents
    costs = {source: max(0, sent[f"p{n}"] - alone) if f"p{n}" in sent else None
             for n, source in enumerate(packages)}
    mine = max(0, sent.get("own", alone) - sent["pi"])
    return Usage(sent.get("all", sent["pi"] + mine + sum(c or 0 for c in costs.values())), sent["pi"], costs, mine)
