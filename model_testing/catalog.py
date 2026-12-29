"""Models worth recommending, and which of them suit this computer.

Kept in the app so the list also works offline. Names, sizes and needed Ollama
versions were read from the Ollama library on CHECKED; to update the list, edit
MODELS, best first: a computer is offered the first ones that run well on it. Every model
should suit at least one of COMPUTERS.
"""
from __future__ import annotations

from dataclasses import dataclass

from .metrics import params_billions
from .model_facts import based_on, countries, known_release_date, lookup_origin
from .ollama_client import ModelInfo
from .tuning import Hardware

CHECKED = "2026-12-27"


@dataclass(frozen=True)
class Pick:
    name: str
    gb: float           # download size
    good_for: str
    can_do: str         # as Ollama reports it once installed; "" is text only
    about: str
    params: str         # "active" is what a mixture-of-experts model uses per token
    context: str        # longest text it can handle, in tokens
    licence: str
    requires: str = ""  # oldest Ollama version that runs it
    active: float = 1.0  # share of the weights read per token; small for mixture-of-experts

    even_if_slow: bool = False  # recommend wherever it fits, for its answers

    @property
    def size_bytes(self) -> int:
        return int(self.gb * 1e9)

    @property
    def released(self) -> str:
        return known_release_date(self.name) or "—"

    @property
    def countries(self) -> list[str]:
        return countries(self.name)

    def details(self) -> str:
        """Everything known about the model, as two lines."""
        developer, country = lookup_origin(self.name)
        base = based_on(self.name)
        facts = [f"Made by {developer} ({country})" + (f" from {base[0]} ({base[1]})" if base else ""),
                 f"released {self.released.replace('~', 'around ')}", f"{self.params} parameters",
                 f"context up to {self.context} tokens", f"licence: {self.licence}",
                 f"needs Ollama {self.requires} or newer" if self.requires else ""]
        return f"{self.name}: {self.about}.\n" + "   ·   ".join(f for f in facts if f)


