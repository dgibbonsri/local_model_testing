import json
import os
import tempfile
import unittest
from unittest import mock

from model_testing.ollama_client import Cancelled, list_models, OllamaError, used_by_others
from model_testing import tuning
from model_testing.tuning import (
    autotune, clean, describe, detect_hardware, fit_note, Hardware, load_measured, measurement, recommend, recommend_all,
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
                return recommend_all([("m", size, None)], hw, measured, {"m": failed})["m"]

            failed = []

            def fail(when, options):
                failed.append({"when": when, "options": options, "error": "out of memory"})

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

    def test_recommendation_has_the_context_that_is_needed(self):
        def trial(speed, read, **options):
            return {"why": "x", "options": options, "speed": speed, "read_speed": read, "gpu_percent": 9.0, "error": None}
        trials = [trial(20, 100, num_ctx=8192, num_thread=8), trial(18, 400, num_ctx=8192, num_thread=10),
                  trial(9, 90, num_ctx=32768, num_thread=8)]
        m = measurement({"best": trials[0], "trials": trials, "use": "chat"}, 10**10, HW)
        with tempfile.TemporaryDirectory() as out:
            def ask(need, use, measured={"m": m}, size=10**10):
                return recommend_all([("m", size, 262144)], HW, measured, needs={"m": (need, use)})["m"]
            self.assertEqual(ask(8192, "pi").options["num_thread"], 10)
            self.assertEqual(ask(32768, "long").options, {"num_ctx": 32768, "num_thread": 8})
            self.assertIsNone(ask(24576, "pi").speed)  # 32,768 was timed, but was much slower than 8,192
            free = {**m, "trials": [trial(20, 400, num_ctx=8192, num_thread=8), trial(20, 400, num_ctx=32768, num_thread=8)]}
            self.assertEqual(ask(24576, "pi", {"m": free}).options["num_ctx"], 32768)
            more = ask(65536, "pi")
            self.assertEqual((more.options, more.speed, more.counts), ({"num_ctx": 65536, "num_thread": 8}, None, True))
            self.assertIn("Not tuned yet for the 65,536", more.reason)
            self.assertEqual(ask(24576, "pi", {}).options, {"num_ctx": 24576, "num_thread": 8})
            self.assertEqual(ask(24576, "pi", {}, 2 * 10**9).options, {"num_ctx": 24576, "num_gpu": 99})
            self.assertNotIn("num_gpu", ask(24576, "pi", {}, 3300 * 10**6).options)  # fits at 8K, not at 24K

    def test_running_out_with_more_context_than_needed(self):
        def ask(size):
            failed = {"m": [{"when": "20261228T120000Z", "options": {"num_ctx": size}, "error": "out of memory"}]}
            return recommend_all([("m", 10**10, 262144)], HW, {}, failed, needs={"m": (16384, "chat")})["m"].options
        self.assertEqual(ask(16384)["num_gpu"], 0)
        self.assertNotIn("num_gpu", ask(131072))  # Ollama may manage the needed size

    def test_hardware_of_this_computer(self):
        self.assertGreater(detect_hardware().fast_cores, 0)

    def test_fit_note(self):
        self.assertFalse(fit_note(10**11, HW)[0])
        self.assertIn("fast", fit_note(2 * 10**9, HW)[1])
        self.assertTrue(fit_note(10**11, Hardware())[0])  # unknown memory: don't block

    def test_hints(self):
        shown = {"model_info": {"x.block_count": 30}, "serving_context_length": 8192}
        hw = Hardware("GPU", 4 * 2**30, 32 * 2**30, 10, 14)
        found = hints(shown, hw, 262144)
        self.assertIn("Blank = stays 8,192", found["num_ctx"])
        self.assertIn("Up to 262,144", found["num_ctx"])
        self.assertIn("30 layers.", found["num_gpu"])
        self.assertIn("10 main cores, 14 threads in all; try 6 to 10", found["num_thread"])
        remote = hints(None, None)
        self.assertNotIn("layers", remote["num_gpu"])
        self.assertNotIn("cores", remote["num_thread"])

    def test_clean(self):
        self.assertEqual(clean({"num_ctx": " 4096 ", "num_gpu": "", "junk": 1}), {"num_ctx": 4096})
        for bad in ("abc", "1", "1.5"):
            with self.assertRaises(ValueError):
                clean({"num_ctx": bad})
        self.assertEqual(describe({}), "default")
        self.assertEqual(describe({"num_ctx": 8192, "num_gpu": 0, "num_thread": None}), "ctx=8192 gpu=0")


class AutoTune(unittest.TestCase):
    def tune(self, speed, vram=lambda o: 0, current=None, reads=None, tokens=None, **kw):
        with FakeOllama(speed, vram) as fake:
            fake.reads, fake.tokens = reads or fake.reads, tokens or fake.tokens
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
        self.assertEqual(ids, ["own", "auto", "more", "gpu:0", "threads:10", "threads:8", "threads:6", "both",
                               "ctx:12288", "share:12288", "ctx:16384", "share:16384",
                               "again:1", "again:2", "full:1", "full:2"])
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

    def test_earlier_results_that_need_more_than_what_failed_now_do_not_count(self):
        def trial(speed, error=None, **options):
            return {"options": options, "speed": speed, "gpu_percent": 100.0, "error": error, "why": "x"}
        earlier = [trial(30, num_ctx=32768, num_gpu=99), trial(10, num_ctx=16384, num_gpu=20)]
        failed = trial(None, "with a full context: out of memory", num_ctx=16384, num_gpu=99)
        result = with_earlier({"trials": [failed]}, earlier, 16384)
        self.assertEqual(result["best"]["options"]["num_gpu"], 20)
        self.assertEqual(earlier[0]["speed"], 30)  # the saved results are not changed by this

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

    def test_the_use_decides_whether_reading_or_writing_counts(self):
        def speed(o):
            return 20 if o.get("num_thread") == 8 else 18 if o.get("num_thread") == 10 else 10
        def reads(o):
            return 400 if o.get("num_thread") == 10 else 100
        best = {use: self.tune(speed, reads=reads, use=use, up_to=0)["best"]["options"]["num_thread"]
                for use in ("chat", "pi", "long")}
        self.assertEqual(best, {"chat": 10, "pi": 10, "long": 10})  # 23 s against 25 s even for a chat
        self.assertEqual(self.tune(speed, reads=lambda o: 1000, use="pi", up_to=0)["best"]["options"]["num_thread"], 8)
        self.assertEqual(self.tune(speed, reads=reads, up_to=0)["best"]["options"]["num_thread"], 8)  # writing only

    def test_more_layers_are_tried_with_the_best_threads(self):
        def speed(o):
            return 10 + (1 if o.get("num_gpu", 0) > 0 else 0) + (6 if o.get("num_thread") == 10 else 0)
        mine = {"num_ctx": 8192, "num_thread": 8}  # faster than the test with more layers, so threads build on it
        result = self.tune(lambda o: speed(o) + (3 if o.get("num_thread") == 8 else 0), lambda o: 10**8, current=mine, up_to=0)
        best = result["best"]["options"]
        self.assertEqual((best["num_thread"], best.get("num_gpu", 0) > 0), (10, True))

    def test_close_results_are_tested_again(self):
        seen, calls = {}, []
        def speed(o):
            if o.get("num_thread") == 8:
                calls.append(1)
                return 21 if len(calls) <= 5 else 11  # lucky at first
            return 20 if o.get("num_thread") == 10 else 5
        result = self.tune(speed, up_to=0, on_step=lambda i, state, detail: seen.update({i: (state, detail)}))
        self.assertEqual((seen["again:1"][0], seen["again:2"][0]), ("done", "done"))
        self.assertEqual(result["best"]["options"]["num_thread"], 10)
        self.assertEqual({t["options"].get("num_thread"): t["runs"] for t in result["trials"]}, {None: 1, 10: 2, 8: 2, 6: 1})
        self.tune(lambda o: 20 if o.get("num_thread") == 10 else 5, up_to=0,
                  on_step=lambda i, state, detail: seen.update({i: (state, detail)}))
        self.assertEqual(seen["again:1"], ("skipped", "no other comes close"))

    def test_settings_that_fail_with_a_full_context_are_dropped(self):
        seen = {}
        def tokens(prompt):
            return max(1, len(prompt) // 4)
        def speed(o):
            if o["num_predict"] in (300, 1000) and o.get("num_gpu") == 99:
                raise ValueError("out of memory")
            return 40 if o.get("num_gpu") == 99 else 20
        result = self.tune(speed, lambda o: 10**8 if o.get("num_gpu") else 0, tokens=tokens, up_to=0,
                           on_step=lambda i, state, detail: seen.update({i: (state, detail)}))
        self.assertNotIn("num_gpu", result["best"]["options"])
        self.assertIn("with a full context", next(t for t in result["trials"] if t["options"].get("num_gpu") == 99)["error"])
        self.assertIn("Out of memory", seen["full:1"][1]["status"])
        self.assertEqual((seen["full:2"][0], len(result["full"])), ("done", 2))
        self.assertIsNone(result["full"][1]["error"])

    def test_stops_when_another_program_uses_ollama(self):
        idle = {"tiny:1b": {"context_length": 8192, "expires": "1"}, "chat:7b": {"context_length": 4096, "expires": "1"}}
        for after, busy in ((idle, False), ({}, False), ({"chat:7b": idle["chat:7b"]}, True),
                            ({**idle, "tiny:1b": {"context_length": 24576, "expires": "2"}}, True),
                            ({**idle, "chat:7b": {"context_length": 4096, "expires": "2"}}, True)):
            self.assertEqual(used_by_others("tiny:1b", 8192, idle, after), busy)
        with FakeOllama() as fake:
            model = list_models(fake.host)[0]
            with mock.patch("model_testing.tuning.loaded_models", side_effect=[{}, {"chat:7b": idle["chat:7b"]}]):
                with self.assertRaisesRegex(OllamaError, "Another program used Ollama"):
                    autotune(fake.host, model, HW, 8192)

    def test_nothing_works(self):
        def fail(o):
            raise ValueError("out of memory")
        self.assertIsNone(self.tune(fail)["best"])

    def test_stop(self):
        with self.assertRaises(Cancelled):
            self.tune(lambda o: 10, should_stop=lambda: True)
