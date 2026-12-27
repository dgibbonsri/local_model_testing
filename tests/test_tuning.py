import unittest

from model_testing.autotune import autotune
from model_testing.ollama_client import Cancelled, list_models
from model_testing.tuning import clean, describe, fit_note, Hardware, recommend
from tests.fake_ollama import FakeOllama

HW = Hardware("GPU", 4 * 2**30, 32 * 2**30, 10)


class Recommend(unittest.TestCase):
    def test_small_model_goes_on_the_gpu(self):
        self.assertEqual(recommend("m", 3 * 10**9, None, HW, {})[0], {"num_ctx": 16384, "num_gpu": 99})

    def test_context_shrinks_after_running_out_of_memory(self):
        self.assertEqual(recommend("m", 3 * 10**9, None, HW, {"m": {16384}})[0]["num_ctx"], 8192)
        self.assertNotIn("num_gpu", recommend("m", 3 * 10**9, None, HW, {"m": {4096}})[0])

    def test_big_models(self):
        self.assertEqual(recommend("m", 10**10, None, HW, {})[0], {"num_ctx": 8192, "num_thread": 8})
        self.assertEqual(recommend("m", 10**11, None, HW, {})[0], {})

    def test_fit_note(self):
        self.assertFalse(fit_note(10**11, HW)[0])
        self.assertIn("fast", fit_note(2 * 10**9, HW)[1])
        self.assertTrue(fit_note(10**11, Hardware())[0])  # unknown memory: don't block

    def test_clean(self):
        self.assertEqual(clean({"num_ctx": " 4096 ", "num_gpu": "", "junk": 1}), {"num_ctx": 4096})
        for bad in ("abc", "1", "1.5"):
            with self.assertRaises(ValueError):
                clean({"num_ctx": bad})
        self.assertEqual(describe({}), "default")


class AutoTune(unittest.TestCase):
    def tune(self, speed, vram=lambda o: 0, current=None, **kw):
        with FakeOllama(speed, vram) as fake:
            return autotune(fake.host, list_models(fake.host)[0], HW, 8192, current, **kw)

    def test_picks_fastest_threads_on_a_split_model(self):
        def speed(o):
            if o.get("num_gpu") == 99:
                raise ValueError("out of memory")
            return (5 if o.get("num_gpu") == 0 else 10) + (3 if o.get("num_thread") == 8 else 0) \
                - (4 if o["num_ctx"] > 8192 else 0)
        result = self.tune(speed, lambda o: 0 if o.get("num_gpu") == 0 else 500)
        self.assertEqual(result["best"]["options"], {"num_ctx": 8192, "num_thread": 8})
        self.assertIn("out of memory", next(t for t in result["trials"]
                                            if t["options"].get("num_gpu") == 99)["error"])
        self.assertTrue(any(t["why"] == "More on the GPU" for t in result["trials"]))

    def test_full_gpu_skips_threads_and_takes_free_context(self):
        result = self.tune(lambda o: 50 if o.get("num_gpu") == 99 else 20,
                           lambda o: 1000 if o.get("num_gpu") == 99 else 500)
        self.assertEqual(result["best"]["options"], {"num_ctx": 16384, "num_gpu": 99})
        self.assertFalse(any("num_thread" in t["options"] for t in result["trials"]))

    def test_keeps_current_settings_when_nothing_is_faster(self):
        mine = {"num_ctx": 16384, "num_gpu": 99}
        result = self.tune(lambda o: 50, lambda o: 1000, current=mine)
        self.assertEqual(result["best"]["options"], mine)

    def test_nothing_works(self):
        def fail(o):
            raise ValueError("out of memory")
        self.assertIsNone(self.tune(fail)["best"])

    def test_stop(self):
        with self.assertRaises(Cancelled):
            self.tune(lambda o: 10, should_stop=lambda: True)
