import io
import os
import sys
import tempfile
import unittest
from unittest import mock

from model_testing.metrics import fmt_params
from model_testing.ollama_client import (
    Cancelled, delete_model, download_size, full_name, list_models, MODEL_NAME, OllamaError, pull_model)
from model_testing.runner import time_model
from model_testing import server_settings
from model_testing.server_settings import setting_commands, SYSTEMS
from tests.fake_ollama import FakeOllama


class Speed(unittest.TestCase):
    def test_speed_and_memory(self):
        with FakeOllama(vram=lambda o: 25 * 10**7) as fake:
            result = time_model(fake.host, list_models(fake.host)[0], {"num_ctx": 8192}, runs=2)
            self.assertIsNone(result["error"])
            self.assertAlmostEqual(result["speed"], 10, 1)
            self.assertEqual(result["memory"]["vram_bytes"], 25 * 10**7)
            self.assertEqual(len(fake.requests), 5)  # loading, and two prompts twice
            self.assertTrue(all(r["options"]["num_ctx"] == 8192 for r in fake.requests))

    def test_failures_are_reported(self):
        def full(options):
            raise ValueError("cudaMalloc failed: out of memory")

        def later(options):
            return 10.0 if options["num_predict"] == 8 else full(options)
        for speed in (full, later):
            with FakeOllama(speed=speed) as fake:
                result = time_model(fake.host, list_models(fake.host)[0])
                self.assertIn("out of memory", result["error"])
                self.assertIsNone(result["speed"])

    def test_loading_may_take_longer_than_a_test(self):
        asked = []

        def generate(*_args, timeout, **_more):
            asked.append(timeout)
            raise OllamaError("x")
        with mock.patch("model_testing.runner.generate", generate):
            time_model("http://localhost:1", mock.Mock(), timeout=180)
        self.assertGreaterEqual(asked[0], 1800)

    def test_no_proxy_for_this_computer(self):
        with FakeOllama() as fake, mock.patch.dict(os.environ, http_proxy="http://127.0.0.1:9", no_proxy=""):
            self.assertIsNone(time_model(fake.host, list_models(fake.host)[0], should_stop=lambda: False)["error"])
            pull_model(fake.host, "new:1b")
            with self.assertRaises(OllamaError):
                list_models("http://ollama.invalid:11434", timeout=5)  # others do go through it

    def test_stop(self):
        with FakeOllama() as fake, self.assertRaises(Cancelled):
            time_model(fake.host, list_models(fake.host)[0], should_stop=lambda: True)


class Models(unittest.TestCase):
    def test_pull(self):
        with FakeOllama() as fake:
            seen = []
            pull_model(fake.host, "new:1b", lambda *a: seen.append(a))
            self.assertEqual(seen[-1], ("success", 7, 10))
            with self.assertRaisesRegex(OllamaError, "no such model"):
                pull_model(fake.host, "bad:1b")
            with self.assertRaises(Cancelled):
                pull_model(fake.host, "new:1b", should_stop=lambda: True)

    def test_delete(self):
        with FakeOllama() as fake:
            delete_model(fake.host, "tiny:1b")
            self.assertEqual(fake.deleted, ["tiny:1b"])

    def test_download_size(self):
        reply = io.BytesIO(b'{"layers": [{"size": 5}, {"size": 7}]}')
        with mock.patch("urllib.request.urlopen", return_value=reply) as opened:
            self.assertEqual(download_size("qwen3.5:4b"), 12)
            self.assertTrue(opened.call_args[0][0].full_url.endswith(
                "/v2/library/qwen3.5/manifests/4b"))
        self.assertIsNone(download_size("hf.co/org/model"))

    def test_names(self):
        for name in ("qwen3.5:4b", "user/model", "hf.co/org/repo:Q4_K_M"):
            self.assertTrue(MODEL_NAME.fullmatch(name), name)
        for name in ("", "a b", "x;rm", "../x", "a:b:c"):
            self.assertFalse(MODEL_NAME.fullmatch(name), name)
        self.assertEqual(full_name("hf.co/a/b"), "hf.co/a/b:latest")


