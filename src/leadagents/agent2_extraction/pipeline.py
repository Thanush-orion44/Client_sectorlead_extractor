"""Agent 2: for each approved source, extract companies, find their sites, pull owner/phone/email/LinkedIn."""
from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass, field

from ..config import Settings
from ..db import Database
from ..fetch import Fetcher
from ..htmlutil import member_links, next_page_link
from ..llm.base import LLMClient, LLMError, QuotaExhausted
from ..normalize import alnum_key, dedupe_key, normalize_company_name, registered_domain
from ..search.base import SearchClient, SearchError, SearchQuotaExhausted
from .company_site import crawl_company, extract_site_contacts
from .confidence import confidence
from .contacts import linkedin_search_url
from .geo import other_state_landline
from .indiamart_rules import is_directory_domain, sanitize_directory_company
from .listing import ExtractedCompany, extract_companies
from .owner import llm_owner, regex_owner, relevant_windows
from .site_finder import find_website, site_matches_company
from .translate import translate_names

log = logging.getLogger(__name__)


@dataclass
class _Ctx:
    settings: Settings
    db: Database
    llm: LLMClient
    search: SearchClient
    fetcher: Fetcher
    job_id: int
    sector: str
    state: str
    search_ok: bool = True
    stats: Counter = field(default_factory=Counter)


class SourceRetry(Exception):
    """Temporary trouble (e.g. Gemini 503). The source stays 'approved' so the next run tries it again."""


def _collect_companies(ctx: _Ctx, source_url: str, follow_members: bool = False) -> list[ExtractedCompany]:
    cfg = ctx.settings.extraction
    found: dict[str, ExtractedCompany] = {}
    url: str | None = source_url
    pages = 0
    first_html, first_url = "", source_url
    while url and pages < cfg.max_pages_per_source and len(found) < cfg.max_companies_per_source:
        r = ctx.fetcher.get(url, render_if_thin=True)
        if not r.ok:
            if pages == 0:
                raise RuntimeError(f"source not fetchable: {r.skipped or r.error}")
            break
        try:
            page_companies = extract_companies(ctx.llm, r.html, r.final_url or url, ctx.sector, ctx.state,
                                               ctx.settings.llm.max_input_chars)
        except LLMError as e:
            if pages == 0:
                raise SourceRetry(f"LLM busy/unavailable, will retry next run: {e}") from e
            log.warning("LLM failed on page %d of %s: %s", pages + 1, source_url, e)
            break
        if pages == 0:
            first_html, first_url = r.html, r.final_url or url
        new = [c for c in page_companies if alnum_key(c.name) not in found]
        for c in new:
            found[alnum_key(c.name)] = c
        nxt = next_page_link(r.html, r.final_url or url)
        pages += 1
        if not new or not nxt or nxt == url:
            break
        url = nxt
    if follow_members and cfg.follow_member_links and first_html:
        for murl in member_links(first_html, first_url, cfg.max_member_pages):
            if len(found) >= cfg.max_companies_per_source:
                break
            r = ctx.fetcher.get(murl, render_if_thin=True)
            if not r.ok:
                continue
            try:
                extra = extract_companies(ctx.llm, r.html, r.final_url or murl, ctx.sector, ctx.state,
                                          ctx.settings.llm.max_input_chars)
            except LLMError as e:
                log.warning("member page %s unreadable: %s", murl, e)
                continue
            pages += 1
            for c in extra:
                found.setdefault(alnum_key(c.name), c)
    ctx.stats["source_pages"] += pages
    return list(found.values())


def _search_website(ctx: _Ctx, name: str, place: str) -> str | None:
    if not ctx.search_ok:
        return None
    try:
        return find_website(ctx.search, name, place, ctx.settings.discovery.blocked_domains,
                            ctx.settings.directories.domains)
    except SearchQuotaExhausted:
        ctx.search_ok = False
        log.warning("search quota exhausted; continuing without website lookup")
    except SearchError as e:
        log.warning("website lookup failed for %r: %s", name, e)
    return None


