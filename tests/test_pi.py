import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from model_testing import pi, pi_context
from model_testing.ollama_client import ModelInfo, OllamaError, built_in, context_of, show_model, store_options
from tests.fake_ollama import FakeOllama

HOST = "http://localhost:11434"


def model(name, capabilities=("completion", "tools"), context=262144):
    return ModelInfo(name=name, family="", parameter_size="", quantization="", runner="",
                     context_length=context, size_bytes=1, capabilities=list(capabilities))


class PiCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = folder.name
        patch = mock.patch.dict(os.environ, PI_CODING_AGENT_DIR=self.dir)
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, name, data):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))
        return path

    def read(self, name):
        with open(os.path.join(self.dir, name), encoding="utf-8") as f:
            return json.load(f)


class ModelTests(PiCase):
    def test_first_model_makes_the_file(self):
        pi.add_models(HOST, [model("a:1b", ("completion", "vision", "tools", "thinking"))], {"a:1b": 32768})
        provider = self.read("models.json")["providers"]["ollama"]
        self.assertEqual(provider, {
            "baseUrl": "http://localhost:11434/v1", "api": "openai-completions", "apiKey": "ollama",
            "models": [{"id": "a:1b", "input": ["text", "image"], "contextWindow": 32768,
                        "reasoning": True}]})
        self.assertEqual(pi.ollama_models(HOST)[0], "ollama")

    def test_everything_else_is_kept(self):
        other = {"baseUrl": "https://example.com/v1", "apiKey": "$KEY", "models": [{"id": "a:1b"}]}
        mine = {"id": "old:1b", "contextWindow": 4096, "_launch": True, "cost": {"input": 0}}
        path = self.write("models.json", {"$schema": "x", "providers": {
            "other": other,
            "local": {"baseUrl": "http://127.0.0.1:11434/v1", "api": "openai-completions", "apiKey": "k",
                      "models": [mine]}}})
        if os.name != "nt":
            os.chmod(path, 0o600)
        pi.add_models(HOST, [model("a:1b"), model("old:1b")], {"a:1b": 65536, "old:1b": 65536})
        saved = self.read("models.json")
        self.assertEqual((saved["$schema"], saved["providers"]["other"]), ("x", other))
        self.assertEqual(set(saved["providers"]), {"other", "local"})
        local = saved["providers"]["local"]
        self.assertEqual(local["apiKey"], "k")
        self.assertEqual(local["models"][0], {**mine, "contextWindow": 65536})
        self.assertEqual([m["id"] for m in local["models"]], ["old:1b", "a:1b"])
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(self.read("models.json.bak")["providers"]["local"]["models"], [mine])
        pi.remove_model(HOST, "a:1b")
        self.assertEqual(list(pi.ollama_models(HOST)[1]), ["old:1b"])
        self.assertEqual(self.read("models.json")["providers"]["other"], other)
        self.assertFalse(os.path.exists(path + ".lock"))

    def test_another_server_gets_its_own_provider(self):
        pi.add_models(HOST, [model("a:1b")], {"a:1b": 8192})
        pi.add_models("http://10.0.0.5:11434", [model("b:1b")], {"b:1b": 8192})
        self.assertEqual(list(pi.ollama_models(HOST)[1]), ["a:1b"])
        name, models = pi.ollama_models("http://10.0.0.5:11434")
        self.assertEqual((name, list(models)), ("ollama-2", ["b:1b"]))

    def test_context_is_not_more_than_the_model_has(self):
        self.assertEqual(pi.entry_for(model("a:1b", context=8000), 32768)["contextWindow"], 8000)

    def test_a_file_with_comments_is_left_alone(self):
        text = '{\n  // my servers\n  "providers": {}\n}'
        path = self.write("models.json", text)
        with self.assertRaisesRegex(pi.PiError, "comments"):
            pi.add_models(HOST, [model("a:1b")], {"a:1b": 8192})
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), text)

    def test_unexpected_contents_are_reported(self):
        for bad in ("[]", '{"providers": []}', '{"providers": {"a": 1}}'):
            self.write("models.json", bad)
            with self.assertRaises(pi.PiError):
                pi.ollama_models(HOST)

    def test_default_model_keeps_other_settings(self):
        self.write("settings.json", {"packages": ["npm:x"], "theme": "dark"})
        pi.set_default("ollama", "a:1b")
        self.assertEqual(pi.default_model(), ("ollama", "a:1b"))
        self.assertEqual(self.read("settings.json")["packages"], ["npm:x"])

    def test_summarizing_fits_the_context(self):
        self.write("settings.json", {"theme": "dark", "compaction": {"enabled": True}})
        usage = pi_context.Usage(2500, 2500)
        small, big = pi_context.budget(16384, usage), pi_context.budget(262144, usage)
        self.assertEqual(big, (16384, 20000))
        pi.set_budgets("ollama", {"a:1b": small, "b:1b": big})
        saved = self.read("settings.json")
        self.assertEqual(saved, {"theme": "dark", "compaction": {"enabled": True, "modelOverrides": {
            "ollama/a:1b": {"reserveTokens": small[0], "keepRecentTokens": small[1]}}}})
        self.assertLess(usage.total + small[0] + small[1], 16384)
        pi.set_budgets("ollama", {"a:1b": big})  # a bigger context later
        self.assertEqual(self.read("settings.json")["compaction"]["modelOverrides"]["ollama/a:1b"]["reserveTokens"], 16384)
        self.write("settings.json", {"compaction": 1})
        with self.assertRaises(pi.PiError):
            pi.set_budgets("ollama", {"a:1b": small})

    @unittest.skipIf(os.name == "nt", "the stand-in for Pi is a script")
    def test_measuring_what_pi_sends(self):
        """A stand-in for Pi that sends 370 characters more per package and fails on a broken one."""
        script = self.write("bin/pi", """#!%s
import json, os, sys, urllib.request
place = os.environ["PI_CODING_AGENT_DIR"]
settings = json.load(open(place + "/settings.json"))
packages = [p["source"] for p in settings.get("packages", [])]
if any(p.endswith("broken") for p in packages) and len(packages) == 1:
    sys.exit("broken")
url = json.load(open(place + "/models.json"))["providers"]["measure"]["baseUrl"]
text = "x" * (1000 + 370 * len(packages) + 370 * os.path.exists(place + "/AGENTS.md"))
body = json.dumps({"messages": [{"role": "system", "content": text}]}).encode()
urllib.request.urlopen(urllib.request.Request(url + "/chat/completions", body)).read()
""" % sys.executable)
        os.chmod(script, 0o755)
        self.write("AGENTS.md", "Be kind.")
        for name in ("one", "broken"):
            self.write(f"npm/node_modules/{name}/package.json", {})
        settings = self.write("settings.json", {"packages": ["npm:one", {"source": "npm:broken", "skills": []}, "npm:gone"]})
        with open(settings, encoding="utf-8") as f:
            before = f.read()
        with mock.patch.object(pi, "find_pi", return_value=script):
            usage = pi_context.measure()
        self.assertEqual(usage.packages, {"npm:one": 100, "npm:broken": None})
        self.assertEqual((usage.own, usage.total - usage.pi), (100, 300))
        with open(settings, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)

    def test_waits_for_pi_to_finish_saving(self):
        lock = os.path.join(self.dir, "settings.json.lock")
        os.mkdir(lock)
        threading.Timer(0.3, os.rmdir, [lock]).start()
        pi.set_default("ollama", "a:1b")
        self.assertEqual(pi.default_model()[1], "a:1b")
        os.mkdir(lock)  # left behind by a crash
        os.utime(lock, (time.time() - 60,) * 2)
        pi.set_default("ollama", "b:1b")
        self.assertEqual(pi.default_model()[1], "b:1b")


