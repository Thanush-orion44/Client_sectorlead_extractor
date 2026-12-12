"""Extract company names from a source page (association/directory/forum/consultancy) with the LLM,
then verify every item against the page so nothing invented survives."""
from __future__ import annotations

import logging

from pydantic import BaseModel

from ..htmlutil import chunk_text, extract_links, visible_text
from ..llm.base import LLMClient
from ..normalize import alnum_key, registered_domain

log = logging.getLogger(__name__)


class ExtractedCompany(BaseModel):
    name: str
    website: str | None = None
    city: str | None = None
    profile_url: str | None = None
    relevant: bool | None = None   # LLM's view: does it make/sell the target product?
    in_region: bool | None = None  # LLM's view: is the listing's own location inside the target region?


class CompanyList(BaseModel):
    companies: list[ExtractedCompany] = []


_SYSTEM = (
    "You read a web page that lists or mentions businesses (member directory, association page, B2B "
    "directory, forum, consultancy client list) and extract the BUSINESSES that make, supply or provide the "
    "target product or service in the target region. Rules: use only names that literally appear in the text; do not invent; "
    "skip the page owner's own navigation/branding unless it is itself a relevant business; skip people, "
    "events and generic words. 'website' = the company's own site URL only if it appears in the provided "
    "links; 'profile_url' = a link to that company's profile page on this same site if provided; 'city' only "
    "if shown. Names may be in any Indian language; copy them exactly as written. "
    "'relevant' = true if the business makes, sells or provides the target product or service (or clearly belongs to that "
    "trade), false if the text shows it deals in something else (tents, railings, food, software...); "
    "null if unclear. 'in_region' = false if the listing shows the business is located OUTSIDE the target "
    "region (another state), true if inside, null if no location is shown. "
    'Reply as JSON: {"companies": [{"name": str, "website": str|null, "city": str|null, '
    '"profile_url": str|null, "relevant": bool|null, "in_region": bool|null}]}'
)


def _link_block(links, base_domain: str, limit: int = 150) -> str:
    lines = []
    for ln in links:
        if ln.href.lower().startswith(("mailto:", "tel:")) or not ln.text or len(ln.text) > 90:
            continue
        lines.append(f"{ln.text} -> {ln.href}")
        if len(lines) >= limit:
            break
    return "\n".join(lines)


def extract_companies(llm: LLMClient, html: str, url: str, sector: str, state: str,
                      max_chars: int = 12000, max_chunks: int = 3) -> list[ExtractedCompany]:
    text = visible_text(html)
    links = extract_links(html, url)
    base_domain = registered_domain(url)
    link_keys = {ln.href.rstrip("/").lower() for ln in links}
    link_domains = {registered_domain(ln.href) for ln in links if ln.href.startswith("http")}
    text_key = alnum_key(text)
    link_block = _link_block(links, base_domain)

    found: dict[str, ExtractedCompany] = {}
    for chunk in chunk_text(text, max_chars, max_chunks):
        prompt = (f"Target sector: {sector}\nTarget region: {state}, India\nPage: {url}\n\n"
                  f"PAGE TEXT:\n{chunk}\n\nLINKS (text -> url):\n{link_block}")
        result = llm.complete_json(_SYSTEM, prompt, CompanyList)
        for c in result.companies:
            name = " ".join((c.name or "").split())
            if len(name) < 3 or alnum_key(name) not in text_key:  # not literally on the page -> drop
                continue
            website = (c.website or "").strip() or None
            if website and (website.rstrip("/").lower() not in link_keys
                            and registered_domain(website) not in link_domains):
                website = None
            profile = (c.profile_url or "").strip() or None
            if profile and profile.rstrip("/").lower() not in link_keys:
                profile = None
            key = alnum_key(name)
            found.setdefault(key, ExtractedCompany(name=name, website=website,
                                                    city=(c.city or None), profile_url=profile,
                                                    relevant=c.relevant, in_region=c.in_region))
    return list(found.values())
