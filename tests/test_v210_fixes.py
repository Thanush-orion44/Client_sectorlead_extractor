"""Regression tests for the fixes made when v2 and patches 2.1-2.10 were consolidated."""
from __future__ import annotations

import csv

from conftest import FakeFetcher

from leadagents.agent1_discovery.query_gen import generate_queries
from leadagents.agent2_extraction.company_site import crawl_company
from leadagents.agent2_extraction.contacts import extract_phones
from leadagents.agent2_extraction.geo import other_state_landline
from leadagents.agent2_extraction.owner import verify_owner
from leadagents.agent2_extraction.site_finder import site_matches_company
from leadagents.fetch import FetchResult
from leadagents.htmlutil import extract_links
from leadagents.output import CsvBackend
from leadagents.output.rows import LEAD_COLS, safe_cell


def test_company_label_does_not_swallow_phone():
    assert [p.e164 for p in extract_phones("Company Phone: 98450 12345")] == ["+919845012345"]
    assert extract_phones("PAN: 98450 12345") == []


def test_new_delhi_is_delhi():
    assert not other_state_landline("+911123456789", "New Delhi")


def test_city_spellings():
    assert site_matches_company("Zeta Pay", "Zeta Pay, Bengaluru", "Bangalore")[1] is True
    assert site_matches_company("Zeta Pay", "Zeta Pay, Madras", "Anna Nagar, Chennai - 600040")[1] is True


def test_owner_needs_whole_words():
    assert not verify_owner("Ram Das", "Founder: our program has a dashboard")
    assert verify_owner("Asha Rao", "Asha writes. " + "x " * 200 + "Asha Rao, Founder")


class _Redirect(FakeFetcher):
    def get(self, url, render_if_thin=False):
        return FetchResult(url, "https://www.indiamart.com/acme/", 200, "<p>98450 12345</p>", ok=True)


def test_redirect_to_directory_yields_nothing():
    site = crawl_company(_Redirect({}), "https://acme.in", banned_domains=frozenset({"indiamart.com"}))
    assert site.pages == []


def test_reset_keeps_other_sectors(tmp_path):
    b = CsvBackend(tmp_path)
    row = dict.fromkeys(LEAD_COLS, "")
    b.append_leads([list((row | {"company": n, "sector": s, "state": "Delhi"}).values())
                    for n, s in (("A", "fintech"), ("B", "steel"))])
    assert b.remove_leads("Fintech", "delhi").exists()
    with b.leads_path.open(encoding="utf-8-sig") as f:
        assert [r["company"] for r in csv.DictReader(f)] == ["B"]


def test_formula_cells_are_neutralised():
    assert safe_cell("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert safe_cell("+91 98450 12345") == "+91 98450 12345"


def test_malformed_link_is_skipped():
    links = extract_links('<a href="http://[bad">x</a><a href="/ok">y</a>', "https://a.in")
    assert [ln.href for ln in links] == ["https://a.in/ok"]


def test_no_llm_call_when_seeds_fill_budget():
    assert len(generate_queries(object(), "fintech", "Delhi", 5)) == 5
