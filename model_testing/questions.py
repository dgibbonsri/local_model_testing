"""Everything models are asked: the timed prompts, the long input and the smartness questions.

Smartness questions have an id, a category, a prompt, the expected answer (for the report)
and `check`, which takes the response and returns (passed, reason). Model output is never
executed.

Raise TEST_VERSION whenever questions, limits or scoring change, here or in the sanity
check, so old and new scores are not compared with each other.
"""
from __future__ import annotations

import json
import random
import re

# ---- timed prompts ----

PROMPTS = [
    {
        "id": "short",
        "label": "Short factual",
        "system": "You are a precise, concise assistant.",
        "prompt": "In one sentence, what is the capital of France?",
        "max_tokens": 256,  # room for models that think before answering
    },
    {
        "id": "medium",
        "label": "Medium summarization",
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
        "id": "code",
        "label": "Code generation",
        "system": "You are a precise, concise assistant.",
        "prompt": (
            "Write a Python function `is_palindrome(s)` that takes a string and returns "
            "True if it reads the same forwards and backwards, ignoring case and "
            "punctuation. Output only the function, no explanation."
        ),
        "max_tokens": 512,
    },
]

# ---- long input: how fast a model reads about 3,000 tokens, and whether it really did ----

LONG_CONTEXT = 4096  # context this test needs, reply included
LONG_MAX_TOKENS = 200

_PEOPLE = ("Marta", "Joon", "Elif", "Pedro", "Aisha", "Lars", "Noor", "Tomas")
_THINGS = ("pump", "conveyor", "boiler", "forklift", "scanner", "crane", "generator", "mixer")
_DONE = ("inspected", "cleaned", "repaired", "tested", "replaced", "calibrated")
_PLACES = ("the north hall", "building two", "the loading dock", "the workshop", "the cold store")


def log_lines(rng: random.Random, count: int, first: int = 1) -> list[str]:
    """Made-up lines of a maintenance log."""
    return [f"Entry {n}: {rng.choice(_PEOPLE)} {rng.choice(_DONE)} the {rng.choice(_THINGS)} in "
            f"{rng.choice(_PLACES)} and it took {rng.randint(5, 95)} minutes."
            for n in range(first, first + count)]


def build_long_prompt(seed: int | None = None) -> tuple[str, str]:
    """(prompt, code to find). The text differs every time: Ollama reuses text it has just
    read, which would make a second run look instant."""
    rng = random.Random(seed)
    code = str(rng.randint(10000, 99999))
    lines = log_lines(rng, 130)
    # Near the start, because that is what gets dropped when the context is too small.
    lines.insert(6, f"Note: the spare key for the archive opens with code {code}.")
    return ("Read this maintenance log.\n\n" + "\n".join(lines) + "\n\nWhat code opens the archive "
            "with the spare key? Reply with only the code."), code


# ---- smartness ----

TEST_VERSION = 2
MAX_TOKENS = 800
CATEGORIES = {"reasoning": "Reasoning", "coding": "Coding",
              "instructions": "Following instructions", "summarizing": "Summarizing"}

_FINAL = ("\n\nWork it out briefly if you need to, then give the final answer on the last line as "
          "'Answer: ...'.")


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


def pattern(regex: str, expected: str):
    def check(text):
        return _result(re.search(regex, _plain(text), re.S), expected)
    return check


def exactly(expected: str):
    def check(text):
        return _result(text.strip().strip("\"'`.").strip() == expected, f"exactly '{expected}'")
    return check


def _three_words(text):
    return _result(len(text.split()) == 3, "exactly three words")


def _json_only(text):
    body = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        return _result(json.loads(body) == {"name": "Ada", "age": 36}, "the requested JSON only")
    except ValueError:
        return False, "not valid JSON"


def _sorted_list(text):
    lines = [line.strip().lower() for line in text.strip().splitlines() if line.strip()]
    ok = (len(lines) == 5 and len(set(lines)) == 5 and lines == sorted(lines)
          and all(re.fullmatch(r"[^\W\d_][\w '-]*", line) for line in lines))
    return _result(ok, "five plain lines in alphabetical order")


def _capitals(text):
    text = text.strip()
    planets = ("MERCURY", "VENUS", "EARTH", "MARS", "JUPITER", "SATURN", "URANUS", "NEPTUNE")
    return _result(any(text == p + "!" for p in planets), "a planet in capitals ending in '!'")


def _short_summary(text):
    low = text.lower()
    ok = "17" in low and "printer" in low and len(text.split()) <= 25
    return _result(ok, "at most 25 words with the new date and the printer")


def _two_bullets(text):
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    return _result(len(lines) == 2 and all(line.startswith("- ") for line in lines),
                   "exactly two lines starting with '- '")


_NOTES = ("Meeting notes:\nThe product launch was planned for 3 May. It has moved to 17 May because "
          "the label printer broke. Priya will order a new printer by Friday. Tom will tell the "
          "shops about the new date. The budget stays at 4,200 euros.\n\n")


def _test(category, test_id, prompt, expected, check):
    return {"id": test_id, "category": category, "prompt": prompt, "expected": expected,
            "check": check}


