"""Directory policy (IndiaMART and similar).

These sites re-route phone numbers and restrict bulk scraping, so by policy we only ever take a
*company name* (+ city) from them, never phones, emails or the directory's own storefront URL.
Owner/phone/email/website must come from the company's own website. Set directories.mode: skip
in config.yaml to ignore directory sources completely.
"""
from __future__ import annotations

from ..normalize import registered_domain


def is_directory_domain(url_or_domain: str, directory_domains) -> bool:
    d = registered_domain(url_or_domain)
    return bool(d) and d in {registered_domain(x) for x in directory_domains}


def sanitize_directory_company(company: dict) -> dict:
    """Keep only name + city for companies listed on a directory page."""
    return {
        "name": company.get("name", ""),
        "city": company.get("city") or "",
        "website": "",
        "profile_url": "",
        "in_region": company.get("in_region"),
        "relevant": company.get("relevant"),     # the LLM's in-sector verdict is not directory data: keep it
    }