def _linkedin_via_search(ctx: _Ctx, owner: str, company: str) -> str:
    if not (ctx.search_ok and ctx.settings.extraction.linkedin_search and owner):
        return ""
    try:
        results = ctx.search.search(f'site:linkedin.com/in "{owner}" "{company}"', 5)
    except SearchQuotaExhausted:
        ctx.search_ok = False
        return ""
    except SearchError:
        return ""
    for r in results:
        if "linkedin.com/in/" in r.url.lower():
            return r.url.split("?")[0]
    return ""


_LABEL_TAIL = {"manufacturers", "suppliers", "exporters", "dealers", "traders", "wholesalers"}


def _is_category_label(name_norm: str, state: str) -> bool:
    """'tamilnadu stainless steel utensils manufacturers' is a page heading, not a business."""
    toks = name_norm.split()
    state_words = {state.lower().replace(" ", ""), state.lower().split()[0]}
    return len(toks) >= 3 and toks[-1] in _LABEL_TAIL and toks[0] in state_words


def clean_title(title: str) -> str:
    """'GST Partner / CEO' -> 'Partner / CEO': tax-ID labels that sit next to a name are not part of a title."""
    t = re.sub(r"\b(?:GST(?:IN)?|PAN|CIN|TIN|VAT)\b\s*", "", title or "", flags=re.I)
    t = re.sub(r"\bnames?\b", "", t, flags=re.I)          # a table header such as "Partner Name"
    return re.sub(r"\s+", " ", t).strip(" /,-|")


_COMPANY_WORDS = {"solutions", "solution", "technologies", "technology", "tech", "systems", "services", "group",
                  "traders", "stores", "exports", "impex", "industries", "enterprises", "corporation", "company",
                  "limited", "ltd", "pvt", "private", "steel", "steels", "metal", "metals", "works", "infotech",
                  "software", "engineering", "agencies", "marketing", "kitchen", "cookware", "utensils"}


def _owner_is_company_name(owner: str, company: str) -> bool:
    """'Raj Krupa' as owner of 'Raj Krupa Incorporation' is the company name read as a person;
    'Tech Solutions' is a business phrase, not a person."""
    if {t.lower().strip(".,") for t in owner.split()} & _COMPANY_WORDS:
        return True
    o = {t for t in normalize_company_name(owner).split() if t}
    c = {t for t in normalize_company_name(company).split() if t}
    return bool(o) and o <= c


