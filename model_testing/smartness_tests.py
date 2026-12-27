"""Predefined smartness test suite for model evaluation.

Each test is a dict with:
- id: unique identifier
- prompt: prompt to send to the model
- expected: substring expected to appear in the model output (case‑insensitive)
- check: optional function taking the response string and returning (bool, reason)

The default check simply looks for the expected substring.
"""

from __future__ import annotations

from typing import Callable, List, Tuple

Test = dict[str, str | Callable[[str], Tuple[bool, str]]]


def simple_substring_check(expected: str) -> Callable[[str], Tuple[bool, str]]:
    def checker(response: str) -> Tuple[bool, str]:
        if expected.lower() in response.lower():
            return True, "OK"
        return False, f"expected '{expected}' not found"
    return checker

# Define tests
SMARTNESS_TESTS: List[Test] = [
    {
        "id": "fact_capital_france",
        "prompt": "What is the capital of France?",
        "expected": "Paris",
        "check": simple_substring_check("Paris"),
    },
    {
        "id": "fact_capital_canada",
        "prompt": "What is the capital of Canada?",
        "expected": "Ottawa",
        "check": simple_substring_check("Ottawa"),
    },
    {
        "id": "reasoning_addition",
        "prompt": "If I have 2 apples and 3 oranges and each is cut into 4 pieces, how many pieces do I have?",
        "expected": "20",
        "check": simple_substring_check("20"),
    },
]

if __name__ == "__main__":
    for t in SMARTNESS_TESTS:
        print(t["id"], t["prompt"], t["expected"])
