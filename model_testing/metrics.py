"""How to show measurements, such as sizes and times."""
from __future__ import annotations

import re


def fmt_size_gb(size_bytes: int | None) -> str:
    """Format bytes as decimal GB (same unit as `ollama list`)."""
    return f"{size_bytes / 1e9:.2f}" if size_bytes else "—"


def params_billions(text: str | None) -> float | None:
    """Parameters in billions, from text such as "27.3B", "134.5M" or "56B, 3B active"."""
    found = re.match(r"\s*(\d+(?:\.\d+)?)\s*([KMBT])", text or "", re.IGNORECASE)
    if not found:
        return None
    return float(found[1]) * {"K": 1e-6, "M": 1e-3, "B": 1.0, "T": 1e3}[found[2].upper()]


def fmt_params(text: str | None) -> str:
    """Parameters in billions without the unit, for a column that names it."""
    billions = params_billions(text)
    if billions is None:
        return "—"
    return f"{billions:.1f}".removesuffix(".0") if billions >= 1 else f"{billions:.2g}"


def gpu_percent(memory: dict | None) -> float | None:
    if not memory or not memory.get("size_bytes"):
        return None
    return min(100.0, 100.0 * (memory.get("vram_bytes") or 0) / memory["size_bytes"])


def fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} s"
    minutes = round(seconds / 60)
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60} min"
