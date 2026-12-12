"""Translate/transliterate non-English company names so the sheet is searchable; callers flag them `translated`."""
from __future__ import annotations

import logging

from pydantic import BaseModel

from ..llm.base import LLMClient, LLMError, QuotaExhausted
from ..normalize import is_non_latin

log = logging.getLogger(__name__)


class _Item(BaseModel):
    original: str
    english: str


class _Out(BaseModel):
    items: list[_Item]


_SYSTEM = (
    "Translate or transliterate each business name from its Indian-language script into English (Latin "
    "letters), the way the business would write it in English. Keep proper nouns phonetic and short. "
    'Reply as JSON: {"items": [{"original": str, "english": str}]}'
)


def translate_names(llm: LLMClient, names: list[str]) -> dict[str, str]:
    """{original: english} for names in non-Latin script. Empty dict when the LLM is unavailable."""
    todo = sorted({n for n in names if is_non_latin(n)})
    if not todo:
        return {}
    try:
        out = llm.complete_json(_SYSTEM, "Names:\n" + "\n".join(f"- {n}" for n in todo), _Out)
    except (LLMError, QuotaExhausted) as e:
        log.warning("name translation unavailable: %s", e)
        return {}
    return {i.original: i.english.strip() for i in out.items
            if i.original in todo and i.english.strip() and not is_non_latin(i.english)}
