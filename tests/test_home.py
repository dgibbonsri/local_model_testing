import unittest
from unittest import mock

from model_testing import home
from model_testing.full_context import stored_settings
from model_testing.ollama_client import loaded_models
from model_testing.programs import Installed
from tests.fake_ollama import FakeOllama


def trial(speed, **options):
    return {"why": "x", "options": options, "speed": speed, "gpu_percent": 10.0, "error": None if speed else "failed"}


MEASURED = {"trials": [trial(10.0, num_ctx=8192), trial(15.0, num_ctx=8192, num_thread=10),
                       trial(14.8, num_ctx=8192, num_thread=8), trial(None, num_ctx=8192, num_gpu=9)]}
ALL = {key: Installed("9.0") for key in ("ollama", "python", "node", "pi")}


class ModelStatus(unittest.TestCase):
    def status(self, measured=MEASURED, counts=True, **used):
        return home.model_status(used, measured, counts)

    def test_settings_in_use_are_compared_with_what_was_measured(self):
        for used, text, speed in (
                ({"num_ctx": 8192, "num_thread": 10}, "✓ Tuned", 15.0),
                ({"num_ctx": 8192, "num_thread": 8}, "✓ Tuned", 14.8),  # as good as equal
                ({"num_ctx": 8192}, "Can be faster", 10.0),
                ({"num_ctx": 8192, "num_thread": 4}, "Not the tuned settings", None),
                ({"num_ctx": 8192, "num_gpu": 9}, "Failed when tested", None),
                ({"num_ctx": 16384, "num_thread": 10}, "Context not tested", None),
                ({}, "Context not tested", None)):
            with self.subTest(used):
                found = self.status(**used)
                self.assertEqual((found.text, found.speed), (text, speed))

    def test_reading_counts_for_the_use(self):
        trials = [{**trial(20.0, num_ctx=8192, num_thread=8), "read_speed": 100.0},
                  {**trial(18.0, num_ctx=8192, num_thread=10), "read_speed": 400.0}]
        for use, text in ((None, "✓ Tuned"), ("pi", "Can be faster")):
            self.assertEqual(home.model_status(trials[0]["options"], {"trials": trials}, True, use, 8192).text, text)
        self.assertEqual(home.fastest(trials[0]["options"], {"trials": trials}, True, "pi"), trials[1]["options"])
        self.assertEqual(home.model_status(trials[0]["options"], {"trials": trials}, True, "pi", 24576).text,
                         "Too little context")

    def test_without_a_usable_measurement(self):
        self.assertEqual(self.status(measured=None, num_ctx=8192).text, "Not tuned")
        self.assertEqual(self.status(counts=False, num_ctx=8192, num_thread=10).text, "Tune again")
        self.assertEqual(home.model_status(None, MEASURED, True).text, "Unknown")

    def test_fastest_keeps_the_context(self):
        best = {"num_ctx": 8192, "num_thread": 10}
        for used in ({"num_ctx": 8192}, {"num_ctx": 8192, "num_thread": 4}, {"num_ctx": 8192, "num_gpu": 9}):
            self.assertEqual(home.fastest(used, MEASURED, True), best)
        for used in (best, {"num_ctx": 8192, "num_thread": 8}, {"num_ctx": 16384}, None):
            self.assertIsNone(home.fastest(used, MEASURED, True))
        self.assertIsNone(home.fastest({"num_ctx": 8192}, MEASURED, False))

    def test_in_use_leaves_out_what_ollama_decides(self):
        shown = {"parameters": "num_ctx 8192\nnum_gpu -1\nnum_thread 0\ntemperature 1"}
        self.assertEqual(stored_settings(shown), {"num_ctx": 8192})
        shown = {"parameters": "num_thread 8", "serving_context_length": 4096}
        self.assertEqual(stored_settings(shown), {"num_ctx": 4096, "num_thread": 8})


