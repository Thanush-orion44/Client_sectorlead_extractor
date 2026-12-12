from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class SearchError(Exception):
    """Search provider failed in a recoverable way."""


class SearchQuotaExhausted(Exception):
    """Search credits/quota used up. Callers should keep what they have and stop searching."""


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str = ""


class SearchClient(Protocol):
    def search(self, query: str, num: int = 10) -> list[SearchResult]: ...
