from __future__ import annotations

from .base import SearchError, SearchResult


class DuckDuckGoClient:
    """Unofficial, key-less fallback. Rate-limits and breaks without notice; use only when Serper is unavailable.
    Needs: pip install -e ".[ddg]"
    """

    def __init__(self, country: str = "in"):
        self.region = f"{country}-en"
        self.calls = 0

    def search(self, query: str, num: int = 10) -> list[SearchResult]:
        try:
            try:
                from ddgs import DDGS  # newer package name
            except ImportError:
                from duckduckgo_search import DDGS
        except ImportError as e:
            raise SearchError("DuckDuckGo client not installed: pip install -e '.[ddg]'") from e
        try:
            rows = DDGS().text(query, region=self.region, max_results=num)
        except Exception as e:  # the library raises assorted errors on throttling
            raise SearchError(f"DuckDuckGo search failed: {e}") from e
        self.calls += 1
        return [
            SearchResult(title=r.get("title", ""), url=r.get("href", ""), snippet=r.get("body", ""))
            for r in rows if r.get("href")
        ]
