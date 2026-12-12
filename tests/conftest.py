from __future__ import annotations

from pathlib import Path

import pytest

from leadagents.config import Settings
from leadagents.db import Database
from leadagents.fetch import FetchResult
from leadagents.normalize import normalize_url
from leadagents.search.base import SearchResult

FIX = Path(__file__).parent / "fixtures"


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


class FakeFetcher:
    """Serves saved HTML by URL; anything unknown is a 404."""

    def __init__(self, pages: dict[str, str]):
        self.pages = {normalize_url(k): v for k, v in pages.items()}
        self.requested: list[str] = []

    def get(self, url: str, render_if_thin: bool = False) -> FetchResult:
        self.requested.append(url)
        html = self.pages.get(normalize_url(url))
        if html is None:
            return FetchResult(url, status=404, error="http_404")
        return FetchResult(url, url, 200, html, ok=True)


class FakeSearch:
    def __init__(self, table: dict[str, list[SearchResult]] | None = None):
        self.table = table or {}
        self.queries: list[str] = []

    def search(self, query: str, num: int = 10) -> list[SearchResult]:
        self.queries.append(query)
        for key, res in self.table.items():
            if key in query:
                return res
        return []


class FakeLLM:
    """Scripted by output schema name; records every call. Mimics LLMClient.complete_json."""

    def __init__(self, handlers: dict[str, callable]):
        self.handlers = handlers
        self.calls: list[tuple[str, str]] = []

    def complete_json(self, system, prompt, schema, repair_attempts=1):
        self.calls.append((schema.__name__, prompt))
        handler = self.handlers.get(schema.__name__)
        if handler is None:
            raise AssertionError(f"unexpected LLM call for {schema.__name__}")
        return schema.model_validate(handler(prompt))


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


@pytest.fixture
def settings(tmp_path):
    s = Settings()
    s.output.csv_dir = str(tmp_path / "out")
    s.extraction.linkedin_search = True
    return s
