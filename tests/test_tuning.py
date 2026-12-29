import json
import os
import tempfile
import unittest
from unittest import mock

from model_testing.ollama_client import Cancelled, list_models
from model_testing.report import write_reports
from model_testing.tuning import (
    autotune, clean, describe, fit_note, Hardware, load_measured, measurement, recommend, recommend_all,
    hints, options_for, plan, save_measured, tested_sizes, with_earlier)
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

    def test_auto_tune_result_becomes_the_recommendation(self):
        size, best = 3 * 10**9, {"num_ctx": 8192, "num_gpu": 20}
        trial = {"why": "x", "options": best, "speed": 16.6, "gpu_percent": 80.0, "error": None}
        m = measurement({"best": trial, "trials": [trial]}, size, HW)
        m["when"] = "20261227T120000Z"
        with tempfile.TemporaryDirectory() as out:
            def ask(size=size, hw=HW, measured={"m": m}):
                return recommend_all([("m", size, None)], hw, out, measured)["m"]

            def fail(when, options):
                os.makedirs(os.path.join(out, when))
                with open(os.path.join(out, when, "results.json"), "w") as f:
                    json.dump({"models": [{"model": "m", "error": "out of memory",
                                           "tuning": options}]}, f)

            path = os.path.join(out, "autotune.json")
            save_measured(path, {"m": m, "broken": {"when": "x"}})
            self.assertEqual(load_measured(path), {"m": m})
            self.assertEqual(load_measured(path + "x"), {})

            self.assertEqual((ask().options, ask().speed), (best, 16.6))
            self.assertIn("Measured: 16.6 tok/s", ask().reason)
            self.assertEqual(ask(size + 300).options, best)  # only a stored setting changed
            self.assertEqual(ask(hw=Hardware("GPU", HW.vram_bytes, HW.ram_bytes - 10**8, 10)).options, best)
            self.assertTrue(ask(measured={}).reason.startswith("Estimate"))
            self.assertIn("older version", ask(measured={"m": {**m, "trials": []}}).reason)
            self.assertIn("model has changed", ask(size + 10**8).reason)
            for hw in (Hardware("GPU", 8 * 2**30, HW.ram_bytes, 10),
                       Hardware("GPU", HW.vram_bytes, HW.ram_bytes // 2, 10)):
                self.assertIn("hardware has changed", ask(hw=hw).reason)

            fail("20261226T120000Z", best)  # before the measurement
            fail("20261228T120000Z", {"num_ctx": 16384, "num_gpu": 20})  # more context
            fail("20261228T120001Z", {"num_ctx": 8192, "num_gpu": 99})  # more layers
            self.assertEqual(ask().options, best)
            fail("20261229T120000Z", best)
            self.assertIsNone(ask().speed)
            self.assertIn("ran out of GPU memory", ask().reason)

    def test_reports_show_the_auto_tune_result(self):
        trial = {"why": "x", "options": {"num_ctx": 4096}, "speed": 9.0, "gpu_percent": None, "error": None}
        m = measurement({"best": trial, "trials": [trial]}, 10**9, HW)
        with FakeOllama() as fake, tempfile.TemporaryDirectory() as out, \
                mock.patch("model_testing.report.detect_hardware", return_value=HW):
            result = {"model": "tiny:1b", "size_bytes": 10**9, "prompts": [], "error": None}
            saved = write_reports([result], out, fake.host, 1, measured={"tiny:1b": m})
            self.assertEqual(saved["summaries"][0]["recommended"]["options"], {"num_ctx": 4096})
            self.assertIn("Measured: 9.0 tok/s", saved["summaries"][0]["recommended"]["reason"])

    def test_fit_note(self):
        self.assertFalse(fit_note(10**11, HW)[0])
        self.assertIn("fast", fit_note(2 * 10**9, HW)[1])
        self.assertTrue(fit_note(10**11, Hardware())[0])  # unknown memory: don't block

    def test_hints(self):
        shown = {"model_info": {"x.block_count": 30}, "serving_context_length": 8192}
        hw = Hardware("GPU", 4 * 2**30, 32 * 2**30, 10, 14)
        found = hints(shown, hw, 18 * 10**9, 262144)
        self.assertIn("Blank = 8,192", found["num_ctx"])
        self.assertIn("up to 262,144", found["num_ctx"])
        self.assertIn("30 layers. Too big", found["num_gpu"])
        self.assertIn("10 main cores, 14 threads in all; try 6 to 10", found["num_thread"])
        stored = hints({**shown, "parameters": "num_thread   8\nnum_gpu 0"}, hw)
        self.assertIn("Blank = 8, stored", stored["num_thread"])
        self.assertIn("Blank = 0, stored", stored["num_gpu"])
        remote = hints(None, None, 10**9)
        self.assertNotIn("GPU", remote["num_gpu"])
        self.assertNotIn("computer", remote["num_thread"])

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
        result = self.tune(speed, lambda o: 0 if o.get("num_gpu") == 0 else 5 * 10**8)
        self.assertEqual(result["best"]["options"], {"num_ctx": 8192, "num_thread": 8})
        self.assertIn("out of memory", next(t for t in result["trials"]
                                            if t["options"].get("num_gpu") == 99)["error"])
        self.assertTrue(any(t["why"] == "More on the GPU" for t in result["trials"]))

    def test_full_gpu_skips_threads_and_takes_free_context(self):
        result = self.tune(lambda o: 50 if o.get("num_gpu") == 99 else 20,
                           lambda o: 10**9 if o.get("num_gpu") == 99 else 5 * 10**8)
        self.assertEqual(result["best"]["options"], {"num_ctx": 16384, "num_gpu": 99})
        self.assertFalse(any("num_thread" in t["options"] for t in result["trials"]))

    def test_keeps_current_settings_when_nothing_is_faster(self):
        mine = {"num_ctx": 16384, "num_gpu": 99}
        result = self.tune(lambda o: 50, lambda o: 10**9, current=mine)
        self.assertEqual(result["best"]["options"], mine)

    def test_split_model_that_looks_all_on_the_gpu(self):
        """Ollama reports only the GPU part of some split models, and may use few threads."""
        mine = {"num_ctx": 8192, "num_thread": 8}
        result = self.tune(lambda o: {None: 9, 6: 14, 8: 15}.get(o.get("num_thread"), 12)
                           - (2 if o["num_ctx"] > 8192 else 0), lambda o: 6 * 10**7, current=mine)
        self.assertEqual(result["best"]["options"], mine)
        self.assertAlmostEqual(result["trials"][0]["gpu_percent"], 6)
        tried = {t["why"] for t in result["trials"]}
        self.assertLessEqual({"CPU only", "10 CPU threads", "6 CPU threads", "Twice the context"}, tried)

    def test_faster_settings_with_too_little_context_do_not_win(self):
        result = self.tune(lambda o: 50 if o["num_ctx"] < 8192 else 10, current={"num_ctx": 2048})
        self.assertGreaterEqual(result["best"]["options"]["num_ctx"], 8192)

    def test_compares_chosen_sizes_and_shares_with_the_cpu_when_the_gpu_is_full(self):
        def fits(o):
            return o["num_ctx"] <= 12288
        def speed(o):
            if o.get("num_gpu") == 99 and not fits(o):
                raise ValueError("out of memory")
            return 40 if fits(o) else 20 if o.get("num_thread") == 8 else 10
        result = self.tune(speed, lambda o: 10**9 if fits(o) else 5 * 10**8,
                           current={"num_ctx": 8192, "num_gpu": 99}, up_to=20000)
        found = tested_sizes(result)
        self.assertEqual({size: t["speed"] for size, t in found.items()},
                         {8192: 40, 12288: 40, 16384: 20, 20000: 20})
        self.assertEqual(result["best"]["options"]["num_ctx"], 12288)
        self.assertEqual(options_for(16384, None, result, HW), {"num_ctx": 16384, "num_gpu": None, "num_thread": 8})
        self.assertEqual({t["options"]["num_ctx"] for t in self.tune(speed, up_to=0)["trials"]}, {8192})

    def test_only_what_was_chosen_is_varied(self):
        tried = self.tune(lambda o: 10, gpu=False, threads=False, up_to=0)["trials"]
        self.assertEqual([t["options"] for t in tried], [{"num_ctx": 8192}])

    def test_the_plan_is_what_is_done(self):
        model = mock.Mock(size_bytes=10**9, context_length=131072)
        ids = [s.id for s in plan(model, HW, 8192, {"num_ctx": 8192, "num_gpu": 99}, up_to=16384)]
        self.assertEqual(ids, ["own", "auto", "more", "gpu:0", "threads:10", "threads:8", "threads:6",
                               "ctx:12288", "share:12288", "ctx:16384", "share:16384"])
        ids, seen = [s.id for s in plan(model, HW, 8192)], []
        self.tune(lambda o: 10, lambda o: 5 * 10**8, on_step=lambda i, state, detail: seen.append((i, state)))
        self.assertEqual([i for i, state in seen if state != "running"], ids)
        self.assertNotIn("gpu:99", [s.id for s in plan(mock.Mock(size_bytes=10**10, context_length=None), HW, 8192)])

    def test_tests_left_out_and_added(self):
        steps = {}
        out = {"auto", "gpu:0", "threads:6"}
        result = self.tune(lambda o: 30 if o.get("num_thread") == 12 else 10, skip=out, up_to=0,
                           extra=(("num_thread", 12), ("num_gpu", 20)),
                           on_step=lambda i, state, detail: steps.update({i: (state, detail)}))
        self.assertFalse(out & set(steps))
        self.assertEqual(steps["more"], ("skipped", "needs the “Ollama decides” test"))
        self.assertEqual(steps["gpu:20"][1]["options"], {"num_ctx": 8192, "num_gpu": 20})
        self.assertEqual(result["best"]["options"]["num_thread"], 12)

    def test_only_a_thread_count_of_your_own(self):
        """It runs with nothing to build on, and also when the whole model is on the GPU."""
        every = {s.id for s in plan(mock.Mock(size_bytes=10**9, context_length=None), HW, 8192)}
        mine = {"skip": every, "extra": (("num_thread", 12),)}
        self.assertEqual([t["options"] for t in self.tune(lambda o: 10, **mine)["trials"]],
                         [{"num_ctx": 8192, "num_thread": 12}])
        tried = self.tune(lambda o: 10, lambda o: 10**9, extra=mine["extra"])["trials"]
        self.assertEqual([t["options"]["num_thread"] for t in tried if "num_thread" in t["options"]], [12])

    def test_tests_left_out_keep_their_earlier_result(self):
        def trial(speed, **options):
            return {"options": options, "speed": speed, "gpu_percent": 0.0, "error": None, "why": "x"}
        earlier = [trial(20, num_ctx=8192, num_thread=8), trial(50, num_ctx=8192, num_thread=6)]
        result = with_earlier({"trials": [trial(10, num_ctx=8192, num_thread=6)]}, earlier, 8192)
        self.assertEqual([t["speed"] for t in result["trials"]], [10, 20])
        self.assertEqual(result["best"]["options"]["num_thread"], 8)

    def test_settings_for_another_context(self):
        mine = {"num_ctx": 8192, "num_gpu": 99}
        self.assertEqual(options_for(8192, mine, None, HW), {**mine, "num_thread": None})
        self.assertEqual(options_for(24576, mine, None, HW), {"num_ctx": 24576, "num_gpu": None, "num_thread": 8})
        self.assertEqual(options_for(24576, None, None, HW), {"num_ctx": 24576})

    def test_settings_stored_in_the_model_do_not_change_the_test(self):
        with FakeOllama() as fake:
            fake.shown["tiny:1b"] = {"parameters": "num_gpu   99"}
            autotune(fake.host, list_models(fake.host)[0], HW, 8192, up_to=0)
            self.assertEqual({r["options"]["num_gpu"] for r in fake.requests}, {-1, 99, 0} - {0} | (
                {0} if any(r["options"]["num_gpu"] == 0 for r in fake.requests) else set()))

    def test_nothing_works(self):
        def fail(o):
            raise ValueError("out of memory")
        self.assertIsNone(self.tune(fail)["best"])

    def test_stop(self):
        with self.assertRaises(Cancelled):
            self.tune(lambda o: 10, should_stop=lambda: True)
