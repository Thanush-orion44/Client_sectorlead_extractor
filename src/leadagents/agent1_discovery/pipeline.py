"""Agent 1: find and rank source websites for a sector + state. Writes pending_review sources to the DB."""
from __future__ import annotations

import logging

from ..config import Settings
from ..db import Database
from ..llm.base import LLMClient
from ..normalize import normalize_url, registered_domain
from ..search.base import SearchClient, SearchError, SearchQuotaExhausted, SearchResult
from .classify import classify_results
from .query_gen import generate_queries
from .rank import score_source

log = logging.getLogger(__name__)


def run_discovery(settings: Settings, db: Database, llm: LLMClient | None, search: SearchClient,
                  sector: str, state: str, max_queries: int | None = None, dry_run: bool = False) -> dict:
    job_id = db.get_or_create_job(sector, state)
    cfg = settings.discovery
    dir_mode = settings.directories.mode
    blocked = {registered_domain(d) for d in cfg.blocked_domains}
    dir_domains = settings.directories.domains
    if dir_mode == "skip":
        blocked |= {registered_domain(d) for d in dir_domains}

    queries = generate_queries(llm, sector, state, max_queries or settings.search.max_queries,
                               include_directories=dir_mode != "skip")
    if dry_run:
        return {"job_id": job_id, "queries": queries, "dry_run": True}

    # 1) search: collect unique URLs with hit counts (queries already run in a previous run are skipped)
    found: dict[str, dict] = {}
    ran = skipped = 0
    ran_queries: list[str] = []
    stopped_reason = ""
    for q in queries:
        if db.query_done(job_id, q):
            skipped += 1
            continue
        try:
            results = search.search(q, settings.search.results_per_query)
        except SearchQuotaExhausted as e:
            stopped_reason = f"search quota exhausted: {e}"
            log.warning(stopped_reason)
            break
        except SearchError as e:
            log.warning("search failed for %r: %s", q, e)
            continue
        ran_queries.append(q)   # marked done only after its results are stored (see below)
        ran += 1
        for r in results:
            if not r.url.lower().startswith(("http://", "https://")):
                continue
            if registered_domain(r.url) in blocked:
                continue
            key = normalize_url(r.url)
            entry = found.setdefault(key, {"result": r, "hits": 0})
            entry["hits"] += 1

    # 2) classify only URLs we have not stored yet
    new_results: list[SearchResult] = []
    for key, entry in found.items():
        if db.source_exists(job_id, key):
            db.upsert_source(job_id, key, "", "", "", "", 0, "", hits=entry["hits"])  # bump hits only
        else:
            r = entry["result"]
            new_results.append(SearchResult(r.title, key, r.snippet))
    classes = classify_results(llm, new_results, sector, state, dir_domains, cfg.classify_batch_size)

    # 3) score, keep the best, store
    scored = []
    for r in new_results:
        c = classes[r.url]
        sc = score_source(c.relevance, c.type, found[r.url]["hits"])
        scored.append((sc, r, c))
    scored.sort(key=lambda x: -x[0])
    kept = [t for t in scored if t[0] >= cfg.min_score][: cfg.max_sources]
    for sc, r, c in kept:
        db.upsert_source(job_id, r.url, registered_domain(r.url), r.title, r.snippet, c.type, sc,
                         c.reason, hits=found[r.url]["hits"])
    # Only now are this run's results safely stored, so only now do the queries count as done. If the run
    # dies earlier (Ctrl+C, crash), the next run repeats them instead of silently losing their results.
    for q in ran_queries:
        db.mark_query(job_id, q)

    return {
        "job_id": job_id, "queries_total": len(queries), "queries_run": ran, "queries_skipped": skipped,
        "urls_found": len(found), "new_sources_kept": len(kept), "dropped_below_min_score": len(scored) - len(kept),
        "stopped_reason": stopped_reason,
    }
