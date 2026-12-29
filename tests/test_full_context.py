import os
import re
import tempfile
import time
import unittest
from unittest import mock

from model_testing import full_context as full
from model_testing.ollama_client import Cancelled, generate, list_models, OllamaError
from tests.fake_ollama import FakeOllama

MINE = {"num_ctx": 8192, "num_thread": 8}


class FullContext(unittest.TestCase):
    def setUp(self):
        for name, value in (("free_ram", 20 * 10**9), ("free_vram", 10**9)):
            patch = mock.patch.object(full.tuning, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)

    def run_it(self, options=MINE, reply=None, speed=lambda o: 10.0, shown=None, tokens=lambda p: len(p) // 4):
        with FakeOllama(speed, reply=reply) as fake:
            fake.tokens = tokens
            fake.shown["tiny:1b"] = shown or {}
            result = full.run(fake.host, list_models(fake.host)[0], options)
            self.sent = [r["options"] for r in fake.requests]
            return result

    def test_codes_are_where_they_should_be(self):
        text, codes = full.build_prompt(300, seed=1)
        at = [text.index(codes[place]) / len(text) for place in full.PLACES]
        self.assertLess(at[0], 0.05)
        self.assertTrue(0.4 < at[1] < 0.6)
        self.assertGreater(at[2], 0.95)
        self.assertEqual(re.findall(r"code of the (\w+) is", text), ["archive", "garage", "cellar"])

    def test_fills_the_context_but_not_too_far(self):
        result = self.run_it()
        self.assertTrue(0.85 * 8192 < result["filled"] < 8192 - full.REPLY, result["filled"])
        self.assertEqual(full.verdict(result), ("Passed at 8,192", "best"))
        self.assertIn("nothing was cut off", full.explain(result))

    def test_forgotten_and_unfinished(self):
        def only_last(prompt):
            return re.findall(r"code of the \w+ is (\d+)", prompt)[-1]
        result = self.run_it(reply=only_last)
        self.assertEqual(result["found"], ["end"])
        self.assertEqual(full.verdict(result), ("Stable at 8,192, but missed facts", "warn"))
        self.assertIn("beginning and middle", full.explain(result))
        self.assertIn("never got to the answer", full.verdict({**result, "cut_off": True})[0])

    def test_out_of_memory_while_reading(self):
        calls = []

        def speed(_options):
            calls.append(1)
            if len(calls) > 1:
                raise ValueError("CUDA error: out of memory")
            return 10.0
        result = self.run_it(speed=speed)
        self.assertEqual(result["error"], "CUDA error: out of memory")
        self.assertEqual(full.verdict(result), ("Out of memory at 8,192", "error"))
        self.assertIn("less context", full.explain(result))

    def test_warnings(self):
        good = self.run_it({**MINE, "num_gpu": 99})
        for change, text in (({"ram_free": 10**9}, "memory is nearly full"), ({"gpu_free": 10**7}, "GPU is nearly full"),
                             ({"read_seconds": 200}, "slow to read"), ({"context": 4096}, "gave only 4,096"),
                             ({"filled": 3000}, "Only 3,000 of 8,192")):
            found = full.verdict({**good, **change})
            self.assertIn(text, found[0])
            self.assertEqual(found[1], "warn")
        self.assertEqual(full.verdict({**good, "options": MINE, "gpu_free": 10**7})[1], "best")

    def test_what_is_stored_in_the_model(self):
        result = self.run_it(None, shown={"parameters": "num_ctx   8192\nnum_thread   6"})
        self.assertEqual(result["options"], {"num_ctx": 8192, "num_thread": 6})
        self.assertFalse(any("num_ctx" in options or "num_thread" in options for options in self.sent))

    def test_too_small(self):
        self.assertIn("too small", self.run_it({"num_ctx": 512})["error"])

    def test_saved_results(self):
        result, saved = self.run_it(), {}
        model = mock.Mock(size_bytes=result["size_bytes"])
        model.name = "tiny:1b"
        full.add(saved, "tiny:1b", {**result, "error": "old"})
        full.add(saved, "tiny:1b", result)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "full.json")
            full.save(path, {**saved, "odd": [{"when": "x"}], "worse": 3})
            loaded = full.load(path)
        self.assertEqual(loaded, saved)
        self.assertEqual(full.find(loaded, model, MINE), result)
        self.assertIsNone(full.find(loaded, model, {"num_ctx": 4096}))
        model.size_bytes *= 2
        self.assertIsNone(full.find(loaded, model, MINE))

    def test_sizes_of_a_range(self):
        self.assertEqual(full.sizes_between(8192, 24576), [8192, 12288, 16384, 24576])
        self.assertEqual(full.sizes_between(20000, 10000), [10000, 12288, 16384, 20000])
        self.assertEqual(full.sizes_between(8192, 131072, 10000), [8192, 10000])
        self.assertEqual(full.sizes_between(8192, 8192), [8192])
        for ends in ((None, 8192), (1024, 8192)):
            with self.assertRaises(ValueError):
                full.sizes_between(*ends)

    def run_sizes(self, speed, **more):
        results = []
        with FakeOllama(speed) as fake:
            fake.tokens = lambda p: len(p) // 4
            full.run_sizes(fake.host, list_models(fake.host)[0], [{"num_ctx": n} for n in (32768, 8192, 16384)],
                           results.append, **more)
        return {r["options"]["num_ctx"]: r for r in results}

    def test_range_stops_at_the_first_failure(self):
        def speed(options):
            if options["num_ctx"] >= 16384:
                raise ValueError("CUDA error: out of memory")
            return 10.0
        results = self.run_sizes(speed)
        self.assertEqual(list(results), [8192, 16384])
        self.assertEqual(full.largest(results), (8192, 8192))
        self.assertEqual(full.conclude(results), "Largest that passed: 8,192. Out of memory at 16,384.")
        self.assertEqual(list(self.run_sizes(speed, skip_after_failure=False)), [8192, 16384, 32768])
        self.assertEqual(self.run_sizes(speed, should_stop=lambda: True), {})

    def test_conclusions(self):
        good = self.run_sizes(lambda _o: 10.0)
        self.assertEqual(full.conclude(good), "Largest that passed: 32,768. Nothing larger was tested.")
        slow = {**good, 32768: {**good[32768], "read_seconds": 200}}
        self.assertEqual(full.largest(slow), (16384, 32768))
        self.assertIn("Works at 32,768, but slow to read.", full.conclude(slow))
        forgot = {**good, 8192: {**good[8192], "found": []}}
        self.assertIn("trouble at 8,192", full.conclude(forgot))
        self.assertIn("None of the tested sizes", full.conclude({8192: forgot[8192]}))
        self.assertIn("No sizes tested", full.conclude({}))

    def test_newest_result_of_each_size(self):
        result = self.run_it()
        model = mock.Mock(size_bytes=result["size_bytes"])
        model.name = "tiny:1b"
        old = {**result, "options": {"num_ctx": 8192}, "when": "20200101T000000Z"}
        self.assertEqual(full.by_size({"tiny:1b": [result, old]}, model), {8192: result})

    def test_stops_while_ollama_is_silent(self):
        def slow(_options):
            time.sleep(4)
            return 10.0
        with FakeOllama(slow) as fake:
            started = time.monotonic()
            with self.assertRaises(Cancelled):
                generate(fake.host, "tiny:1b", "Hi", should_stop=lambda: time.monotonic() - started > 0.5)
            self.assertLess(time.monotonic() - started, 2)

    def test_waits_no_longer_than_the_time_limit(self):
        def slow(_options):
            time.sleep(3)
            return 10.0
        with FakeOllama(slow) as fake:
            started = time.monotonic()
            with self.assertRaisesRegex(OllamaError, "no reply within 1 s"):
                generate(fake.host, "tiny:1b", "Hi", timeout=1, should_stop=lambda: False)
            self.assertLess(time.monotonic() - started, 2)
            self.assertEqual(generate(fake.host, "tiny:1b", "Hi", should_stop=lambda: False).text, "Paris.")
