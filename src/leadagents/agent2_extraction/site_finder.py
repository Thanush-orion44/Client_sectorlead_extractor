"""Find a company's official website from its name (search + strict deterministic matching, no LLM).

A wrong website is worse than none (it attaches someone else's phone/email), so a result is accepted only
when its DOMAIN contains the company's distinctive name words. A title match alone is never enough, and
generic trade words (steel, stainless, traders, exports, ...) never count.
"""
from __future__ import annotations

import re

from ..normalize import GENERIC_WORDS, alnum_key, distinctive_tokens, registered_domain
from ..search.base import SearchClient
from .indiamart_rules import is_directory_domain


def domain_score(name: str, url: str) -> float:
    """Fraction (0-1) of the company's distinctive words found in the domain's main label."""
    tokens = distinctive_tokens(name)
    if not tokens:
        return 0.0
    label = alnum_key(registered_domain(url).split(".")[0])
    return sum(1 for t in tokens if alnum_key(t) in label) / len(tokens)


_FILLER = {"and", "co", "inc", "pvt", "ltd", "limited", "private", "online", "shop", "tn", "chennai", "the",
           "home", "ware", "wares", "cooker", "cookers", "pressure", "world", "mall"}


def domain_leftover_ok(name: str, url: str, max_extra: int = 3) -> bool:
    """The domain must be (distinctive name words + generic trade words) and little else.
    'jayalakshmisilks.com' for 'Jayalakshmi Stores' leaves 'silks' (a different trade): rejected.
    'trishlacornindia.com' for 'Trishla Industries' leaves 'corn': rejected."""
    label = alnum_key(registered_domain(url).split(".")[0])
    for t in sorted({alnum_key(t) for t in distinctive_tokens(name)}, key=len, reverse=True):
        label = label.replace(t, "", 1)
    for w in sorted(GENERIC_WORDS | _FILLER, key=len, reverse=True):
        if len(w) >= 4:                      # short words ('co', 'in') would eat pieces of real words
            label = label.replace(alnum_key(w), "")
    return len(label) <= max_extra


def find_website(search: SearchClient, name: str, place: str, blocked_domains, directory_domains,
                 min_score: float = 0.5) -> str | None:
    """Return the homepage of the best-matching result, or None when nothing matches convincingly."""
    results = search.search(f'"{name}" {place} official website'.strip(), 6)
    blocked = {registered_domain(d) for d in blocked_domains}
    best: tuple[float, str] | None = None
    for r in results:
        dom = registered_domain(r.url)
        if not dom or dom in blocked or is_directory_domain(r.url, directory_domains):
            continue
        sc = domain_score(name, r.url)
        if sc >= min_score and domain_leftover_ok(name, r.url) and (best is None or sc > best[0]):
            home = re.match(r"(https?://[^/]+)", r.url)
            best = (sc, home.group(1) if home else r.url)
    return best[1] if best else None


def site_matches_company(name: str, site_text: str, city: str = "") -> tuple[bool, bool | None]:
    """After crawling: does the site's own text mention the company's distinctive name words?
    Returns (name_found, city_found). city_found is None when no city is known."""
    text = alnum_key(site_text)
    tokens = distinctive_tokens(name)
    name_ok = bool(tokens) and all(alnum_key(t) in text for t in tokens)
    spellings = _city_spellings(city)
    city_ok = any(s in text for s in spellings) if spellings else None
    return name_ok, city_ok


_CITY_ALIASES = [
    ("bangalore", "bengaluru"), ("mumbai", "bombay"), ("chennai", "madras"), ("kolkata", "calcutta"),
    ("gurgaon", "gurugram"), ("mysore", "mysuru"), ("mangalore", "mangaluru"), ("trichy", "tiruchirappalli"),
    ("pondicherry", "puducherry"), ("baroda", "vadodara"), ("cochin", "kochi"), ("delhi", "newdelhi"),
]


def _city_spellings(city: str) -> set[str]:
    """Every form of the city worth looking for: 'Anna Nagar, Chennai - 600040' also matches 'Madras'."""
    out: set[str] = set()
    for part in re.split(r"[,/()|]|\s-\s", city or ""):
        key = alnum_key(re.sub(r"\d+", " ", part))
        if len(key) < 3:
            continue
        out.add(key)
        for group in _CITY_ALIASES:
            if key in group:
                out.update(group)
    return out
