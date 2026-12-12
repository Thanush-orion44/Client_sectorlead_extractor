from __future__ import annotations

TYPE_WEIGHT = {
    "association": 1.0, "directory": 0.9, "consultancy": 0.8, "forum": 0.7,
    "manufacturer": 0.3, "news": 0.2, "other": 0.1,
}


def score_source(relevance: int, type_: str, hits: int) -> float:
    """0-1. 60% LLM/keyword relevance, 25% source type, 15% how many queries surfaced it."""
    s = 0.6 * (relevance / 10) + 0.25 * TYPE_WEIGHT.get(type_, 0.1) + 0.15 * min(hits, 3) / 3
    return round(s, 3)
