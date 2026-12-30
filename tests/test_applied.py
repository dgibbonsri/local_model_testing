import copy
import os
from unittest import mock

from model_testing import applied, pi, pi_context
from model_testing.full_context import stored_settings
from model_testing.ollama_client import show_model
from tests.fake_ollama import FakeOllama
from tests.test_pi import PiCase, model

TINY = model("tiny:1b", context=32768)


class Apply(PiCase):
    def setUp(self):
        super().setUp()
        fake = FakeOllama()
        self.ollama = fake.__enter__()
        self.addCleanup(fake.__exit__)
        self.host, self.kept = fake.host, []
        fake.shown["tiny:1b"] = {"renderer": "large", "parameters": "top_k   20\nnum_thread   8", "serving_context_length": 24576}

    def used(self, name="tiny:1b"):
        return stored_settings(show_model(self.host, name))

    def keep(self, change):
        self.kept = [c for c in self.kept if c is not change] + [change]

    def apply(self, options, in_pi=(), **more):
        return applied.apply(self.host, [(TINY, options)], pi_context.Usage(3000, 3000), in_pi, self.keep, **more)

    def last(self, name="tiny:1b"):
        return applied.last(self.kept, self.host, name, self.used(name))

    def test_apply_and_undo_in_ollama(self):
        change, = self.apply({"num_ctx": 8192, "num_gpu": 99})
        self.assertEqual(self.used(), {"num_ctx": 8192, "num_gpu": 99})  # Ollama decides the threads now
        self.assertEqual(self.last(), change)
        self.assertIsNone(change["pi"])
        applied.undo(change)
        self.assertEqual(self.used(), {"num_ctx": 24576, "num_thread": 8})
        self.assertIn("top_k", show_model(self.host, "tiny:1b")["parameters"])

    def test_draft_tokens_stay_unless_they_are_changed(self):
        self.ollama.shown["tiny:1b"]["parameters"] += "\ndraft_num_predict   3"
        self.apply({"num_ctx": 8192})
        self.assertEqual(self.used(), {"num_ctx": 8192, "draft_num_predict": 3})
        older = {**self.last(), "after": {**self.last()["after"], "draft_num_predict": None},
                 "before": {**self.last()["before"], "draft_num_predict": None}}  # as saved by older versions
        self.assertEqual(applied.last([older], self.host, "tiny:1b", self.used()), older)
        applied.undo(older)
        self.assertEqual(self.used(), {"num_ctx": 24576, "num_thread": 8, "draft_num_predict": 3})
        change, = self.apply({"num_ctx": 8192, "draft_num_predict": 0})
        self.assertEqual(self.used()["draft_num_predict"], 0)
        applied.undo(change)
        self.assertEqual(self.used()["draft_num_predict"], 3)

    def test_undo_goes_back_step_by_step(self):
        self.apply({"num_ctx": 8192})
        self.apply({"num_ctx": 4096})
        for size in (8192, 24576):
            change = self.last()
            applied.undo(change)
            self.kept.remove(change)
            self.assertEqual(self.used()["num_ctx"], size)
        self.assertIsNone(self.last())

    def test_blank_context_stays_and_a_too_big_one_is_cut(self):
        self.apply({"num_thread": 4})
        self.assertEqual(self.used(), {"num_ctx": 24576, "num_thread": 4})
        self.apply({"num_ctx": 999999})
        self.assertEqual(self.used(), {"num_ctx": 32768})
        self.apply({"num_ctx": 8192, "draft_num_predict": 4})  # this model can't guess ahead
        self.assertEqual(self.used(), {"num_ctx": 8192})

    def test_nothing_to_change(self):
        self.assertEqual(self.apply({"num_ctx": 24576, "num_thread": 8}), [])
        self.assertEqual(self.kept, [])

    def test_no_undo_after_another_change(self):
        change, = self.apply({"num_ctx": 8192})
        self.ollama.shown["tiny:1b"] = {"serving_context_length": 16384}
        self.assertIsNone(self.last())
        with self.assertRaisesRegex(pi.PiError, "nothing was undone"):
            applied.undo(change)
        self.assertEqual(self.used(), {"num_ctx": 16384})

    def test_pi_follows_and_goes_back(self):
        pi.add_models(self.host, [TINY], {"tiny:1b": 24576})
        self.write("settings.json", {"theme": "x", "compaction": {"modelOverrides": {"other/m": {"reserveTokens": 1}}}})
        models, settings = self.read("models.json"), self.read("settings.json")
        change, = self.apply({"num_ctx": 8192}, {"tiny:1b"})
        self.assertEqual(pi.context_state(self.host, "tiny:1b")["contextWindow"], 8192)
        self.assertIn("ollama/tiny:1b", self.read("settings.json")["compaction"]["modelOverrides"])
        applied.undo(change)
        self.assertEqual((self.read("models.json"), self.read("settings.json")), (models, settings))

    def test_undo_leaves_what_was_changed_in_pi_since(self):
        pi.add_models(self.host, [TINY], {"tiny:1b": 24576})
        change, = self.apply({"num_ctx": 8192}, {"tiny:1b"})
        pi.add_models(self.host, [TINY], {"tiny:1b": 4096})
        applied.undo(change)
        self.assertEqual(self.used()["num_ctx"], 24576)
        self.assertEqual(pi.context_state(self.host, "tiny:1b")["contextWindow"], 4096)

    def test_model_added_to_pi_stays_there_with_ollamas_context(self):
        change, = self.apply({"num_ctx": 8192}, {"tiny:1b"})
        self.assertIsNone(change["pi"]["before"])
        applied.undo(change)
        self.assertEqual(pi.context_state(self.host, "tiny:1b")["contextWindow"], 24576)

    def test_problem_in_pi_can_still_be_undone(self):
        self.write("models.json", "{ // comment\n}")
        with self.assertRaisesRegex(pi.PiError, "Ollama has the new settings of tiny:1b, but Pi"):
            self.apply({"num_ctx": 8192}, {"tiny:1b"})
        applied.undo(self.last())
        self.assertEqual(self.used()["num_ctx"], 24576)

    def test_undo_that_fails_can_be_done_again(self):
        pi.add_models(self.host, [TINY], {"tiny:1b": 24576})
        self.apply({"num_ctx": 8192}, {"tiny:1b"})

        def in_pi():
            return pi.context_state(self.host, "tiny:1b")["contextWindow"]
        good = self.read("models.json")
        self.write("models.json", "{ // comment\n}")
        with self.assertRaises(pi.PiError):
            applied.undo(self.last())
        self.assertEqual(self.used()["num_ctx"], 8192)
        self.write("models.json", good)
        self.ollama.break_create = True
        with self.assertRaisesRegex(pi.PiError, "could not be put back"):
            applied.undo(self.last())
        self.assertEqual((self.used()["num_ctx"], in_pi()), (8192, 8192))
        self.ollama.break_create = False
        applied.undo(self.last())
        self.assertEqual((self.used()["num_ctx"], in_pi()), (24576, 24576))

    def test_problem_in_ollama_changes_nothing(self):
        self.ollama.break_create = True
        before = copy.deepcopy(self.ollama.shown)
        with self.assertRaisesRegex(pi.PiError, "were not changed"):
            self.apply({"num_ctx": 8192})
        self.assertEqual((self.kept, self.ollama.shown), ([], before))

    def test_stop_before_the_next_model(self):
        with self.assertRaises(pi.PiStopped):
            self.apply({"num_ctx": 8192}, stopped=lambda: True)
        self.assertEqual(self.kept, [])

    def test_history_is_saved(self):
        path = os.path.join(self.dir, "applied.json")
        self.assertEqual(applied.load(path), [])
        self.apply({"num_ctx": 8192}, {"tiny:1b"})
        applied.save(path, [*self.kept, {"model": "broken"}])
        self.assertEqual(applied.load(path), self.kept)
        with mock.patch.object(applied, "KEEP", 1):
            applied.save(path, [*self.kept, {**self.kept[0], "model": "newer"}])  # drops the oldest
        self.assertEqual([c["model"] for c in applied.load(path)], ["newer"])

    def test_room_in_pi(self):
        usage = pi_context.Usage(12000, 3000)
        self.assertEqual(applied.room_in_pi(8192, usage)[1], "Too small for your Pi")
        self.assertEqual(applied.room_in_pi(16384, usage), (4384, "Only 4,384 left for the chat in Pi"))
        self.assertEqual(applied.room_in_pi(24576, usage), (12576, ""))
        self.assertEqual(applied.room_in_pi(8192, None), (None, ""))
