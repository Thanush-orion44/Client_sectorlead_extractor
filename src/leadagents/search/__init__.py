from __future__ import annotations

from ..config import SearchConfig, require_env
from .base import SearchClient, SearchError, SearchQuotaExhausted, SearchResult  # noqa: F401


def make_search(cfg: SearchConfig) -> SearchClient:
    provider = cfg.provider.lower()
    if provider == "serper":
        from .serper import SerperClient
        return SerperClient(require_env("SERPER_API_KEY"), country=cfg.country)
    if provider == "ddg":
        from .ddg_fallback import DuckDuckGoClient
        return DuckDuckGoClient(country=cfg.country)
    raise ValueError(f"Unknown search.provider '{cfg.provider}' (use serper | ddg)")
