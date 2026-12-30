import unittest

from model_testing import guided, pi_context
from model_testing.ollama_client import Cancelled, OllamaError, list_models
from model_testing.tuning import Hardware
from tests.fake_ollama import FakeOllama


def hardware():
    return Hardware("GPU", 4 * 2**30, 32 * 2**30, 10, 14, "CPU", 12)


class Choices(unittest.TestCase):
    def test_models_that_suit_the_use_come_first(self):
        for use in guided.FITS:
            with self.subTest(use):
                found = guided.choices(use, hardware(), [], 24576)
                self.assertTrue(found and found[0].suits)
                self.assertFalse(any(c.installed for c in found))

    def test_pi_gets_only_models_with_tools(self):
        with_tools = {p.name for p in guided.catalog.MODELS if "tools" in p.can_do}
        self.assertLessEqual({c.name for c in guided.choices("pi", hardware(), [], 24576)}, with_tools)

    def test_hidden_countries_and_short_contexts_are_left_out(self):
        chinese = {p.name for p in guided.catalog.MODELS if "China" in p.countries}
        self.assertFalse(chinese & {c.name for c in guided.choices("chat", hardware(), [], 8192, True)})
        self.assertEqual(guided.choices("chat", hardware(), [], 10**9), [])

    def test_a_context_that_is_just_enough_counts(self):
        self.assertEqual([guided._tokens(t) for t in ("16K", "1M", "")], [16384, 1048576, 0])

    def test_installed_models_are_offered_too(self):
        with FakeOllama() as fake:
            found = guided.choices("chat", hardware(), list_models(fake.host), 8192)
        self.assertEqual([c.name for c in found if c.installed], ["tiny:1b", "other:2b"])


class Steps(unittest.TestCase):
    def choice(self, installed=False, requires=""):
        return guided.Choice("a:1b", 2.0, "Chat", "Fast", installed, True, requires)

    def pending(self, *args, **kwargs):
        return [s.key for s in guided.steps(*args, **kwargs) if not s.done]

    def test_only_what_is_missing_has_to_be_done(self):
        both = {"ollama": "0.40.0", "pi": "1.0"}
        for args, want in (
                ((self.choice(), "pi", {}, "", True), ["ollama", "pi", "model", "tune", "apply"]),
                ((self.choice(), "chat", {}, "", True), ["ollama", "model", "tune", "apply"]),
                ((self.choice(), "chat", both, "0.40.0", False), ["model", "apply"]),
                ((self.choice(True), "pi", both, "0.40.0", True), ["tune", "apply"]),
                ((self.choice(True), "pi", both, "0.40.0", True, "8 threads"), ["apply"]),
                ((self.choice(True, "0.41"), "chat", both, "0.40.0", False), ["ollama", "apply"])):
            with self.subTest(want):
                self.assertEqual(self.pending(*args), want)

    def run_steps(self, stopped=lambda: False, **actions):
        seen = []
        todo = [guided.Step("ollama", "", "", True), guided.Step("model", "", ""), guided.Step("apply", "", "")]
        ok = guided.run(todo, actions, lambda *step: seen.append(step), stopped)
        return ok, seen

    def test_steps_run_in_order_and_done_ones_are_skipped(self):
        ok, seen = self.run_steps(model=lambda: "Installed", apply=lambda: "8K")
        self.assertTrue(ok)
        self.assertEqual(seen, [("model", "running", ""), ("model", "done", "Installed"),
                                ("apply", "running", ""), ("apply", "done", "8K")])

    def test_a_problem_or_stop_ends_it(self):
        def fail(error):
            def action():
                raise error
            return action
        for error, state, text in ((OllamaError("no such model"), "failed", "no such model"), (Cancelled(), "stopped", "Stopped")):
            ok, seen = self.run_steps(model=fail(error), apply=lambda: self.fail("went on"))
            self.assertEqual((ok, seen[-1]), (False, ("model", state, text)))
        self.assertEqual(self.run_steps(stopped=lambda: True), (False, [("model", "stopped", "Not done")]))

    def test_disk_space(self):
        self.assertEqual(guided.no_room(5, 10e9), "")
        self.assertEqual(guided.no_room(5, None), "")
        self.assertIn("6.0 GB is free", guided.no_room(5, 6e9))


class WhyThisMuch(unittest.TestCase):
    def test_the_needed_context_is_explained(self):
        usage = pi_context.Usage(14000, 14000)
        text, small = pi_context.explain("pi", usage, 24576)
        self.assertIn("14,000 tokens before you type", text)
        self.assertFalse(small)
        self.assertTrue(pi_context.explain("pi", usage, 16384)[1])
        self.assertIn("guess", pi_context.explain("pi", None, 16384)[0])
        self.assertIn("takes more memory", pi_context.explain("chat", None, 32768)[0])


if __name__ == "__main__":
    unittest.main()