def _process_company(ctx: _Ctx, c: ExtractedCompany, source, is_dir: bool, name_en: str) -> str:
    cfg = ctx.settings
    flags: list[str] = []
    translated_fields: list[str] = []
    name_original = c.name if name_en != c.name else ""
    if name_original:
        translated_fields.append("company")
    name_norm = normalize_company_name(name_en)
    if not name_norm or ctx.db.business_exists(ctx.job_id, name_norm=name_norm):
        return "duplicate"
    if _is_category_label(name_norm, ctx.state):
        return "duplicate"          # a listing heading such as "Tamilnadu Stainless Steel Utensils Manufacturers"

    if is_dir:
        c = ExtractedCompany(**sanitize_directory_company(c.model_dump()))
        flags.append("name_from_directory")
    website = (c.website or "").strip()
    # A listed "website" that is a directory, a social page, or a profile on the source site itself is not
    # the company's own site. Keeping it would attach the wrong contacts and merge unrelated firms as duplicates.
    banned = frozenset(registered_domain(d) for d in
                       (*cfg.directories.domains, *cfg.discovery.blocked_domains))
    if website:
        own_listing = (source["type"] != "manufacturer"
                       and registered_domain(website) == registered_domain(source["url"]))
        if registered_domain(website) in banned or own_listing:
            website = ""
    off_sector = c.relevant is False or c.in_region is False
    if c.relevant is False:
        flags.append("off_sector")          # LLM says it deals in something else: keep the row, spend no searches
    if c.in_region is False:
        flags.append("out_of_state")        # listing places it outside the target state
    if off_sector:
        website = ""
    if not website and not off_sector:
        website = _search_website(ctx, name_en, c.city or ctx.state) or ""
    domain = registered_domain(website) if website else ""
    if domain and ctx.db.business_exists(ctx.job_id, domain=domain):
        return "duplicate"

    contacts = None
    owner = None
    window_text = ""
    quarantine = False
    if website:
        site = crawl_company(ctx.fetcher, website, cfg.extraction.max_pages_per_company, banned)
        window_text = "\n".join(p.text for p in sorted(site.pages, key=lambda p: p.priority))
        name_ok, city_ok = (site_matches_company(name_en, window_text, c.city or "")
                            if site.pages else (True, None))
        if site.pages and not name_ok:
            # The site does not mention this company: it belongs to someone else. Drop everything from it.
            flags.append("site_mismatch")
            website, domain, window_text, site = "", "", "", None
        elif site.pages and city_ok is False:
            flags.append("city_not_on_site")
            if cfg.extraction.strict_city:
                quarantine = True           # likely a namesake elsewhere: keep the URL for a human, withhold contacts
                flags.append("contacts_withheld")
        if site is not None and site.pages and not quarantine:
            contacts = extract_site_contacts(site, cfg.extraction.default_region)
            owner = regex_owner(window_text)
            if owner and _owner_is_company_name(owner.name, name_en):
                owner = None
            if owner is None:
                window = relevant_windows(window_text)
                if window:
                    try:
                        owner = llm_owner(ctx.llm, name_en, window)
                        if owner and _owner_is_company_name(owner.name, name_en):
                            owner = None
                    except LLMError as e:
                        log.warning("owner extraction failed for %s: %s", name_en, e)
                        flags.append("llm_error")
        elif site is not None and not quarantine:
            flags.append("site_unreachable")
    else:
        flags.append("no_website")

    phones = contacts.phones if contacts else []
    # numbers from another state's STD code (e.g. 080 Bangalore for a Chennai firm) are often call-routing
    # or belong to a different company: rank them last and flag the row
    in_state = [p for p in phones if not other_state_landline(p.e164, ctx.state)]
    if phones and len(in_state) < len(phones):
        phones = in_state + [p for p in phones if p not in in_state]
        if not in_state:
            flags.append("phone_other_state")
    emails = contacts.emails if contacts else []
    if not phones:
        flags.append("no_phone")
    if not emails:
        flags.append("no_email")
    if not owner:
        flags.append("no_owner")
    elif owner.translated:
        translated_fields.append("owner")

    owner_name = owner.name if owner else ""
    if owner:
        owner.title = clean_title(owner.title)
    li_url, li_src = "", ""
    if contacts and contacts.linkedin.company:
        li_url, li_src = contacts.linkedin.company, "site"
    elif contacts and contacts.linkedin.people:
        li_url, li_src = contacts.linkedin.people[0], "site"
    if not li_url:
        found = _linkedin_via_search(ctx, owner_name, name_en)
        if found:
            li_url, li_src = found, "search_result"
    if not li_url:
        li_url, li_src = linkedin_search_url(name_en, owner_name), "search_link"
    if li_src != "site":
        flags.append("linkedin_to_verify")

    translated = bool(translated_fields)
    conf = confidence(website=bool(website and contacts), phone=bool(phones), email=bool(emails),
                      owner_method=owner.method if owner else "", linkedin_source=li_src,
                      translated=translated, city_on_site=False if "city_not_on_site" in flags else None)
    if "phone_other_state" in flags:
        conf = min(conf, 0.4)
    if "city_not_on_site" in flags:
        conf = min(conf, 0.3)       # the site never mentions the company's city: probably a namesake
    if off_sector:
        conf = min(conf, 0.1)
    ok = ctx.db.insert_business({
        "job_id": ctx.job_id, "source_id": source["id"],
        "dedupe_key": dedupe_key(domain, name_norm, phones[0].e164 if phones else ""),
        "name": name_en, "name_original": name_original, "name_norm": name_norm,
        "owner": owner_name, "owner_title": owner.title if owner else "",
        "owner_evidence": owner.evidence if owner else "",
        "phone": phones[0].e164 if phones else "",
        "other_phones": "; ".join(p.e164 for p in phones[1:4]),
        "email": emails[0] if emails else "", "other_emails": "; ".join(emails[1:4]),
        "website": website, "domain": domain, "linkedin": li_url, "linkedin_source": li_src,
        "city": c.city or "", "state": ctx.state, "sector": ctx.sector,
        "source_url": source["url"], "source_type": source["type"],
        "translated": int(translated), "translated_fields": ";".join(translated_fields),
        "confidence": conf, "flags": ";".join(flags),
    })
    return "inserted" if ok else "duplicate"


