"""Search-query generation: fixed seed templates + LLM expansion (seeds alone work if the LLM is down)."""
from __future__ import annotations

import logging

from pydantic import BaseModel

from ..llm.base import LLMClient, LLMError, QuotaExhausted

log = logging.getLogger(__name__)

SEED_TEMPLATES = [
    "{sector} companies {state}",
    "{sector} association {state}",
    "{sector} startups founders {state}",
    "{sector} manufacturers {state}",
    "{sector} manufacturers association {state}",
    "{sector} manufacturers list {state}",
    "{sector} exporters directory {state}",
    "{sector} industry cluster {state} MSME",
    "{sector} suppliers directory {state}",
    "{sector} manufacturers welfare association",
    "{sector} trade association India",
    "{sector} industry forum India",
    "{sector} chamber of commerce members {state}",
    "{sector} manufacturers consultancy clients {state}",
    "{sector} industry case study clients",
]
DIRECTORY_TEMPLATES = [
    "site:indiamart.com {sector} {state}",
    "site:tradeindia.com {sector} {state}",
    "site:exportersindia.com {sector} {state}",
]


class QueryList(BaseModel):
    queries: list[str]


_SYSTEM = (
    "You write Google search queries that find WEBSITES THAT LIST OR DISCUSS BUSINESSES in an industry: "
    "industry associations and federations, chambers of commerce, member directories, B2B directories, "
    "industry clubs and forums, export promotion councils, cluster/MSME pages, and consultancies or "
    "agencies that publish client lists or case studies. Do not write queries for a single company. "
    'Reply as JSON: {"queries": [str, ...]}'
)


def seed_queries(sector: str, state: str, include_directories: bool = True) -> list[str]:
    qs = [t.format(sector=sector, state=state) for t in SEED_TEMPLATES]
    if include_directories:
        qs += [t.format(sector=sector, state=state) for t in DIRECTORY_TEMPLATES]
    return qs


def _dedupe(qs: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for q in qs:
        q = " ".join(q.split())
        if q and q.lower() not in seen:
            seen.add(q.lower())
            out.append(q)
    return out


def generate_queries(llm: LLMClient | None, sector: str, state: str, max_queries: int,
                     include_directories: bool = True) -> list[str]:
    seeds = seed_queries(sector, state, include_directories)
    extra: list[str] = []
    if llm is not None and len(seeds) < max_queries:      # no call when seeds already fill the budget
        try:
            out = llm.complete_json(
                _SYSTEM,
                f"Industry/sector: {sector}\nRegion: {state}, India\n"
                f"Write {max(10, max_queries - len(seeds))} varied queries (synonyms, local-language terms "
                f"written in English, product sub-types, association/forum/directory angles).",
                QueryList,
            )
            extra = [q for q in out.queries if isinstance(q, str)]
        except (LLMError, QuotaExhausted) as e:
            log.warning("LLM query expansion unavailable (%s); using seed queries only", e)
    return _dedupe(seeds + extra)[:max_queries]