class ContextTests(unittest.TestCase):
    def test_size_is_stored_and_the_rest_kept(self):
        with FakeOllama() as ollama:
            ollama.shown["tiny:1b"] = {"renderer": "large", "parameters": "top_k   20", "serving_context_length": 8192}
            store_options(ollama.host, "tiny:1b", {"num_ctx": 32768})
            shown = show_model(ollama.host, "tiny:1b")
            self.assertEqual((context_of(shown), shown["renderer"]), (32768, "large"))
            self.assertIn("top_k", shown["parameters"])
            self.assertEqual(list(ollama.shown), ["tiny:1b"])  # nothing left behind

    def test_model_is_left_alone_if_more_would_change(self):
        with FakeOllama() as ollama:
            before = ollama.shown["tiny:1b"] = {"renderer": "large", "template": "x", "serving_context_length": 8192}
            ollama.break_create = True
            with self.assertRaisesRegex(OllamaError, "left as it was"):
                store_options(ollama.host, "tiny:1b", {"num_ctx": 32768})
            self.assertEqual(ollama.shown, {"tiny:1b": before})

    def test_tuned_settings_are_stored_and_taken_back(self):
        with FakeOllama() as ollama:
            ollama.shown["tiny:1b"] = {"renderer": "large", "parameters": "top_k   20", "serving_context_length": 8192}
            store_options(ollama.host, "tiny:1b", {"num_ctx": 8192, "num_gpu": 99, "num_thread": None})
            shown = show_model(ollama.host, "tiny:1b")
            self.assertEqual((built_in(shown, "num_gpu"), built_in(shown, "num_thread")), (99, None))
            store_options(ollama.host, "tiny:1b", {"num_ctx": 16384, "num_gpu": None, "num_thread": 8})
            shown = show_model(ollama.host, "tiny:1b")
            self.assertEqual((context_of(shown), built_in(shown, "num_gpu"), built_in(shown, "num_thread")),
                             (16384, None, 8))
            self.assertIn("top_k", shown["parameters"])

    def test_suggested_size(self):
        plain, heavy = pi_context.Usage(2500, 2500), pi_context.Usage(12000, 2500)
        self.assertEqual(pi_context.suggest(plain, 16384, None), 16384)
        self.assertEqual(pi_context.suggest(plain, 8192, None), 12288)
        self.assertEqual(pi_context.suggest(heavy, 16384, None), 24576)
        self.assertEqual(pi_context.suggest(heavy, 32768, None), 32768)
        self.assertEqual(pi_context.suggest(heavy, None, 8000), 8000)

    def test_older_ollama_only_tells_the_models_own_setting(self):
        self.assertEqual(context_of({"parameters": "top_k   20\nnum_ctx   4096"}), 4096)
        self.assertIsNone(context_of({"parameters": "top_k   20"}))


