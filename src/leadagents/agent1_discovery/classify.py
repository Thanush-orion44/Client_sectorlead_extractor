"""Classify search results into source types and score relevance (heuristics first, LLM for the rest)."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from pydantic import BaseModel

from ..llm.base import LLMClient, LLMError, QuotaExhausted
from ..normalize import registered_domain
from ..search.base import SearchResult

log = logging.getLogger(__name__)

TYPES = ["directory", "association", "forum", "consultancy", "manufacturer", "news", "other"]


@dataclass
class Classified:
    type: str
    relevance: int  # 0-10
    reason: str


def heuristic_type(result: SearchResult, directory_domains) -> str | None:
    dom = registered_domain(result.url)
    if dom in {registered_domain(d) for d in directory_domains}:
        return "directory"
    hay = f"{dom} {result.title} {result.url}".lower()
    if re.search(r"associat|federation|chamber|council|confederation|welfare|sangh|society", hay):
        return "association"
    if re.search(r"\bforum\b|community|discussion|\bthread\b", hay):
        return "forum"
    if re.search(r"consult|advisory|case[- ]stud|our clients|clientele", hay):
        return "consultancy"
    return None


def keyword_relevance(result: SearchResult, sector: str, state: str) -> int:
    """Cheap 0-10 relevance from keyword overlap; used when the LLM is unavailable."""
    text = f"{result.title} {result.snippet} {result.url}".lower()
    sector_tokens = [t for t in re.split(r"\W+", sector.lower()) if len(t) > 2]
    hits = sum(1 for t in sector_tokens if t in text)
    score = 6 * hits / max(len(sector_tokens), 1)
    if state.lower() in text:
        score += 2
    if re.search(r"member|directory|list of|manufacturers|suppliers|exporters|association", text):
        score += 2
    return min(10, round(score))


class _Item(BaseModel):
    id: int
    type: str
    relevance: int
    reason: str = ""


class _Batch(BaseModel):
    items: list[_Item]


_SYSTEM = (
    "You judge whether a web page is a useful SOURCE OF A LIST OF BUSINESSES in a given industry and region "
    "(member directories, association pages, B2B directories, forums where manufacturers post, consultancy "
    "pages listing clients). Types: " + ", ".join(TYPES) + ". "
    "'manufacturer' = one company's own site (relevance <= 3). 'news'/'other' = relevance <= 2 unless it lists "
    "many businesses. Relevance 0-10: 9-10 explicit multi-company list for the sector+region; 6-8 likely "
    "relevant list or members page; 3-5 weak or generic; 0-2 irrelevant. "
    'Reply as JSON: {"items": [{"id": int, "type": str, "relevance": int, "reason": "<=12 words"}]}'
)


def classify_results(llm: LLMClient | None, results: list[SearchResult], sector: str, state: str,
                     directory_domains, batch_size: int = 12) -> dict[str, Classified]:
    """Returns {url: Classified}. Never raises on LLM trouble: falls back to heuristics."""
    out: dict[str, Classified] = {}
    pending: list[SearchResult] = []
    for r in results:
        h = heuristic_type(r, directory_domains)
        out[r.url] = Classified(h or "other", keyword_relevance(r, sector, state),
                                "heuristic: keyword/domain match")
        pending.append(r)

    if llm is None:
        return out
    for i in range(0, len(pending), batch_size):
        batch = pending[i:i + batch_size]
        listing = "\n".join(
            f'{n}. title="{r.title[:120]}" url={r.url} snippet="{r.snippet[:200]}"' for n, r in enumerate(batch)
        )
        try:
            res = llm.complete_json(
                _SYSTEM, f"Industry: {sector}\nRegion: {state}, India\n\nResults:\n{listing}", _Batch
            )
        except QuotaExhausted:
            log.warning("LLM quota exhausted during classification; remaining results use heuristics")
            break
        except LLMError as e:
            log.warning("LLM classification failed for a batch (%s); using heuristics", e)
            continue
        for it in res.items:
            if 0 <= it.id < len(batch):
                t = it.type if it.type in TYPES else "other"
                out[batch[it.id].url] = Classified(t, max(0, min(10, it.relevance)), it.reason[:120])
    return out