def run_extraction(settings: Settings, db: Database, llm: LLMClient, search: SearchClient, fetcher: Fetcher,
                   sector: str, state: str, limit: int | None = None, dry_run: bool = False) -> dict:
    job_id = db.get_or_create_job(sector, state)
    sources = db.list_sources(job_id, "approved")
    if dry_run:
        return {"job_id": job_id, "approved_sources": [(s["id"], s["url"]) for s in sources], "dry_run": True}

    ctx = _Ctx(settings, db, llm, search, fetcher, job_id, sector, state)
    dir_domains = settings.directories.domains
    stopped = ""
    blocked: dict[str, str] = {}          # domain -> reason, after a site refused us once in this run
    for src in sources:
        if limit and ctx.stats["inserted"] >= limit:
            break
        dom = registered_domain(src["url"])
        if dom in blocked:
            db.set_source_status(src["id"], "failed", f"skipped: {dom} refused us earlier ({blocked[dom]})")
            ctx.stats["sources_failed"] += 1
            continue
        is_dir = is_directory_domain(src["url"], dir_domains)
        if is_dir and settings.directories.mode == "skip":
            db.set_source_status(src["id"], "done", "skipped: directories.mode=skip")
            ctx.stats["sources_skipped"] += 1
            continue
        try:
            companies = _collect_companies(ctx, src["url"], follow_members=not is_dir)
        except QuotaExhausted as e:
            stopped = f"LLM quota exhausted: {e}"
            break
        except SourceRetry as e:
            log.warning("source %s postponed: %s", src["url"], e)
            db.set_source_status(src["id"], "approved", str(e)[:200])
            ctx.stats["sources_postponed"] += 1
            continue
        except Exception as e:  # noqa: BLE001 - one bad source must not stop the run
            log.warning("source %s failed: %s", src["url"], e)
            db.set_source_status(src["id"], "failed", str(e)[:200])
            ctx.stats["sources_failed"] += 1
            if "http_403" in str(e) or "http_429" in str(e):
                blocked[dom] = "http_403" if "403" in str(e) else "http_429"   # don't hammer a site that said no
            continue

        companies = companies[: settings.extraction.max_companies_per_source]
        translations = translate_names(llm, [c.name for c in companies])
        finished = True
        failed = 0
        for c in companies:
            if limit and ctx.stats["inserted"] >= limit:
                finished = False
                break
            try:
                result = _process_company(ctx, c, src, is_dir, translations.get(c.name, c.name))
            except QuotaExhausted as e:
                stopped = f"LLM quota exhausted: {e}"
                finished = False
                break
            except Exception as e:  # noqa: BLE001
                log.warning("company %r failed: %s", c.name, e)
                ctx.stats["companies_failed"] += 1
                failed += 1
                continue
            ctx.stats[result] += 1
        if finished:
            db.set_source_status(src["id"], "done", f"{len(companies)} companies" + (f", {failed} failed" if failed else ""))
            ctx.stats["sources_done"] += 1
        if stopped:
            break

    out = {"job_id": job_id, **dict(ctx.stats), "stopped_reason": stopped}
    if stopped:
        out["hint"] = "Progress is saved. Re-run `extract` later (e.g. after the daily quota resets) to continue."
    return out
