from __future__ import annotations

import time

import httpx

from .base import SearchError, SearchQuotaExhausted, SearchResult

_URL = "https://google.serper.dev/search"


class SerperClient:
    """Google results via serper.dev (2,500 free queries on signup at time of writing)."""

    def __init__(self, api_key: str, country: str = "in", timeout_s: int = 20,
                 max_retries: int = 2, sleep=time.sleep):
        self.api_key = api_key
        self.country = country
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self._sleep = sleep
        self.calls = 0

    def search(self, query: str, num: int = 10) -> list[SearchResult]:
        body = {"q": query, "gl": self.country, "num": num}
        headers = {"X-API-KEY": self.api_key, "Content-Type": "application/json"}
        last = ""
        for attempt in range(self.max_retries + 1):
            try:
                r = httpx.post(_URL, json=body, headers=headers, timeout=self.timeout_s)
            except httpx.HTTPError as e:
                last = str(e)
                self._sleep(2 ** attempt)
                continue
            self.calls += 1
            if r.status_code in (402, 403) or (r.status_code == 400 and "credit" in r.text.lower()):
                raise SearchQuotaExhausted(f"Serper credits exhausted or key rejected: {r.text[:200]}")
            if r.status_code == 429 or r.status_code >= 500:
                last = f"HTTP {r.status_code}"
                self._sleep(2 ** (attempt + 1))
                continue
            if r.status_code >= 400:
                raise SearchError(f"Serper HTTP {r.status_code}: {r.text[:200]}")
            try:
                data = r.json()
            except ValueError as e:
                raise SearchError(f"Serper returned a non-JSON body: {e}") from e
            return [
                SearchResult(title=o.get("title", ""), url=o.get("link", ""), snippet=o.get("snippet", ""))
                for o in data.get("organic", []) if o.get("link")
            ]
        raise SearchError(f"Serper failed after retries ({last})")
