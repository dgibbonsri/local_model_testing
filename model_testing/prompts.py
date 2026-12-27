"""Fixed prompt suite."""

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
