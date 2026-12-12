"""Normalisation helpers: URLs, domains, company names, phones, scripts."""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import phonenumbers
import tldextract

# Offline: use the bundled public-suffix snapshot, never fetch it at runtime.
_extract = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)

_TRACKING = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "gclid", "fbclid", "ref"}
_LEGAL = {
    "pvt", "private", "ltd", "limited", "llp", "co", "company", "inc", "corp", "corporation",
    "ms", "mfg", "and", "the", "of",
}
# Words that describe the trade, not the business. Many unrelated firms share them, so a match on these
# alone must never be taken as "this is the company's own website".
GENERIC_WORDS = {
    "steel", "steels", "stainless", "utensil", "utensils", "vessel", "vessels", "cookware", "kitchen",
    "kitchenware", "tableware", "household", "hotelware", "brass", "metal", "metals", "traders", "trader",
    "trading", "exports", "export", "exporters", "exporter", "imports", "import", "impex", "industries",
    "industry", "industrial", "enterprises", "enterprise", "works", "manufacturers", "manufacturer",
    "manufacturing", "suppliers", "supplier", "agencies", "agency", "products", "product", "international",
    "india", "indian", "engineering", "stores", "store", "mart", "house", "sons", "brothers", "bros",
    "sri", "shri", "sree", "shree", "new", "group", "global", "corporation",
    "technologies", "technology", "solutions", "services", "software", "fintech", "finance", "financial",
    "capital", "payments",
}


def registered_domain(url_or_host: str) -> str:
    """'https://www.shop.abc-steel.co.in/x' -> 'abc-steel.co.in'. '' when there is no host."""
    s = (url_or_host or "").strip()
    if not s:
        return ""
    if "://" not in s:
        s = "http://" + s
    host = urlsplit(s).hostname or ""
    ext = _extract(host)
    if ext.domain and ext.suffix:
        return f"{ext.domain}.{ext.suffix}".lower()
    return host.lower()


def normalize_url(url: str) -> str:
    """Canonical form for dedupe: lowercase host, no www, no fragment/tracking params, no trailing slash."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    netloc = host + (f":{parts.port}" if parts.port and parts.port not in (80, 443) else "")
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if k.lower() not in _TRACKING])
    path = parts.path.rstrip("/") or ""
    scheme = parts.scheme or "https"
    return urlunsplit((scheme, netloc, path, query, ""))


def normalize_company_name(name: str) -> str:
    """Lowercase, drop bracketed notes, punctuation and legal suffixes ('M/s Sri Ram Steels Pvt. Ltd.' -> 'sri ram steels')."""
    s = re.sub(r"\([^)]*\)", " ", (name or "").lower())  # "(branch)", "(Regd.)", "(P) Ltd" notes
    s = re.sub(r"\bm\s*/\s*s\b\.?", " ", s)  # "M/s" prefix (kept separate so initials M / S survive)
    s = s.replace("&", " and ")
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    tokens = [t for t in s.split() if t not in _LEGAL]
    return " ".join(tokens)


def name_tokens(name: str) -> list[str]:
    """Words of the normalised name; runs of single initials are joined ('J. K. Stainless' -> jk, stainless)."""
    out: list[str] = []
    run = ""
    for t in normalize_company_name(name).split():
        if len(t) == 1:
            run += t
            continue
        if run:
            out.append(run)
            run = ""
        out.append(t)
    if run:
        out.append(run)
    return [t for t in out if len(t) > 1]


def distinctive_tokens(name: str) -> list[str]:
    """Name words that identify THIS business (generic trade words like steel/traders/exports removed).
    Falls back to all words when nothing distinctive is left."""
    toks = name_tokens(name)
    d = [t for t in toks if t not in GENERIC_WORDS]
    return d or toks


def alnum_key(s: str) -> str:
    """Letters+digits only, lowercased. Used for 'does this string literally appear in that text'."""
    return "".join(ch for ch in (s or "").lower() if ch.isalnum())


def normalize_phone(raw: str, region: str = "IN") -> str | None:
    try:
        num = phonenumbers.parse(raw, region)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(num):
        return None
    return phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164)


def dedupe_key(domain: str, name_norm: str, phone: str = "") -> str:
    """Website domain when known, else normalised name + phone."""
    return domain if domain else f"{name_norm}|{phone or ''}"


def is_non_latin(s: str) -> bool:
    return any(ch.isalpha() and ord(ch) > 0x024F for ch in (s or ""))


def non_latin_ratio(s: str) -> float:
    letters = [ch for ch in (s or "") if ch.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for ch in letters if ord(ch) > 0x024F) / len(letters)