MODELS = [
    Pick("qwen4:latest", 36.98, "Coding, agents", "tools, images, thinking",
         "Newest Qwen; long multi-step work, reads images",
         "56B, 3B active", "1M", "Apache 2.0", "0.40.21", 3 / 35),
    Pick("muse-glimmer-1.5:30b", 19.23, "Coding, agents", "tools, images, thinking",
         "Made for a 24 GB graphics card; reads images",
         "28B", "1M", "Apache 2.0", "0.40.25"),
    Pick("qwen3.8:27b", 17.74, "Coding, general", "tools, images, thinking",
         "Strong at coding and research; reads images",
         "27B", "256K", "Apache 2.0", "0.32.12"),
    Pick("gemma4:31b", 20.39, "General", "tools, images, thinking",
         "Google's largest Gemma 4; reads images",
         "31B", "256K", "Apache 2.0", "0.30.9"),
    Pick("qwen3.6:35b", 22.62, "Coding, general", "tools, images, thinking",
         "Big model that stays quick on a CPU; reads images",
         "36B, 3B active", "256K", "Apache 2.0", "0.30.0", 3 / 35.5),
    Pick("gpt-oss:120b", 65.37, "Reasoning", "tools, thinking",
         "OpenAI's larger open model",
         "117B, 5.1B active", "128K", "Apache 2.0", "0.30.0", 5.1 / 116.8),
    Pick("mistral-5-nano:latest", 53.02, "General", "tools, thinking",
         "Large model, few active parts, so quicker than its size",
         "99B, 6.7B active", "1M", "Mistral 5 Ecosystem", "0.40.25", 6.7 / 98.5),
    Pick("gemma4:26b", 18.73, "General", "tools, images, thinking",
         "Good answers for its speed; reads images",
         "25B, 3.8B active", "256K", "Apache 2.0", "0.30.9", 3.8 / 25.2),
    Pick("gpt-oss:20b", 13.79, "Reasoning", "tools, thinking",
         "OpenAI's smaller open model",
         "21B, 3.6B active", "128K", "Apache 2.0", "0.30.0", 3.6 / 20.9),
    Pick("nemotron-3.5-lightning:30b", 25.43, "Agents", "tools, thinking",
         "Made for always-on assistants",
         "33B, 3B active", "1M", "NVIDIA Open Model", "0.32.9", 3 / 32.9),
    Pick("qwen3-coder:30b", 18.56, "Coding", "tools",
         "Dedicated coding model, quick on a CPU",
         "31B, 3.3B active", "256K", "Apache 2.0", "", 3.3 / 30.5),
    Pick("nemotron3:33b", 27.64, "Documents, audio", "tools, images, audio, thinking",
         "NVIDIA's model for text, images, audio and video",
         "33B, 3B active", "128K", "NVIDIA Open Model", "", 3 / 33),
    Pick("granite4.2:30b", 17.72, "Documents, tools", "tools, thinking",
         "IBM's largest Granite 4.2 business model",
         "29B", "128K", "Apache 2.0"),
    Pick("olmo-3.1:32b-instruct", 19.48, "Chat, research", "tools",
         "Fully open, including its training data; answers directly",
         "32B", "64K", "Apache 2.0"),
    Pick("olmo-3.1:32b-think", 19.48, "Reasoning, research", "thinking",
         "Fully open, including its training data; thinks first",
         "32B", "64K", "Apache 2.0"),
    Pick("lfm2.5:24b", 14.53, "Agents, reasoning", "tools, thinking",
         "Always thinks first; only 2B of 24B active, so quick",
         "24B, 2B active", "128K", "LFM Open 1.0", "0.40.4", 2 / 24),
    Pick("devstral-small-2:24b", 15.18, "Coding", "tools, images",
         "Mistral's coding model for a 24 GB graphics card",
         "24B", "256K", "Apache 2.0"),
    Pick("mistral-small3.2:24b", 15.18, "General", "tools, images",
         "Mistral's all-rounder for bigger GPUs; reads images",
         "24B", "128K", "Apache 2.0"),
    Pick("magistral:24b", 14.33, "Reasoning", "tools, thinking",
         "Mistral's reasoning model",
         "24B", "39K", "Apache 2.0"),
    Pick("medgemma2:26b", 18.74, "Medical", "tools, images, thinking",
         "Google's health model, for developers and research; reads images",
         "25B, 3.8B active", "256K", "Health AI Developer Foundations", "", 3.8 / 25.2),
    Pick("gemma3:27b", 17.41, "General", "images",
         "Older Gemma, still popular; reads images",
         "27B", "128K", "Gemma Terms of Use", "0.30.0"),
    # Its looped layers do more work per token than its active size suggests.
    Pick("inkling-2-mini:26b-a5b", 19.02, "General", "tools, images, thinking",
         "Reuses its layers for better answers; reads images",
         "26B, 5.4B active", "1M", "Apache 2.0", "0.40.18", 0.35, even_if_slow=True),
    Pick("gemma4:12b", 8.02, "General", "tools, images, audio, thinking",
         "Mid-size all-rounder; reads images",
         "12B", "256K", "Apache 2.0", "0.30.9"),
    Pick("ministral-3:14b", 9.08, "General", "tools, images",
         "Mid-size all-rounder from Mistral",
         "14B", "256K", "Apache 2.0"),
    Pick("phi4-reasoning:14b", 11.12, "Reasoning, maths", "",
         "Phi 4 trained to think step by step",
         "15B", "32K", "MIT"),
    Pick("phi4:14b", 9.05, "Reasoning, maths", "",
         "Microsoft's mid-size model",
         "15B", "16K", "MIT"),
    Pick("qwen3.5:9b", 6.55, "General", "tools, images, thinking",
         "Strong all-rounder; reads images",
         "9B", "256K", "Apache 2.0", "0.30.0"),
    Pick("nemotron-3.5-bolt:e4b", 7.91, "Coding, tools", "tools, images, audio, thinking",
         "Gemma 4 E4B retrained by NVIDIA; reads images",
         "7.5B", "128K", "OpenMDW 1.1", "0.40.10"),
    Pick("gemma4:e4b", 6.58, "General", "tools, images, audio, thinking",
         "Made for laptops; understands images and audio",
         "7.5B", "128K", "Apache 2.0", "0.30.9"),
    Pick("mistral-nemo:12b", 7.07, "General", "tools",
         "Older all-rounder that Mistral made with NVIDIA",
         "12B", "128K", "Apache 2.0"),
    Pick("translategemma:12b", 8.11, "Translation", "images",
         "Google's translator for 55 languages; reads images",
         "12B", "128K", "Gemma Terms of Use"),
    Pick("medgemma2:e4b", 6.64, "Medical", "tools, images, audio, thinking",
         "Small health model, for developers and research; reads images",
         "7.5B", "128K", "Health AI Developer Foundations"),
    Pick("bonsai-2:9b", 3.18, "General", "tools, images, thinking",
         "A 9B model that fits a 4 GB graphics card; reads images",
         "9B", "256K", "Apache 2.0", "0.40.6"),
    Pick("qwen3.5:4b", 3.32, "General", "tools, images, thinking",
         "Best-known small all-rounder; reads images",
         "4.2B", "256K", "Apache 2.0", "0.30.0"),
    Pick("ministral-3:8b", 6.02, "General", "tools, images",
         "Mistral's small all-rounder",
         "8.9B", "256K", "Apache 2.0"),
    Pick("lfm2.5:8b", 5.16, "Agents, chat", "tools, thinking",
         "Very quick for its size",
         "8.5B, 1.5B active", "128K", "LFM Open 1.0", "0.30.0", 1.5 / 8.5),
    Pick("ministral-3:3b", 2.95, "Chat", "tools, images",
         "Quick small model from Mistral",
         "3.8B", "256K", "Apache 2.0"),
    Pick("granite4.2:8b", 5.35, "Documents, tools", "tools, thinking",
         "IBM's business model; clear licence, structured output",
         "8.8B", "128K", "Apache 2.0"),
    Pick("gemma4:e2b", 4.59, "General", "tools, images, audio, thinking",
         "Made for small devices; understands images and audio",
         "4.6B", "128K", "Apache 2.0", "0.30.9"),
    Pick("nemotron-3.5-bolt:e2b", 4.09, "Chat, tools", "tools, thinking",
         "Small assistant model; text only",
         "4.6B", "64K", "Apache 2.0", "0.40.22"),
    Pick("nemotron-3-nano:4b", 2.84, "Chat, tools", "tools, thinking",
         "NVIDIA's small model for assistants",
         "4B", "256K", "NVIDIA Open Model", "0.17.1"),
    Pick("phi4-mini:3.8b", 2.49, "Chat, maths", "tools",
         "Microsoft's small model",
         "3.8B", "128K", "MIT"),
    Pick("granite4.2:3b", 2.24, "Documents, tools", "tools, thinking",
         "IBM's small business model",
         "3.7B", "128K", "Apache 2.0"),
    Pick("llama3.1:8b", 4.92, "General", "tools",
         "Older, but supported almost everywhere",
         "8B", "128K", "Llama 3.1 Community"),
    Pick("olmo-3:7b", 4.47, "Research", "thinking",
         "Fully open: training data and code are public too",
         "7.3B", "64K", "Apache 2.0"),
    Pick("mistral:7b", 4.37, "Chat", "tools",
         "Mistral's classic; old, but light and widely supported",
         "7.2B", "32K", "Apache 2.0"),
    Pick("llama3.2:3b", 2.02, "Chat", "tools",
         "Meta's small model; widely supported",
         "3.2B", "128K", "Llama 3.2 Community"),
    Pick("lfm3-vl:2b", 1.48, "Images", "tools, images, thinking",
         "Tiny model for describing pictures",
         "1.7B", "128K", "LFM Open 1.0", "0.40.13"),
    Pick("lfm3:1.7b", 1.10, "Chat, tools", "tools, thinking",
         "Runs on almost any computer",
         "1.7B", "256K", "LFM Open 1.0", "0.40.13"),
    Pick("lfm2.5-thinking:1.2b", 0.73, "Reasoning", "tools, thinking",
         "Tiny model that thinks before answering",
         "1.2B", "128K", "LFM Open 1.0", "0.14.3"),
]