class ServerTests(PiCase):
    def test_tokens(self):
        for stored, kind, text in (("sk-1", "token", "sk-1"), ("$MY_KEY", "variable", "MY_KEY"),
                                   ("a$$b", "token", "a$b"), ("$!x", "token", "!x"), ("none", "none", ""),
                                   ("!pass show x", "written", "!pass show x"), ("a-$B", "written", "a-$B")):
            self.assertEqual(pi.read_key(stored), (kind, text))
            self.assertEqual(pi.write_key(kind, text), stored)
        self.assertEqual(pi.read_key("${MY_KEY}"), ("variable", "MY_KEY"))

    def test_change_keeps_what_the_app_does_not_show(self):
        image = {"type": "image", "id": "a", "api": "x"}
        path = self.write("models.json", {"x": 1, "providers": {"s": {
            "baseUrl": "http://a/v1", "api": "openai-completions", "apiKey": "old", "headers": {"h": "1"},
            "models": [{"id": "a", "cost": {"input": 1}, "contextWindow": 1}, image, {"id": "gone"}]}}})
        pi.save_server("s", "http://b/v1", "openai-completions", None,
                       [{"id": "a", "contextWindow": None}, {"id": "new", "contextWindow": 5}], False)
        saved = self.read("models.json")
        self.assertEqual(saved, {"x": 1, "providers": {"s": {
            "baseUrl": "http://b/v1", "api": "openai-completions", "apiKey": "old", "headers": {"h": "1"},
            "models": [{"id": "a", "cost": {"input": 1}}, image, {"id": "new", "contextWindow": 5}]}}})
        if os.name != "nt":  # there is a token in it
            self.assertEqual({stat.S_IMODE(os.stat(p).st_mode) for p in (path, path + ".bak")}, {0o600})
        with self.assertRaisesRegex(pi.PiError, "already"):
            pi.save_server("s", "http://b/v1", "openai-completions", "k", [], True)
        pi.remove_server("s")
        self.assertEqual(self.read("models.json"), {"x": 1, "providers": {}})

    def test_token_is_sent_but_not_to_another_address(self):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                seen.append(self.path)
                good = self.headers["Authorization"] == "Bearer t"
                self.send_response(302 if "moved" in self.path else 200 if good else 401)
                self.send_header("Location", "/v1/models")
                self.end_headers()
                self.wfile.write(json.dumps({"data": [
                    {"id": "m", "meta": {"n_ctx": 8192}, "architecture": {"input_modalities": ["text", "image"]}},
                    {"id": "plain"}]}).encode())
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}"
        self.assertEqual(pi.server_models(url + "/v1", "t"), [
            {"id": "m", "contextWindow": 8192, "input": ["text", "image"]},
            {"id": "plain", "contextWindow": None, "input": ["text"]}])
        with self.assertRaisesRegex(pi.PiError, "refused"):
            pi.server_models(url + "/v1", "bad")
        seen.clear()
        with self.assertRaises(pi.PiError):
            pi.server_models(url + "/moved", "t")
        self.assertEqual(seen, ["/moved/models"])


