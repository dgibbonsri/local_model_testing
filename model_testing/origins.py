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
    ("01.AI", "China", "yi"),
    ("OpenBMB", "China", "minicpm"),
    ("Shanghai AI Lab", "China", "internlm"),
    ("OpenAI", "USA", "gpt-oss gptoss"),
    ("Google", "USA", "gemma codegemma shieldgemma embeddinggemma functiongemma medgemma"),
    ("Meta", "USA", "llama codellama"),
    ("Microsoft", "USA", "phi"),
    ("IBM", "USA", "granite"),
    ("NVIDIA", "USA", "nemotron"),
    ("Thinking Machines Lab", "USA", "inkling"),
    ("Liquid AI", "USA", "lfm"),
    ("Allen Institute for AI", "USA", "olmo"),
    ("Mistral AI", "France", "mistral mixtral ministral magistral codestral devstral mathstral"),
    ("Cohere", "Canada", "command-r command-a command aya"),
    ("Technology Innovation Institute", "United Arab Emirates", "falcon"),
    ("LG AI Research", "South Korea", "exaone"),
    ("Upstage", "South Korea", "solar"),
]
_PREFIXES = [(re.compile(re.escape(p) + r"(?![a-z])"), dev, country)
             for dev, country, prefixes in _DEVELOPERS for p in prefixes.split()]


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
