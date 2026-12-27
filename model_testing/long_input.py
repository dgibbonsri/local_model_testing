"""Long-input test: how fast a model reads about 3,000 tokens, and whether it really did."""
from __future__ import annotations

import random

TOKENS_NEEDED = 4096  # context this test needs, reply included
MAX_TOKENS = 200

_PEOPLE = ("Marta", "Joon", "Elif", "Pedro", "Aisha", "Lars", "Noor", "Tomas")
_THINGS = ("pump", "conveyor", "boiler", "forklift", "scanner", "crane", "generator", "mixer")
_DONE = ("inspected", "cleaned", "repaired", "tested", "replaced", "calibrated")
_PLACES = ("the north hall", "building two", "the loading dock", "the workshop", "the cold store")


def build_prompt(seed: int | None = None) -> tuple[str, str]:
    """(prompt, code to find). The text differs every time: Ollama reuses text it has just
    read, which would make a second run look instant."""
    rng = random.Random(seed)
    code = str(rng.randint(10000, 99999))
    lines = [f"Entry {n}: {rng.choice(_PEOPLE)} {rng.choice(_DONE)} the {rng.choice(_THINGS)} in "
             f"{rng.choice(_PLACES)} and it took {rng.randint(5, 95)} minutes."
             for n in range(1, 131)]
    # Near the start, because that is what gets dropped when the context is too small.
    lines.insert(6, f"Note: the spare key for the archive opens with code {code}.")
    return ("Read this maintenance log.\n\n" + "\n".join(lines) + "\n\nWhat code opens the archive "
            "with the spare key? Reply with only the code."), code
