"""Crawl a company's own website: homepage + contact/about/team pages, then pull contacts from them."""
from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlsplit

from ..fetch import Fetcher
from ..htmlutil import Link, extract_links, mailto_hrefs, tel_hrefs, visible_text
from ..normalize import normalize_url, registered_domain
from .contacts import LinkedInHits, Phone, extract_emails, extract_linkedin, extract_phones, rank_phones

_HINTS = [("contact", 0), ("reach", 0), ("about", 1), ("who-we-are", 1), ("our-story", 1), ("company", 2),
          ("profile", 2), ("team", 2), ("management", 2), ("leadership", 2), ("director", 2),
          ("founder", 2), ("message", 3)]


@dataclass
class SitePage:
    url: str
    html: str
    text: str
    links: list[Link]
    priority: int = 9


@dataclass
class SiteData:
    website: str
    pages: list[SitePage] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def pick_links(links: list[Link], base_domain: str, home_url: str, max_n: int) -> list[tuple[int, str]]:
    picked: dict[str, int] = {}
    home_key = normalize_url(home_url)
    for ln in links:
        if ln.href.lower().startswith(("mailto:", "tel:")) or registered_domain(ln.href) != base_domain:
            continue
        hay = (urlsplit(ln.href).path + " " + ln.text).lower()
        pri = min((p for h, p in _HINTS if h in hay), default=None)
        key = normalize_url(ln.href)
        if pri is None or key == home_key:
            continue
        picked[ln.href] = min(pri, picked.get(ln.href, 9))
    ordered = sorted(picked.items(), key=lambda kv: kv[1])
    seen: set[str] = set()
    out: list[tuple[int, str]] = []
    for href, pri in ordered:
        k = normalize_url(href)
        if k in seen:
            continue
        seen.add(k)
        out.append((pri, href))
        if len(out) >= max_n:
            break
    return out


def crawl_company(fetcher: Fetcher, website: str, max_pages: int = 4,
                  banned_domains: frozenset[str] = frozenset()) -> SiteData:
    site = SiteData(website)
    home = fetcher.get(website, render_if_thin=True)
    if not home.ok:
        site.errors.append(f"home:{home.skipped or home.error}")
        return site
    base_domain = registered_domain(home.final_url or website)
    if base_domain in banned_domains:       # e.g. the "company site" forwards to an IndiaMART storefront
        site.errors.append(f"home:redirects_to_{base_domain}")
        return site
    links = extract_links(home.html, home.final_url or website)
    site.pages.append(SitePage(home.final_url or website, home.html, visible_text(home.html), links, 5))
    for pri, href in pick_links(links, base_domain, home.final_url or website, max_pages - 1):
        r = fetcher.get(href)
        if not r.ok:
            site.errors.append(f"{href}:{r.skipped or r.error}")
            continue
        if registered_domain(r.final_url or href) in banned_domains:
            continue
        site.pages.append(SitePage(r.final_url or href, r.html, visible_text(r.html),
                                   extract_links(r.html, r.final_url or href), pri))
    return site


@dataclass
class SiteContacts:
    phones: list[Phone]
    emails: list[str]
    linkedin: LinkedInHits


def extract_site_contacts(site: SiteData, region: str = "IN") -> SiteContacts:
    """Contact page first, then others, so the primary number/email is the one on the contact page."""
    domain = registered_domain(site.website)
    pages = sorted(site.pages, key=lambda p: p.priority)
    phones: dict[str, Phone] = {}
    emails: list[str] = []
    li = LinkedInHits()
    for p in pages:
        for ph in extract_phones(p.text, tel_hrefs(p.links), region):
            phones.setdefault(ph.e164, ph)
        for e in extract_emails(p.text, mailto_hrefs(p.links), domain):
            if e not in emails:
                emails.append(e)
        hits = extract_linkedin([ln.href for ln in p.links] + [p.html])
        li.company = li.company or hits.company
        for person in hits.people:
            if person not in li.people:
                li.people.append(person)
    return SiteContacts(rank_phones(list(phones.values())), emails, li)
