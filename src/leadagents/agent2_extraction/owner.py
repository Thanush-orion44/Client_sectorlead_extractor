"""Owner / founder extraction. Regex first (free, precise), LLM only when regex finds nothing.

Anti-hallucination rule: a name is accepted only if it literally appears in the page text near a
title keyword (Founder, Owner, Proprietor, Managing Director, ...). Otherwise the cell stays blank.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from pydantic import BaseModel

from ..llm.base import LLMClient
from ..normalize import alnum_key, non_latin_ratio

TITLE_PAT = (r"(?:Co-?\s?Founder|Founder|Owner|Proprietor|Managing\s+Director|Chairman(?:\s*(?:&|and)\s*"
             r"Managing\s+Director)?|Director|C\.?E\.?O\.?|Chief\s+Executive\s+Officer|Partner|Promoter|M\.?D\.?)")
TITLE_RE = re.compile(TITLE_PAT, re.I)
_HON = r"(?:Mr|Mrs|Ms|Shri|Smt|Dr|Er|Prof|CA)\.?"
_NAME = r"[A-Z][A-Za-z'.\-]+(?:\s+[A-Z][A-Za-z'.\-]+){1,3}"
# "Ramesh Kumar, Managing Director" / "Ramesh Kumar | Founder"
_NAME_THEN_TITLE = re.compile(rf"(?:{_HON}\s*)?({_NAME})\s*[,\-–—|(:]\s*(?:the\s+)?({TITLE_PAT})\b")
# "Managing Director: Mr. Ramesh Kumar" / "Founder | Ramesh Kumar"
_TITLE_THEN_NAME = re.compile(rf"\b({TITLE_PAT})\s*(?:[:\-–—|,]|\bis\b)\s*(?:{_HON}\s*)?({_NAME})")
_STOP = {
    "our", "the", "company", "managing", "director", "directors", "message", "from", "contact", "about",
    "home", "team", "us", "chairman", "founder", "owner", "board", "meet", "pvt", "ltd", "limited",
    "private", "industries", "enterprises", "welcome", "to", "and", "of", "mr", "mrs", "ms", "dr",
    "steel", "stainless", "utensils", "products", "services", "read", "more", "view", "all", "get",
    "touch", "in", "for", "with", "by", "pdf", "download", "partner", "promoter", "ceo", "md",
}


@dataclass
class OwnerHit:
    name: str
    title: str = ""
    evidence: str = ""
    method: str = "regex"  # regex | llm
    translated: bool = False
    name_original: str = ""


def _clean_name(name: str) -> str | None:
    tokens = [t for t in re.split(r"\s+", name.strip()) if t]
    if not 2 <= len(tokens) <= 4:
        return None
    if any(t.strip(".").lower() in _STOP for t in tokens):
        return None
    return " ".join(tokens)


def regex_owner(text: str) -> OwnerHit | None:
    flat = re.sub(r"\s*\n\s*", " | ", text or "")
    best: tuple[int, OwnerHit] | None = None
    for rx, name_g, title_g in ((_NAME_THEN_TITLE, 1, 2), (_TITLE_THEN_NAME, 2, 1)):
        for m in rx.finditer(flat):
            name = _clean_name(m.group(name_g))
            if not name:
                continue
            title = re.sub(r"\s+", " ", m.group(title_g)).strip()
            hit = OwnerHit(name, title, flat[max(0, m.start() - 40): m.end() + 40].strip(), "regex")
            # owner-ish titles outrank plain "Director"/"Partner"
            rank = 0 if re.search(r"founder|owner|proprietor|managing|chairman|ceo|md", title, re.I) else 1
            if best is None or rank < best[0]:
                best = (rank, hit)
        if best and best[0] == 0:
            break
    return best[1] if best else None


def relevant_windows(text: str, width: int = 300, max_chars: int = 3000) -> str:
    """Text around title keywords. For pages mostly in a non-Latin script, fall back to the page head."""
    text = text or ""
    if non_latin_ratio(text) > 0.3:
        return text[:max_chars]
    spans: list[list[int]] = []
    for m in TITLE_RE.finditer(text):
        s, e = max(0, m.start() - width), min(len(text), m.end() + width)
        if spans and s <= spans[-1][1]:
            spans[-1][1] = e
        else:
            spans.append([s, e])
    return "\n...\n".join(text[s:e] for s, e in spans)[:max_chars]


def verify_owner(name: str, window_text: str, original: str = "") -> bool:
    """True only when the name literally appears in the text (and, for Latin names, near a title word)."""
    if original:
        return alnum_key(original) in alnum_key(window_text)
    tokens = [t.strip(".") for t in name.split() if len(t.strip(".")) > 1]
    if not tokens:
        return False
    words = [re.compile(rf"(?<![A-Za-z]){re.escape(t)}(?![A-Za-z])", re.I) for t in tokens]
    # try every occurrence of the first word: the name often appears once in a header and again by its title
    for m in words[0].finditer(window_text):
        near = window_text[max(0, m.start() - 60): m.end() + 60]
        if all(w.search(near) for w in words) and TITLE_RE.search(
                window_text[max(0, m.start() - 250): m.end() + 250]):
            return True
    return False


class _OwnerOut(BaseModel):
    owner_name: str | None = None
    owner_name_original: str | None = None
    title: str | None = None
    evidence: str | None = None
    translated: bool = False


_SYSTEM = (
    "You extract the owner / founder / managing director of a company from website text. "
    "Use ONLY names that literally appear in the text; if the text does not state one, return nulls. "
    "The text may be in English, Tamil, Hindi, Kannada, Telugu or another Indian language. If the name "
    "is not in Latin script, put the English transliteration in owner_name, the exact original in "
    "owner_name_original, and set translated=true. Reply as JSON: "
    '{"owner_name": str|null, "owner_name_original": str|null, "title": str|null, '
    '"evidence": str|null (the exact sentence/phrase containing the name), "translated": bool}'
)


def llm_owner(llm: LLMClient, company: str, window_text: str) -> OwnerHit | None:
    if not window_text.strip():
        return None
    out = llm.complete_json(_SYSTEM, f"Company: {company}\n\nWebsite text:\n{window_text}", _OwnerOut)
    if not out.owner_name:
        return None
    original = (out.owner_name_original or "") if out.translated else ""
    if not verify_owner(out.owner_name, window_text, original):
        return None
    return OwnerHit(out.owner_name.strip(), (out.title or "").strip(), (out.evidence or "")[:300],
                    "llm", bool(out.translated), original)
