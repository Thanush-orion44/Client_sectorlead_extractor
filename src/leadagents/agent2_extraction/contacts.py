"""Deterministic contact extraction (no LLM): phones, emails, LinkedIn URLs."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import quote, unquote

import phonenumbers

from ..normalize import registered_domain

# ---- emails ---------------------------------------------------------------
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_OBF = [
    (re.compile(r"\s*[\[\(\{]\s*at\s*[\]\)\}]\s*", re.I), "@"),
    (re.compile(r"\s*[\[\(\{]\s*dot\s*[\]\)\}]\s*", re.I), "."),
]
_JUNK_DOMAINS = {"example.com", "domain.com", "email.com", "sentry.io", "wixpress.com", "yourdomain.com",
                 "sentry-next.wixpress.com", "mysite.com", "test.com"}
_JUNK_LOCAL = {"you", "name", "user", "yourname", "your", "email", "example", "username", "someone"}
_IMG_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".css", ".js")


def _deobfuscate(text: str) -> str:
    for rx, repl in _OBF:
        text = rx.sub(repl, text)
    return text


def extract_emails(text: str, mailto_links: list[str] | None = None, site_domain: str = "") -> list[str]:
    cands: list[str] = []
    for href in mailto_links or []:
        addr = unquote(href[len("mailto:"):]).split("?")[0]
        cands.extend(a.strip() for a in addr.split(",") if a.strip())
    cands.extend(m.group(0) for m in EMAIL_RE.finditer(_deobfuscate(text or "")))
    seen: dict[str, None] = {}
    for c in cands:
        e = c.strip().strip(".,;:").lower()
        if not EMAIL_RE.fullmatch(e):
            continue
        local, _, dom = e.partition("@")
        if dom in _JUNK_DOMAINS or local in _JUNK_LOCAL or e.endswith(_IMG_EXT):
            continue
        seen.setdefault(e, None)
    emails = list(seen)
    if site_domain:  # company-domain addresses first (stable otherwise)
        emails.sort(key=lambda e: 0 if registered_domain(e.split("@")[1]) == site_domain else 1)
    return emails


# ---- phones ---------------------------------------------------------------
# whole words only: a plain substring test drops numbers after "Company" (pan) or "Medicine" (cin)
_PHONE_CONTEXT_SKIP = re.compile(r"\b(?:gst(?:in)?|cin|pan|fax|iec|udyam|tin\s*no|reg(?:n|istration)?\.?\s*no)\b")


@dataclass
class Phone:
    e164: str
    kind: str  # mobile | landline | tollfree | other
    from_tel: bool = False


def _kind(num: phonenumbers.PhoneNumber) -> str:
    t = phonenumbers.number_type(num)
    if t in (phonenumbers.PhoneNumberType.MOBILE, phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE):
        return "mobile"
    if t == phonenumbers.PhoneNumberType.FIXED_LINE:
        return "landline"
    if t in (phonenumbers.PhoneNumberType.TOLL_FREE, phonenumbers.PhoneNumberType.SHARED_COST):
        return "tollfree"
    return "other"


def extract_phones(text: str, tel_links: list[str] | None = None, region: str = "IN") -> list[Phone]:
    found: dict[str, Phone] = {}

    def add(raw: str, from_tel: bool) -> None:
        try:
            num = phonenumbers.parse(raw, region)
        except phonenumbers.NumberParseException:
            return
        if not phonenumbers.is_valid_number(num):
            return
        e164 = phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164)
        if e164 in found:
            found[e164].from_tel = found[e164].from_tel or from_tel
        else:
            found[e164] = Phone(e164, _kind(num), from_tel)

    for href in tel_links or []:
        add(unquote(href[len("tel:"):]), True)
    text = text or ""
    for m in phonenumbers.PhoneNumberMatcher(text, region, leniency=phonenumbers.Leniency.VALID):
        ctx = text[max(0, m.start - 14):m.start].lower()
        if _PHONE_CONTEXT_SKIP.search(ctx):
            continue
        add(m.raw_string, False)
    return rank_phones(list(found.values()))


def rank_phones(phones: list[Phone]) -> list[Phone]:
    """Toll-free last; numbers behind tel: links first; otherwise keep page order."""
    indexed = list(enumerate(phones))
    indexed.sort(key=lambda ip: (ip[1].kind == "tollfree", not ip[1].from_tel, ip[0]))
    return [p for _, p in indexed]


# ---- LinkedIn -------------------------------------------------------------
LINKEDIN_RE = re.compile(
    r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/(company|in|showcase|school)/([A-Za-z0-9\-_%.]+)", re.I
)


@dataclass
class LinkedInHits:
    company: str = ""
    people: list[str] = field(default_factory=list)


def extract_linkedin(urls_or_text: list[str]) -> LinkedInHits:
    hits = LinkedInHits()
    for blob in urls_or_text:
        for m in LINKEDIN_RE.finditer(blob):
            kind, slug = m.group(1).lower(), m.group(2).rstrip("/.")
            if slug.lower() in {"linkedin", "share", "login"}:
                continue
            url = f"https://www.linkedin.com/{kind}/{slug}"
            if kind in ("company", "showcase", "school"):
                hits.company = hits.company or url
            elif url not in hits.people:
                hits.people.append(url)
    return hits


def linkedin_search_url(company: str, owner: str = "") -> str:
    """Manual-check link: people search when the owner is known, else company search."""
    if owner:
        return "https://www.linkedin.com/search/results/people/?keywords=" + quote(f"{owner} {company}")
    return "https://www.linkedin.com/search/results/companies/?keywords=" + quote(company)
