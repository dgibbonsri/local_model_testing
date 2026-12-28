"""Who made a model, and the country that developer is based in.

Ollama does not report this, so it is matched on the model name. Community
fine-tunes are attributed to the developer of the original model.
"""
from __future__ import annotations

import re

_DEVELOPERS = [
    ("Alibaba (Qwen)", "China", "qwen qwq codeqwen"),
    ("DeepSeek", "China", "deepseek"),
    ("Zhipu AI / Z.ai", "China", "glm chatglm codegeex"),
    ("Moonshot AI", "China", "kimi"),
    ("MiniMax", "China", "minimax"),
    ("Xiaomi", "China", "mimo"),
    ("01.AI", "China", "yi"),
    ("OpenBMB", "China", "minicpm"),
    ("Shanghai AI Lab", "China", "internlm"),
    ("OpenAI", "USA", "gpt-oss gptoss"),
    ("Google", "USA", "gemma codegemma shieldgemma embeddinggemma functiongemma medgemma translategemma"),
    ("Meta", "USA", "llama codellama muse"),
    ("Microsoft", "USA", "phi"),
    ("IBM", "USA", "granite"),
    ("NVIDIA", "USA", "nemotron"),
    ("Thinking Machines Lab", "USA", "inkling"),
    ("Liquid AI", "USA", "lfm"),
    ("Prism ML", "USA", "bonsai"),
    ("Allen Institute for AI", "USA", "olmo"),
    ("Mistral AI", "France", "mistral mixtral ministral magistral codestral devstral mathstral"),
    ("Cohere", "Canada", "command-r command-a command aya"),
    ("Technology Innovation Institute", "United Arab Emirates", "falcon"),
    ("LG AI Research", "South Korea", "exaone"),
    ("Upstage", "South Korea", "solar"),
]
_PREFIXES = [(re.compile(re.escape(p) + r"(?![a-z])"), dev, country)
             for dev, country, prefixes in _DEVELOPERS for p in prefixes.split()]


# Models that one company made from another's: name prefix -> (original, its country).
_BASED_ON = {
    "bonsai-2:27b": ("Alibaba's Qwen 3.8", "China"),
    "bonsai-2:": ("Alibaba's Qwen 3.5", "China"),
    "mimo-v2.6:9b": ("Alibaba's Qwen 3.5", "China"),
    "nemotron-3.5-bolt:e": ("Google's Gemma 4", "USA"),
}


def based_on(name: str) -> tuple[str, str] | None:
    """(original model, country of its developer) if a model was made from another's."""
    name = name.lower()
    return next((base for prefix, base in _BASED_ON.items() if name.startswith(prefix)), None)


def countries(name: str) -> list[str]:
    """Countries behind a model: its developer's, then that of the model it was made from."""
    base = based_on(name)
    found = [lookup_origin(name)[1], base[1] if base else None]
    return list(dict.fromkeys(c for c in found if c))


def lookup_origin(name: str, family: str | None = None) -> tuple[str | None, str | None]:
    """Return (developer, country), or (None, None) when unknown."""
    candidates = [name.lower().rsplit("/", 1)[-1]]
    # Many unrelated models use the "llama" architecture, so it proves nothing.
    if family and family.lower() != "llama":
        candidates.append(family.lower())
    for text in candidates:
        for pattern, dev, country in _PREFIXES:
            if pattern.match(text):
                return dev, country
    return None, None
