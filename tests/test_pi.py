import json
import os
import stat
import tempfile
import threading
import time
import unittest
from unittest import mock

from model_testing import pi
from model_testing.ollama_client import ModelInfo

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
        pi.add_models(HOST, [model("a:1b", ("completion", "vision", "tools", "thinking"))])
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
        pi.add_models(HOST, [model("a:1b"), model("old:1b")], 65536)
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
        pi.add_models(HOST, [model("a:1b")])
        pi.add_models("http://10.0.0.5:11434", [model("b:1b")])
        self.assertEqual(list(pi.ollama_models(HOST)[1]), ["a:1b"])
        name, models = pi.ollama_models("http://10.0.0.5:11434")
        self.assertEqual((name, list(models)), ("ollama-2", ["b:1b"]))

    def test_context_is_not_more_than_the_model_has(self):
        self.assertEqual(pi.entry_for(model("a:1b", context=8000), 32768)["contextWindow"], 8000)

    def test_a_file_with_comments_is_left_alone(self):
        text = '{\n  // my servers\n  "providers": {}\n}'
        path = self.write("models.json", text)
        with self.assertRaisesRegex(pi.PiError, "comments"):
            pi.add_models(HOST, [model("a:1b")])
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