MOST = 26        # how many models to recommend for one computer
TOO_BIG = "Too big"
UNSUITABLE = 2   # expected_speed() ranks from here on are not worth recommending

# Typical computers, to choose models for one that isn't at hand.
COMPUTERS = {
    "Laptop: 4 GB GPU": Hardware("4 GB GPU", 4 * 2**30, 32 * 2**30, 8),
    "Mid-range: 16 GB GPU": Hardware("16 GB GPU", 16 * 2**30, 32 * 2**30, 8),
    "High-end: 32 GB GPU (RTX 5090)": Hardware("32 GB GPU", 32 * 2**30, 64 * 2**30, 12),
}


_ABILITIES = (("tools", "tools"), ("vision", "images"), ("audio", "audio"), ("thinking", "thinking"))


def _pick(name: str) -> Pick | None:
    name = name.lower().removesuffix("-tuned")  # a copy made by this app
    if "/" in name:  # such as hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_XXS
        name = name.rsplit("/", 1)[-1].partition(":")[0].removesuffix("-gguf")
        return next((p for p in MODELS if p.name.replace(":", "-") == name), None)
    return next((p for p in MODELS if p.name in (name, f"{name}:latest")), None)


def _original(model: ModelInfo, installed: list[ModelInfo]) -> Pick | None:
    """What a copy with another name was made from, going by its weights. Ollama doesn't say."""
    size, billions = model.size_bytes, params_billions(model.parameter_size)
    if not size or not billions:
        return None
    for p in MODELS:  # their sizes are rounded to 0.01 GB
        listed = params_billions(p.params)
        if abs(size - p.size_bytes) < 1e7 and listed and abs(listed - billions) < 0.1 * billions:
            return p
    twins = (m for m in installed if abs(m.size_bytes - size) < 1e6 and (m.family, m.parameter_size, m.quantization) == (
        model.family, model.parameter_size, model.quantization))
    return next(filter(None, (_pick(m.name) for m in twins)), None)


