import unittest

from model_testing import why
from model_testing.pi_context import Usage
from model_testing.tuning import Hardware, Recommendation

HW = Hardware("GPU", 4 * 2**30, 32 * 2**30, 10, 14)


def trial(speed, gpu=10.0, **options):
    return {"why": "x", "options": options, "speed": speed, "gpu_percent": gpu,
            "error": None if speed else "cudaMalloc failed: out of memory"}


# As auto-tune leaves it for a model that is split between GPU and CPU.
SPLIT = {"options": {"num_ctx": 16384, "num_thread": 10}, "trials": [trial(8.0, num_ctx=8192), trial(7.0, 0.0, num_ctx=8192, num_gpu=0), trial(None, num_ctx=8192, num_gpu=7),
                    trial(16.0, num_ctx=8192, num_thread=10), trial(12.0, num_ctx=8192, num_thread=6),
                    trial(15.8, num_ctx=16384, num_thread=10)]}
BEST = {"num_ctx": 16384, "num_thread": 10}


class Reasons(unittest.TestCase):
    def reasons(self, used, options, measured=None, size=10**10, **more):
        rec = Recommendation(options, "", 15.8 if measured else None, counts=bool(measured))
        return {r.key: r for r in why.reasons(used, rec, measured, HW, size, 262144, **more)}

    def test_measured(self):
        found = self.reasons(BEST, BEST, SPLIT)
        self.assertEqual({r.basis for r in found.values()}, {why.MEASURED})
        self.assertIn("16,384: 15.8 tok/s, as fast as the best, within 3%. Others: 8,192 16.0.", found["num_ctx"].why)
        self.assertIn("costs no speed with short texts", found["num_ctx"].why)
        self.assertEqual(found["num_ctx"].note, "")
        self.assertEqual(found["num_gpu"].why, "Ollama's own choice: 8.0 tok/s, the fastest. "
                                               "Others: CPU only 7.0, 7 layers ran out of memory.")
        self.assertEqual(found["num_thread"].why, "10 threads: 16.0 tok/s, the fastest. Others: 6 threads 12.0, "
                                                  "Ollama's own choice 8.0. That is 100% faster than leaving it to Ollama.")

    def test_only_tests_that_differ_in_one_setting_are_compared(self):
        trials = [trial(10.0, num_ctx=8192, num_thread=4), trial(20.0, num_ctx=16384, num_thread=10)]
        self.assertEqual(why.compared("num_thread", trials[1]["options"], trials), [])
        self.assertIn("not timed", self.reasons(None, trials[1]["options"], {"trials": trials, "options": {}})["num_thread"].why)

    def test_a_faster_value_that_is_not_recommended_is_explained(self):
        trials = [*SPLIT["trials"], trial(9.0, num_ctx=8192, num_gpu=4)]
        text = self.reasons(BEST, BEST, {"trials": trials, "options": {}})["num_gpu"].why
        self.assertIn("slower than the best. Others: 4 layers 9.0", text)
        self.assertIn("not timed together", text)

    def test_context_in_use_that_was_not_timed(self):
        note = self.reasons({"num_ctx": 24576}, BEST, SPLIT)["num_ctx"].note
        self.assertIn("24,576 in use has no usable timing", note)
        self.assertEqual(self.reasons({"num_ctx": 8192}, BEST, SPLIT)["num_ctx"].note, "")

    def test_context_pi_needs(self):
        usage = Usage(12000, 3000)
        self.assertIn("Pi needs 24,576", self.reasons(BEST, BEST, SPLIT, usage=usage, in_pi=True)["num_ctx"].note)
        roomy = self.reasons({}, {"num_ctx": 32768}, usage=usage, in_pi=True)["num_ctx"]
        self.assertIn("Pi needs 24,576", roomy.why)
        self.assertEqual(roomy.note, "")
        self.assertNotIn("Pi", self.reasons(BEST, BEST, SPLIT, usage=usage)["num_ctx"].note)

    def test_more_context_that_pushes_the_model_off_the_gpu(self):
        found = self.reasons({}, {"num_ctx": 16384}, {"options": {}, "trials": [
            trial(28.0, 100.0, num_ctx=16384), trial(14.0, 59.0, num_ctx=32768)]})
        self.assertIn("At 32,768 only 59% of the model was on the GPU, instead of 100%.", found["num_ctx"].why)
        self.assertIn("hardly anything", found["num_thread"].why)

    def test_estimates(self):
        found = self.reasons({}, {"num_ctx": 8192, "num_thread": 8})
        self.assertEqual({r.basis for r in found.values()}, {why.ESTIMATE})
        self.assertIn("Too big to fit whole (10.0 GB model, 4 GB GPU)", found["num_gpu"].why)
        self.assertIn("minus two", found["num_thread"].why)
        self.assertIn("should fit", self.reasons({}, {"num_ctx": 8192, "num_gpu": 99}, size=2 * 10**9)["num_gpu"].why)
        self.assertIn("ran out", self.reasons({}, {"num_ctx": 8192, "num_gpu": 0}, size=2 * 10**9)["num_gpu"].why)

    def test_speeds_become_the_time_of_a_turn(self):
        trials = [{**t, "read_speed": 200.0} for t in SPLIT["trials"]]
        text = self.reasons(BEST, BEST, {"trials": trials, "options": BEST}, use="pi")["num_thread"].why
        self.assertIn("10 threads: 35.0 s a turn, the fastest. Others: 6 threads 43.3 s", text)
        self.assertIn("71% faster", text)

    def test_tuned_for_another_context(self):
        rec = Recommendation({"num_ctx": 24576, "num_thread": 10}, "", counts=True)
        found = {r.key: r for r in why.reasons({"num_ctx": 24576}, rec, {**SPLIT, "options": BEST}, HW, 10**10, use="pi",
                                               usage=Usage(12000, 3000), in_pi=True)}
        self.assertEqual({r.basis for r in found.values()}, {why.ESTIMATE})
        self.assertIn("What it has now, enough for coding with Pi.", found["num_ctx"].why)
        self.assertIn("not tried this size", found["num_ctx"].why)
        self.assertIn("another context size", found["num_thread"].why)

    def test_an_outdated_measurement_does_not_count(self):
        rec = Recommendation(BEST, "")  # no speed: tuning.recommend_all did not use the measurement
        self.assertEqual({r.basis for r in why.reasons({}, rec, SPLIT, HW)}, {why.ESTIMATE})

    def test_no_recommendation(self):
        found = self.reasons({"num_ctx": 8192}, {})
        self.assertEqual({(r.best, r.basis, r.why) for r in found.values()}, {("", "", "")})
        self.assertEqual([r.use for r in found.values()], ["8,192", "Ollama decides", "Ollama decides"])


class Given(unittest.TestCase):
    def test_settings_that_came_with_the_model(self):
        found = why.given({"parameters": 'temperature   0.7\nstop    "<|im_end|>"\nnum_ctx   8192\ntop_k    20'})
        self.assertEqual([(r.key, r.use, r.basis) for r in found], [("temperature", "0.7", why.GIVEN), ("top_k", "20", why.GIVEN)])
        self.assertEqual(why.given(None), [])


class Tests(unittest.TestCase):
    def test_rows(self):
        rows = why.tests(SPLIT, {"num_ctx": 8192}, BEST)
        self.assertEqual((rows[0]["settings"], rows[0]["speed"]), ("ctx=8192 threads=10", 16.0))
        self.assertEqual([r["note"] for r in rows if r["note"]], ["recommended", "in use", "ran out of memory"])
        self.assertEqual(why.tests(None, None, {}), [])