class Tuned(unittest.TestCase):
    def test_needs_tuning(self):
        for counts, need, wanted in ((True, 8192, False), (True, None, False), (True, 16384, True), (False, 8192, True)):
            self.assertEqual(home.needs_tuning(counts, MEASURED, need), wanted, (counts, need))
        self.assertTrue(home.needs_tuning(False, None, 8192))

    def test_line(self):
        good, bad, unknown = (home.Status("", tag, "") for tag in ("best", "warn", "muted"))
        for statuses, text in (([good, bad, good], "2 of 3 models are tuned"), ([good, good], "All models are tuned"),
                               ([good, unknown], ""), ([], ""), ([bad], "Your model is not tuned")):
            self.assertEqual(home.tuned_line(statuses), text)


class Apps(unittest.TestCase):
    def states(self, installed, newest=None):
        return {a.key: a.state for a in home.apps(installed, newest or {})}

    def test_states(self):
        with mock.patch("model_testing.home._find_git", return_value=True):
            self.assertEqual(set(self.states({}).values()), {"looking"})
            self.assertEqual(set(self.states(ALL, {"python": "8.1"}).values()), {"ok"})
            self.assertEqual(self.states(ALL, {"ollama": "9.1"})["ollama"], "update")
            missing = {**ALL, "node": Installed()}
            self.assertEqual(self.states(missing)["node"], "needed")
            self.assertEqual(self.states({**missing, "pi": Installed()})["node"], "optional")
            self.assertEqual(self.states({**ALL, "pi": Installed()})["pi"], "optional")

    def test_zstd_only_matters_without_ollama(self):
        with mock.patch("sys.platform", "linux"), mock.patch("sys.version_info", (3, 12)), \
                mock.patch("shutil.which", return_value=None):
            self.assertNotIn("zstd", self.states(ALL))
            self.assertEqual(self.states({**ALL, "ollama": Installed()})["zstd"], "needed")


class Attention(unittest.TestCase):
    def test_most_important_first(self):
        with mock.patch("model_testing.home._find_git", return_value=True):
            good, no_ollama = home.apps(ALL, {}), home.apps({**ALL, "ollama": Installed()}, {})
            old = home.apps(ALL, {"pi": "9.9"})
        for args, does in (((no_ollama, False, 0, 0, 0), "app:ollama"), ((good, None, 0, 0, 0), ""),
                           ((good, False, 0, 0, 0), "refresh"), ((good, True, 0, 0, 0), "add"),
                           ((old, True, 5, 2, 1), "pi:models"), ((old, True, 5, 2, 0), "show"),
                           ((old, True, 5, 0, 0), "programs"), ((good, True, 5, 0, 0), "")):
            self.assertEqual(home.attention(*args)[2], does)


class Texts(unittest.TestCase):
    def test_server_line(self):
        def line(**values):
            return home.server_line({f"OLLAMA_{k}": {"value": v} for k, v in values.items()})
        self.assertEqual(line(), "Flash attention default · KV cache default · Default context default · Parallel default")
        self.assertEqual(line(FLASH_ATTENTION="1", KV_CACHE_TYPE="q8_0", CONTEXT_LENGTH="8192", NUM_PARALLEL="1"),
                         "Flash attention on · KV cache q8_0 · Default context 8,192 · Parallel 1")
        self.assertIn("attention off", line(FLASH_ATTENTION="false"))

    def test_short_list(self):
        self.assertEqual(home.short_list(["a", "b", "c"], 2), "a, b and 1 more")
        self.assertEqual(home.short_list(["a", "b"], 2), "a, b")


class Loaded(unittest.TestCase):
    def test_loaded_models_count_what_the_cpu_reads_from_the_file(self):
        with FakeOllama() as fake:
            self.assertEqual(loaded_models(fake.host, {"tiny:1b": 1000}), {})
            fake.loaded = {"name": "tiny:1b", "size": 500, "size_vram": 400, "context_length": 8192, "expires": None}
            self.assertEqual(loaded_models(fake.host, {"tiny:1b": 1000}), {
                "tiny:1b": {"size_bytes": 1000, "vram_bytes": 400, "context_length": 8192, "expires": None}})
            self.assertEqual(loaded_models(fake.host, {})["tiny:1b"]["size_bytes"], 500)