class Parameters(unittest.TestCase):
    def test_shown_in_billions(self):
        for text, shown in (("27.3B", "27.3"), ("56B, 3B active", "56"), ("134.52M", "0.13"),
                            ("1.2T", "1200"), ("", "—"), (None, "—"), ("unknown", "—")):
            self.assertEqual(fmt_params(text), shown)


class Commands(unittest.TestCase):
    def test_every_system_has_commands(self):
        for system in SYSTEMS:
            for command in setting_commands("OLLAMA_KEEP_ALIVE", "5m", system):
                self.assertIn("ollama_keep_alive", command.lower())

    def test_only_plain_values_go_into_a_command(self):
        self.assertIn("-1", setting_commands("OLLAMA_KEEP_ALIVE", "-1", "windows")[0])
        for value in ("", "1; rm x", "$(x)", "a b", '"', "1\n2"):
            with self.assertRaises(ValueError):
                setting_commands("OLLAMA_KEEP_ALIVE", value, "linux")

    def test_removed_windows_setting_is_gone_at_once(self):
        """Also when this app was started with it, and Undo is known before anything can go wrong."""
        name, stored, kept = "OLLAMA_KV_CACHE_TYPE", {"OLLAMA_KV_CACHE_TYPE": "q8_0"}, []

        def run(command, **_more):
            if command[0] == "setx":
                stored[command[1]] = command[2]
            else:
                del stored[name]
        with (mock.patch.dict(os.environ, {name: "q8_0"}), mock.patch("subprocess.run", run),
              mock.patch.object(server_settings, "_windows_environment", lambda whole: {} if whole else dict(stored))):
            server_settings.apply_settings({name: None}, "windows", kept.append)
            self.assertIsNone(server_settings.own_value(name, "windows"))
            server_settings.apply_settings({name: None}, "windows", kept.append)  # nothing left to do
            self.assertEqual(kept, [{name: "q8_0"}])
            with (mock.patch.object(server_settings, "_ollama_environment", return_value={}),
                  self.assertRaisesRegex(OllamaError, "is used instead")):
                server_settings.apply_settings({name: "f16"}, "windows", kept.append)
            self.assertEqual(kept[1:], [{name: None}])

    @unittest.skipUnless(sys.platform.startswith("linux"), "needs a Linux shell")
    def test_service_settings_are_applied_and_undone(self):
        with tempfile.TemporaryDirectory() as folder:
            log, drop = os.path.join(folder, "log"), os.path.join(folder, "ollama.service.d")
            with open(os.path.join(folder, "systemctl"), "w") as f:
                f.write(f'#!/bin/sh\necho "$@" >> {log}\n')
            os.chmod(f.name, 0o755)

            def environment(_system):  # what systemd would make of the files
                names = [name for name, *_ in server_settings.SETTINGS]
                return {n: v for n in names if (v := server_settings.own_value(n, "systemd-user")) is not None}
            with (mock.patch.dict(os.environ, PATH=f"{folder}:{os.environ['PATH']}"),
                  mock.patch.object(server_settings, "_folder", lambda _system: drop),
                  mock.patch.object(server_settings, "_ollama_environment", environment)):
                change = {"OLLAMA_KEEP_ALIVE": "30m", "OLLAMA_NUM_PARALLEL": "1"}
                before = server_settings.apply_settings(change, "systemd-user")
                self.assertEqual(before, dict.fromkeys(change))
                self.assertEqual(environment(""), change)
                self.assertEqual(server_settings.apply_settings({"OLLAMA_KEEP_ALIVE": "1h"}, "systemd-user"),
                                 {"OLLAMA_KEEP_ALIVE": "30m"})
                server_settings.apply_settings(before, "systemd-user")
                self.assertEqual((environment(""), os.listdir(drop)), ({}, []))
                for bad in ({"OLLAMA_KEEP_ALIVE": '1"\nExecStart=x'}, {"PATH": "x"}):
                    with self.assertRaises(ValueError):
                        server_settings.apply_settings(bad, "systemd-user")
            with open(log) as f:
                self.assertEqual(f.read().splitlines()[:2], ["--user daemon-reload", "--user restart ollama"])


if __name__ == "__main__":
    unittest.main()