class PackageTests(PiCase):
    def test_list(self):
        self.write("settings.json", {"packages": [
            "npm:@me/tool@1.0.0", {"source": "git:github.com/me/repo@v1", "skills": []}, "npm:gone", 5]})
        self.write("npm/node_modules/@me/tool/package.json", {"version": "1.0.0", "description": "Helps"})
        self.write("git/github.com/me/repo/package.json", {"version": "2.0.0"})
        tool, repo, gone = pi.packages()
        self.assertEqual((tool.name, tool.version, tool.about, tool.pinned), ("@me/tool", "1.0.0", "Helps", True))
        self.assertEqual((repo.version, repo.npm_name, repo.pinned), ("2.0.0", None, False))
        self.assertFalse(gone.installed)

    def test_sources(self):
        for typed, source in (("pi-subagents", "npm:pi-subagents"), ("@a/b", "npm:@a/b"),
                              ("pi install npm:a@1.2.3", "npm:a@1.2.3"),
                              ("git:git@github.com:me/repo", "git:git@github.com:me/repo"),
                              ("https://github.com/me/repo", "https://github.com/me/repo"),
                              (self.dir, self.dir)):
            self.assertEqual(pi.clean_source(typed), source)
        for bad in ("", "--help", "-l", "a b", "npm:a&calc", "https://x/$(id)", "./here", "npm:-g"):
            with self.assertRaises(pi.PiError, msg=bad):
                pi.clean_source(bad)

    def test_version_ranges_that_windows_would_change(self):
        with mock.patch("os.name", "nt"), self.assertRaisesRegex(pi.PiError, "exact one"):
            pi.clean_source("npm:tool@^1.2.0")
        with mock.patch("os.name", "posix"):
            self.assertEqual(pi.clean_source("npm:tool@^1.2.0"), "npm:tool@^1.2.0")

    def test_versions(self):
        self.assertTrue(pi.is_newer("1.10.0", "1.9.9"))
        self.assertTrue(pi.is_newer("1.0.0", "1.0.0-beta.1"))
        for latest, current in (("1.0.0", "1.0.0"), ("1.0.0", "1.1.0"), ("", "1.0"), ("1.0", "")):
            self.assertFalse(pi.is_newer(latest, current))


@unittest.skipIf(os.name == "nt", "uses a shell script as Pi")
class CommandTests(PiCase):
    def fake(self, script):
        path = self.write("fake-pi", "#!/bin/sh\n" + script)
        os.chmod(path, 0o755)
        patch = mock.patch.object(pi, "find_pi", return_value=path)
        patch.start()
        self.addCleanup(patch.stop)

    def test_output_and_progress(self):
        self.fake('echo "step $1"; sleep 0.4; printf "\\033[32mpi 1.2.3\\033[0m\\n"')
        lines = []
        self.assertEqual(pi.run(["one"], lines.append), "step one\npi 1.2.3\n")
        self.assertIn("step one", lines)
        self.assertEqual(pi.version(), "1.2.3")

    def test_failure_shows_what_pi_said(self):
        self.fake("echo 'no such package' >&2; exit 1")
        with self.assertRaisesRegex(pi.PiError, "no such package"):
            pi.run(["install", "npm:x"])

    def test_stop_also_stops_what_pi_started(self):
        self.fake('sleep 30 & echo $! > child; wait')
        started = time.monotonic()
        with self.assertRaises(pi.PiStopped):
            pi.run(["install"], should_stop=lambda: os.path.exists(os.path.join(self.dir, "child")))
        self.assertLess(time.monotonic() - started, 5)

    def test_missing(self):
        with mock.patch.object(pi, "find_pi", return_value=None):
            with self.assertRaisesRegex(pi.PiError, "not found"):
                pi.run(["list"])


if __name__ == "__main__":
    unittest.main()