SMARTNESS_TESTS = [
    _test("reasoning", "pieces_of_fruit", "I have 2 apples and 3 oranges and cut each one into 4 "
          "pieces. How many pieces do I have?" + _FINAL, "20", number(20)),
    _test("reasoning", "bat_and_ball", "A bat and a ball cost $2.60 together. The bat costs $2.00 "
          "more than the ball. How many cents does the ball cost?" + _FINAL, "30", number(30)),
    _test("reasoning", "train_arrival", "A train leaves at 14:35 and the journey takes 2 hours and "
          "50 minutes. At what time does it arrive?" + _FINAL, "17:25", words("17:25", "5:25")),
    _test("reasoning", "sisters", "Sally is a girl with 3 brothers. Each brother has 2 sisters. "
          "How many sisters does Sally have?" + _FINAL, "1", words("1", "one")),
    _test("reasoning", "height_order", "Ana is taller than Ben. Cara is shorter than Ben. Dan is "
          "taller than Ana. Who is the second tallest?" + _FINAL, "Ana", words("ana")),
    _test("reasoning", "syllogism", "All bloops are razzies. Some razzies are lazzies. Does it "
          "follow that some bloops must be lazzies? Answer yes or no." + _FINAL, "No", words("no")),
    _test("reasoning", "widgets", "5 machines take 5 minutes to make 5 widgets. How many minutes "
          "do 100 machines take to make 100 widgets?" + _FINAL, "5", number(5)),
    _test("reasoning", "price_changes", "A price of 80 euros goes up by 25%, and then the new "
          "price goes down by 20%. What is the final price in euros?" + _FINAL, "80", number(80)),
    _test("reasoning", "weekday", "Today is Wednesday. What day of the week is it 100 days from "
          "now?" + _FINAL, "Friday", words("friday")),

    _test("coding", "python_set", "What does this Python code print?\n\n"
          "print(len({1, 2, 2, 3, 3, 3}))" + _FINAL, "3", number(3)),
    _test("coding", "python_alias", "What does this Python code print?\n\n"
          "x = [1, 2, 3]\ny = x\ny.append(4)\nprint(len(x))" + _FINAL, "4", number(4)),
    _test("coding", "python_sum", "What does this Python code print?\n\n"
          "print(sum(i for i in range(10) if i % 3 == 0))" + _FINAL, "18", number(18)),
    _test("coding", "python_slice", "What does this Python code print?\n\n"
          'print("abcdef"[1:5:2])' + _FINAL, "bd", words("bd", '"bd"', "'bd'")),
    _test("coding", "recursion", "What does this Python code print?\n\ndef f(n):\n"
          "    return 1 if n < 2 else n * f(n - 1)\n\nprint(f(5))" + _FINAL, "120", number(120)),
    _test("coding", "javascript_add", "What does this JavaScript code print?\n\n"
          'console.log(1 + "2");' + _FINAL, "12", number(12)),
    _test("coding", "sql_count", "Write one SQL query that counts the rows in the table orders "
          "whose status column is 'paid'. Output only the query.", "SELECT COUNT(*) ... WHERE ...",
          pattern(r"select\s+count\s*\(.*?\).*?from\s+\W?orders\W?\s+where\s+\W?status\W?\s*=\s*"
                  r"['\"]paid['\"]", "a COUNT query with WHERE status = 'paid'")),
    _test("coding", "binary_search", "What is the worst-case time complexity of binary search on "
          "a sorted array of n items, in big-O notation?" + _FINAL, "O(log n)",
          pattern(r"o\s*\(\s*log(?:\s*2|₂|\{2\}|\^?2)?\s*\(?\s*n", "O(log n)")),

    _test("instructions", "three_words", "Describe the sea in exactly three words. Output only "
          "those words, separated by spaces.", "three words", _three_words),
    _test("instructions", "json_only", "Output only a JSON object with the key name set to the "
          "text Ada and the key age set to the number 36.", '{"name": "Ada", "age": 36}', _json_only),
    _test("instructions", "sorted_fruit", "List five different fruits in alphabetical order, one "
          "per line. No numbers, bullets or other text.", "five sorted lines", _sorted_list),
    _test("instructions", "lower_case", "Reply with the word BANANA in lower case and nothing "
          "else.", "banana", exactly("banana")),
    _test("instructions", "capitals", "Name one planet of our solar system. Reply with only its "
          "name in capital letters followed by an exclamation mark.", "e.g. MARS!", _capitals),
    _test("instructions", "backwards", "Write the word hello backwards. Output only the result.",
          "olleh", exactly("olleh")),

    _test("summarizing", "one_sentence", _NOTES + "Summarize in one sentence of at most 25 words "
          "when the launch is now and why it moved.", "17 May, printer", _short_summary),
    _test("summarizing", "who", _NOTES + "Who will order the new printer? Reply with only the "
          "name.", "Priya", words("priya")),
    _test("summarizing", "not_stated", _NOTES + "Where will the launch take place? If the notes "
          "do not say, reply with only: NOT STATED", "NOT STATED", words("not stated")),
    _test("summarizing", "two_bullets", _NOTES + "List who has to do what, as exactly two lines "
          "that each start with '- '. Output nothing else.", "two bullet lines", _two_bullets),
]