def good_for(name: str, installed: list[ModelInfo] = ()) -> str:
    """What a model is best used for, or "—" if it isn't in MODELS. `installed`: to recognise copies."""
    model = next((m for m in installed if m.name == name), None)
    pick = _pick(name) or model and _original(model, installed)
    return pick.good_for if pick else "—"


def can_do(name: str, capabilities: list[str] | None = None) -> str:
    """What a model handles besides text: what Ollama reports, or else what MODELS says."""
    if capabilities:
        return ", ".join(word for key, word in _ABILITIES if key in capabilities) or "text only"
    pick = _pick(name)
    return (pick.can_do or "text only") if pick else "—"


def expected_speed(size_bytes: int, active: float, hw: Hardware) -> tuple[int, str]:
    """(rank, label) of a model on this hardware; lower ranks are faster.

    What the CPU has to read per token sets the speed. The limits were compared with
    tests on a laptop: 1.7 GB gave 14-22 tok/s, 2.9 GB gave 9, and 4.3 GB gave 8.
    """
    if hw.ram_bytes and size_bytes > 0.85 * (hw.ram_bytes + hw.vram_bytes):
        return 4, TOO_BIG
    if hw.vram_bytes and size_bytes + 0.6e9 <= hw.vram_bytes:
        return 0, "Fast: fits on the GPU"
    on_cpu = max(0, size_bytes + 0.6e9 - hw.vram_bytes) * active
    if on_cpu <= 2.5e9:
        return 1, "Good: GPU + CPU" if hw.vram_bytes else "Good: CPU"
    if on_cpu <= 6e9:
        return 2, "Slow: GPU + CPU" if hw.vram_bytes else "Slow: CPU"
    return 3, "Very slow: GPU + CPU" if hw.vram_bytes else "Very slow: CPU"


def rated(hw: Hardware) -> list[tuple[Pick, int, str]]:
    """Every model as (pick, rank, expected speed) on this hardware, fastest group first."""
    return sorted(((p, *expected_speed(p.size_bytes, p.active, hw)) for p in MODELS),
                  key=lambda row: row[1])


def recommended(hw: Hardware) -> list[tuple[Pick, int, str]]:
    """The best models that run well on this hardware, as in rated(), plus any worth the wait."""
    order = {p: i for i, p in enumerate(MODELS)}
    good = [row for row in rated(hw) if row[1] < UNSUITABLE]
    best = set(sorted((p for p, _, _ in good), key=order.get)[:MOST])
    return [row for row in rated(hw) if row[0] in best
            or (row[0].even_if_slow and row[2] != TOO_BIG)]
