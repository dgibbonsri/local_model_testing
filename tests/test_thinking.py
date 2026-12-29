import json
import os
import tempfile
import unittest

from model_testing import pi, thinking
from model_testing.ollama_client import list_models
from tests.fake_ollama import FakeOllama
from tests.test_pi import PiCase, model

HOST = "http://localhost:11434"


def row(level, right, seconds, asked=12):
    return {"level": level, "right": right, "asked": asked, "seconds": seconds, "tokens": 100, "cut": 0, "wrong": []}


class Levels(unittest.TestCase):
    def test_only_a_real_choice_counts(self):
        for about, want in (({"values": [False, True], "default": True}, [False, True]), ({"values": [False]}, []),
                            ({"values": ["low", "high"]}, ["low", "high"]), (None, []), ({}, []), ("x", [])):
            self.assertEqual(thinking.levels({"thinking": about}), want)
        self.assertEqual(thinking.levels(None), [])

    def test_advice(self):
        values = [False, True]
        self.assertEqual(thinking.advise([], "chat"), (None, "", False))
        self.assertEqual(thinking.advise(values, "chat")[0::2], (False, False))
        self.assertEqual(thinking.advise(values, "best")[0::2], (True, False))
        close = {"levels": [row(False, 11, 60), row(True, 12, 600)]}
        self.assertEqual(thinking.advise(values, "chat", close)[0::2], (False, True))  # one more right can be chance
        self.assertEqual(thinking.advise(values, "best", close)[0], True)
        far = {"levels": [row(False, 7, 60), row(True, 12, 600)]}
        self.assertEqual(thinking.advise(values, "pi", far)[0], True)
        self.assertIn("5 s an answer", thinking.advise(values, "pi", far)[1])

    def test_compare_asks_each_level_and_is_saved(self):
        with FakeOllama(reply=lambda prompt: "Answer: 20") as fake:
            tiny = list_models(fake.host)[0]
            result = thinking.compare(fake.host, tiny, {"num_ctx": 8192}, [False, True])
        self.assertEqual([r["level"] for r in result["levels"]], [False, True])
        self.assertEqual({r["asked"] for r in result["levels"]}, {len(thinking.QUESTIONS)})
        self.assertEqual(result["levels"][0]["right"], 1)
        self.assertEqual([r["think"] for r in fake.requests], [v for v in (False, True) for _ in thinking.QUESTIONS])
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "t.json")
            thinking.save(path, {tiny.name: result})
            self.assertEqual(thinking.find(thinking.load(path), tiny), result)


class InPi(PiCase):
    def read(self, name):
        with open(os.path.join(pi.agent_dir(), name), encoding="utf-8") as f:
            return json.load(f)

    def test_off_is_told_to_ollama(self):
        pi.add_models(HOST, [model("a:1b")], {"a:1b": 8192})
        self.assertEqual(pi.thinking_level(HOST, "a:1b"), ("", False))
        pi.set_thinking(HOST, "a:1b", "off")
        self.assertEqual(pi.thinking_level(HOST, "a:1b"), ("off", True))
        entry, = self.read("models.json")["providers"]["ollama"]["models"]
        self.assertEqual((entry["thinkingLevelMap"], entry["contextWindow"]), ({"off": "none"}, 8192))
        pi.set_thinking(HOST, "a:1b", "max")
        self.assertEqual(pi.ollama_models(HOST)[1]["a:1b"]["thinkingLevelMap"], {"off": "none", "max": "max"})
        pi.set_thinking(HOST, "a:1b", "")
        self.assertEqual(pi.thinking_level(HOST, "a:1b"), ("", True))
        self.assertNotIn("modelThinkingLevels", self.read("settings.json"))
        with self.assertRaises(pi.PiError):
            pi.set_thinking(HOST, "b:1b", "off")

    def test_names(self):
        self.assertEqual([pi.level_name(v) for v in (False, True, "low", "max", "odd")], ["off", "medium", "low", "max", None])


if __name__ == "__main__":
    unittest.main()
