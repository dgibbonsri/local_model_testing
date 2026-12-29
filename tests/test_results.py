import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

from model_testing import metrics, report
from model_testing.metrics import aggregate_model, fmt_params
from model_testing.ollama_client import (
    Cancelled, delete_model, download_size, full_name, list_models, MODEL_NAME, OllamaError, pull_model)
from model_testing.runner import count_steps, run_model
from model_testing import server_settings
from model_testing.server_settings import setting_commands, SYSTEMS
from tests.fake_ollama import FakeOllama


def summary(model="m", speeds=(10, 10), tuning=None, **extra):
    result = {"model": model, "tuning": tuning, "test_version": 2, "prompts": [
        {"prompt_id": "short", "runs": [{"eval_tokens_per_sec": s, "sanity_pass": True} for s in speeds]}]}
    return aggregate_model({**result, **extra})


class Noise(unittest.TestCase):
    def test_spread(self):
        self.assertEqual(summary(speeds=(9, 10, 11))["spread_percent"], 10.0)
        self.assertIsNone(summary(speeds=(9,))["spread_percent"])

    def test_threshold(self):
        steady, shaky = summary(), summary(speeds=(8, 10, 12))
        self.assertEqual(metrics.noise_percent(steady, steady), 5.0)
        self.assertEqual(metrics.noise_percent(steady, shaky), 20.0)
        self.assertEqual(metrics.noise_percent(steady, summary(speeds=(10,))), 10.0)
        self.assertEqual(metrics.noise_percent(steady, steady, 90), 20.0)

    def test_repeats_need_identical_settings(self):
        a, b = summary(speeds=(10, 10)), summary(speeds=(11, 11))
        self.assertAlmostEqual(metrics.repeat_noise([(a, {}), (b, {})]), 10)
        self.assertEqual(metrics.repeat_noise([(a, None), (b, None)]), 0)
        self.assertEqual(metrics.repeat_noise([(a, {}), (b, {"X": "1"})]), 0)
        self.assertEqual(metrics.repeat_noise(
            [(a, {}), (summary(speeds=(11, 11), tuning={"num_ctx": 1}), {})]), 0)


class Picks(unittest.TestCase):
    def picks(self, runs):
        return {p["job"]: p["model"] for p in metrics.best_picks(runs)}

    def test_no_data(self):
        self.assertEqual(set(self.picks([]).values()), {None})

    def test_best_for_each_job(self):
        def smart(coding, total):
            return {"accuracy": total, "categories": {"coding": coding}}
        fast = summary("fast", (50, 50), smartness=smart(40, 60),
                       long_input={"passed": False, "total_ms": None})
        good = summary("good", (10, 10), smartness=smart(90, 95),
                       long_input={"passed": True, "total_ms": 900, "prompt_tokens": 3000})
        self.assertEqual(self.picks([fast, good]), {"Quick chat": "fast", "Coding": "good",
                         "Best answers": "good", "Long documents": "good"})

    def test_old_scores_are_ignored(self):
        old = summary("old", smartness={"accuracy": 100.0}, test_version=1)
        self.assertIsNone(self.picks([old])["Best answers"])
        self.assertIsNone(metrics.current_smartness(old))


class Benchmark(unittest.TestCase):
    def test_run_save_and_load(self):
        with FakeOllama(vram=lambda o: 25 * 10**7) as fake, tempfile.TemporaryDirectory() as out:
            steps = []
            model = list_models(fake.host)[0]
            result = run_model(fake.host, model, runs=2, smartness=True, long_input=True,
                               tuning={"num_ctx": 8192}, on_step=lambda: steps.append(1))
            self.assertEqual(len(steps), count_steps(["a", "b", "c"], 2, True, True))
            self.assertIsNone(result["error"])
            self.assertTrue(result["long_input"]["passed"])
            self.assertEqual(result["memory"]["vram_bytes"], 25 * 10**7)
            saved = report.write_reports([result], out, fake.host, 2, note="first  try <b>")
            loaded = report.load_report(saved["dir"])
            self.assertEqual(loaded["note"], "first try <b>")
            s = loaded["summaries"][0]
            self.assertEqual(s["sanity_pass_rate"], 1.0)
            self.assertAlmostEqual(s["overall_median_tokens_per_sec"], 10, 1)
            self.assertEqual(metrics.fmt_gpu(s["memory"]), "25%")
            report.save_note(saved["dir"], "changed")
            self.assertEqual(report.load_report(saved["dir"])["note"], "changed")
            self.assertEqual(os.listdir(saved["dir"]), ["results.json"])

    def test_delete(self):
        with tempfile.TemporaryDirectory() as out:
            for name, files in (("a", ("results.json", "report.html")), ("b", ("results.json", "mine.txt"))):
                path = os.path.join(out, name)
                os.makedirs(path)
                for file in files:
                    open(os.path.join(path, file), "w").close()
                report.delete_report(path)
            self.assertEqual(os.listdir(out), ["b"])
            self.assertEqual(os.listdir(os.path.join(out, "b")), ["mine.txt"])  # not ours, so kept

    def test_expected_time(self):
        run = {"latency_ms": 2000, "eval_tokens_per_sec": 10}
        s = aggregate_model({"model": "m", "warmup_ms": 5000, "long_input": {"total_ms": 7000}, "prompts": [
            {"prompt_id": "short", "runs": [run, run]}]})
        self.assertEqual(metrics.expected_seconds(s, ["short"], 3, 0, False), 11)
        self.assertEqual(metrics.expected_seconds(s, ["short", "new"], 1, 10, True), 5 + 4 + 20 + 7)
        self.assertIsNone(metrics.expected_seconds(summary(), ["short"], 1, 0, False))

    def test_benchmarks_from_the_first_version_still_load(self):
        with tempfile.TemporaryDirectory() as out:
            path = os.path.join(out, "20260101T000000Z")
            os.makedirs(path)
            old = {"timestamp": "20260101T000000Z", "host": "http://x", "runs_per_prompt": 1,
                   "models": [{"model": "qwen3.5:4b", "prompts": [], "error": "failed"}]}
            with open(os.path.join(path, "results.json"), "w", encoding="utf-8") as f:
                json.dump(old, f)
            self.assertEqual(len(report.list_reports(out)), 1)
            loaded = report.load_report(path)
            self.assertIsNone(loaded["server_settings"])
            self.assertEqual(loaded["summaries"][0]["test_version"], 1)

    def test_small_context_skips_long_input(self):
        with FakeOllama() as fake:
            result = run_model(fake.host, list_models(fake.host)[0], runs=1, long_input=True,
                               tuning={"num_ctx": 2048})
            self.assertIn("too small", result["long_input"]["reason"])

    def test_failures_are_reported(self):
        def full(options):
            raise ValueError("cudaMalloc failed: out of memory")
        with FakeOllama(speed=full) as fake:
            result = run_model(fake.host, list_models(fake.host)[0])
            self.assertIn("out of memory", result["error"])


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
