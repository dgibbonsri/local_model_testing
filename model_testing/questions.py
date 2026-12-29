"""Everything models are asked: the timed prompts, and questions with known answers to compare thinking levels.

A question has an id, a prompt and `check`, which takes the answer and returns (passed, reason). Model output is never
executed.
"""
from __future__ import annotations

import random
import re

# ---- timed prompts ----

PROMPTS = [
    {
        "system": "You are a precise, concise assistant.",
        "prompt": (
            "Summarize the following passage in at most three sentences:\n\n"
            "The city of Aldervale grew rapidly after the railway arrived in 1887. "
            "Factories opened along the tracks, and thousands of workers moved in from "
            "the surrounding farms. The harbor district expanded, and by 1920 the town "
            "was a major hub for grain and steel shipping. Today Aldervale is known for "
            "its clockmakers and its annual lantern festival, but it still struggles with "
            "rising housing costs and an aging network of industrial buildings. "
            "Planners have proposed turning the old rail yards into housing, parks, and "
            "a light-rail station, a plan that residents have debated for years."
        ),
        "max_tokens": 256,
    },
    {
        "system": "You are a precise, concise assistant.",
        "prompt": (
            "Write a Python function `is_palindrome(s)` that takes a string and returns "
            "True if it reads the same forwards and backwards, ignoring case and "
            "punctuation. Output only the function, no explanation."
        ),
        "max_tokens": 512,
    },
]

# ---- filler text, to time reading and to fill a context ----

_PEOPLE = ("Marta", "Joon", "Elif", "Pedro", "Aisha", "Lars", "Noor", "Tomas")
_THINGS = ("pump", "conveyor", "boiler", "forklift", "scanner", "crane", "generator", "mixer")
_DONE = ("inspected", "cleaned", "repaired", "tested", "replaced", "calibrated")
_PLACES = ("the north hall", "building two", "the loading dock", "the workshop", "the cold store")


def log_lines(rng: random.Random, count: int, first: int = 1) -> list[str]:
    """Made-up lines of a maintenance log."""
    return [f"Entry {n}: {rng.choice(_PEOPLE)} {rng.choice(_DONE)} the {rng.choice(_THINGS)} in "
            f"{rng.choice(_PLACES)} and it took {rng.randint(5, 95)} minutes."
            for n in range(first, first + count)]


# ---- questions with known answers ----

_FINAL = ("\n\nWork it out briefly if you need to, then give the final answer on the last line as "
          "'Answer: ...'.")


def answer_of(text: str) -> str:
    """The reply without the thinking some models print before it."""
    if "</think>" in text:
        return text.rsplit("</think>", 1)[1].strip()
    return text.split("<think>", 1)[0].strip()  # still thinking when it was cut off


def _plain(text: str) -> str:
    """Lower case, without Markdown or LaTeX decoration."""
    text = re.sub(r"\\(?:boxed|text|mathbf)\s*\{([^{}]*)\}", r"\1", text)
    return re.sub(r"[*`$_\\]", "", text).strip().lower()


def final_answer(text: str) -> str:
    """What follows the last 'Answer:', or else the last line that says anything."""
    plain = _plain(text)
    after = re.split(r"\banswer\s*(?:is)?\s*:", plain)
    if len(after) > 1 and after[-1].strip():
        return after[-1].strip().splitlines()[0].strip()
    lines = [line.strip() for line in plain.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def _result(ok, expected):
    return bool(ok), "OK" if ok else f"expected {expected}"


def number(expected: float):
    def check(text):
        found = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?",
                                              final_answer(text).replace(",", ""))]
        # "20", "20 pieces" and "8 + 12 = 20" are all fine.
        return _result(found and expected in (found[0], found[-1]), f"{expected:g}")
    return check


def words(*accepted: str):
    """The final answer contains one of these as whole words."""
    def check(text):
        answer = final_answer(text)
        return _result(any(re.search(rf"(?<!\w){re.escape(a)}(?!\w)", answer) for a in accepted),
                       " or ".join(accepted))
    return check


def _test(test_id, prompt, check):
    return {"id": test_id, "prompt": prompt, "check": check}


QUESTIONS = [
    _test("pieces_of_fruit", "I have 2 apples and 3 oranges and cut each one into 4 "
          "pieces. How many pieces do I have?" + _FINAL, number(20)),
    _test("bat_and_ball", "A bat and a ball cost $2.60 together. The bat costs $2.00 "
          "more than the ball. How many cents does the ball cost?" + _FINAL, number(30)),
    _test("train_arrival", "A train leaves at 14:35 and the journey takes 2 hours and "
          "50 minutes. At what time does it arrive?" + _FINAL, words("17:25", "5:25")),
    _test("sisters", "Sally is a girl with 3 brothers. Each brother has 2 sisters. "
          "How many sisters does Sally have?" + _FINAL, words("1", "one")),
    _test("height_order", "Ana is taller than Ben. Cara is shorter than Ben. Dan is "
          "taller than Ana. Who is the second tallest?" + _FINAL, words("ana")),
    _test("syllogism", "All bloops are razzies. Some razzies are lazzies. Does it "
          "follow that some bloops must be lazzies? Answer yes or no." + _FINAL, words("no")),
    _test("widgets", "5 machines take 5 minutes to make 5 widgets. How many minutes "
          "do 100 machines take to make 100 widgets?" + _FINAL, number(5)),
    _test("price_changes", "A price of 80 euros goes up by 25%, and then the new "
          "price goes down by 20%. What is the final price in euros?" + _FINAL, number(80)),
    _test("weekday", "Today is Wednesday. What day of the week is it 100 days from "
          "now?" + _FINAL, words("friday")),
    _test("python_sum", "What does this Python code print?\n\n"
          "print(sum(i for i in range(10) if i % 3 == 0))" + _FINAL, number(18)),
    _test("python_slice", "What does this Python code print?\n\n"
          'print("abcdef"[1:5:2])' + _FINAL, words("bd", '"bd"', "'bd'")),
    _test("recursion", "What does this Python code print?\n\ndef f(n):\n"
          "    return 1 if n < 2 else n * f(n - 1)\n\nprint(f(5))" + _FINAL, number(120)),
]
