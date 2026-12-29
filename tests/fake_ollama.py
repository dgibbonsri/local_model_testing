"""A tiny stand-in for the Ollama server, so tests need no models or GPU."""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CODE = "```python\ndef is_palindrome(s):\n    return s == s[::-1]\n```"


class FakeOllama:
    """`speed(options)` gives tok/s, or raises ValueError(message) to fail like a full GPU."""

    def __init__(self, speed=lambda options: 10.0, vram=lambda options: 0, reply=None):
        self.speed, self.vram, self.reply = speed, vram, reply
        self.models = ["tiny:1b", "other:2b"]
        self.tokens = lambda prompt: 3000  # how many tokens a prompt has
        self.reads = lambda options: 3000  # tokens it reads per second
        self.shown = {}      # model -> what /api/show adds
        self.break_create = False
        self.deleted, self.requests, self.loaded = [], [], {}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, *chunks, status=200):
                self.send_response(status)
                self.end_headers()
                for chunk in chunks:
                    self.wfile.write(json.dumps(chunk).encode() + b"\n")

            def _body(self):
                return json.loads(self.rfile.read(int(self.headers["Content-Length"])))

            def do_GET(self):
                if self.path == "/api/tags":
                    self._send({"models": [{"name": n, "size": 10**9, "details": {
                        "family": "test", "parameter_size": "1B", "quantization_level": "Q4",
                        "context_length": 32768}} for n in fake.models]})
                else:
                    self._send({"models": [fake.loaded] if fake.loaded else []})

            def do_DELETE(self):
                name = self._body()["model"]
                fake.deleted.append(name)
                fake.shown.pop(name, None)
                self._send({})

            def do_POST(self):
                body = self._body()
                if self.path == "/api/show":
                    self._send({"model_info": {"test.block_count": 40}, **fake.shown.get(body["model"], {})})
                elif self.path == "/api/create":  # like Ollama, picks a renderer itself unless told
                    made = {**fake.shown.get(body["from"], {}), "renderer": body.get("renderer", "guess")}
                    wanted = body["parameters"]
                    size = wanted.get("num_ctx") or made.get("serving_context_length")
                    made["parameters"] = "\n".join([f"{key}   {value}" for key, value in wanted.items()] + [
                        line for line in made.get("parameters", "").splitlines() if line.split()[0] not in wanted])
                    if fake.break_create:
                        made["template"] = "other"
                    fake.shown[body["model"]] = {**made, "serving_context_length": size}
                    self._send({"status": "success"})
                elif self.path == "/api/copy":
                    fake.shown[body["destination"]] = fake.shown[body["source"]]
                    self._send({})
                elif self.path == "/api/pull":
                    if body["model"] == "bad:1b":
                        self._send({"status": "pulling manifest"}, {"error": "no such model"})
                    else:
                        self._send({"status": "pulling manifest"},
                                   {"status": "pulling a", "digest": "a", "total": 4, "completed": 4},
                                   {"status": "pulling b", "digest": "b", "total": 6, "completed": 3},
                                   {"status": "success"})
                else:
                    self._generate(body)

            def _generate(self, body):
                options, prompt = body["options"], body["prompt"]
                fake.requests.append(body)
                try:
                    speed = fake.speed(options)
                except ValueError as e:
                    self._send({"error": str(e)}, status=500)
                    return
                fake.loaded = {"name": body["model"], "size": fake.vram(options) + 100, "size_vram": fake.vram(options),
                               "context_length": options.get("num_ctx", 8192)}
                found = re.search(r"opens with code (\d+)", prompt)
                codes = " ".join(re.findall(r"code of the \w+ is (\d+)", prompt))
                text = (fake.reply(prompt) if fake.reply else None) or codes or (
                    found.group(1) if found else CODE if "is_palindrome" in prompt
                    else "Aldervale grew after the railway came." if "Aldervale" in prompt
                    else "Paris.")
                self._send({"response": text}, {"done": True, "done_reason": "stop",
                    "eval_count": 100, "eval_duration": int(100 / speed * 1e9),
                    "prompt_eval_count": fake.tokens(prompt),
                    "prompt_eval_duration": int(fake.tokens(prompt) / fake.reads(options) * 1e9),
                    "total_duration": 2 * 10**9, "load_duration": 10**8})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.handle_error = lambda *_: None  # a stopped test hangs up; that is no error
        self.host = f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
