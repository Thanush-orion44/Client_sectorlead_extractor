"""Offline end-to-end: Agent 1 -> review gate -> Agent 2 -> CSV, all with fakes and saved HTML."""
import csv

from conftest import FakeFetcher, FakeLLM, FakeSearch, fx

from leadagents.agent1_discovery import run_discovery
from leadagents.agent2_extraction import run_extraction
from leadagents.output import CsvBackend, export_leads, export_sources, sync_review
from leadagents.output.rows import LEAD_COLS
from leadagents.search.base import SearchResult

ASSOC = "https://tnsua.org/members"


def _llm():
    def queries(_):
        return {"queries": ["steel utensil makers Coimbatore forum"]}

    def classify(prompt):
        items = []
        for n, line in enumerate(ln for ln in prompt.splitlines() if ln[:2].rstrip(". ").isdigit()):
            t = "association" if "tnsua" in line else "directory" if "indiamart" in line else "other"
            items.append({"id": n, "type": t, "relevance": 9 if t != "other" else 1, "reason": "test"})
        return {"items": items}

    def companies(prompt):
        if "Members page 2" in prompt.split("LINKS")[0]:
            return {"companies": [{"name": "Kaveri Cookware Co.", "city": "Trichy"}]}
        return {"companies": [
            {"name": "Sri Lakshmi Steel Works", "website": "https://www.lakshmisteel.in", "city": "Chennai"},
            {"name": "Murugan Utensils Pvt. Ltd.", "city": "Madurai"},
            {"name": "ஸ்ரீ கணபதி ஸ்டீல்ஸ்", "city": "Salem"},
            {"name": "Sri Lakshmi Steel Works (branch)", "city": "Chennai"},
            {"name": "Totally Invented Co", "city": "Nowhere"},   # not on the page -> must be dropped
        ]}

    def translate(_):
        return {"items": [{"original": "ஸ்ரீ கணபதி ஸ்டீல்ஸ்", "english": "Sri Ganapathi Steels"}]}

    def owner(prompt):
        if "Murugan Selvam" in prompt:   # a sensible model reads the sentence on the page
            return {"owner_name": "Murugan Selvam", "title": "Proprietor", "evidence": "led by Mr. Murugan Selvam"}
        return {"owner_name": "Ravi Shankar", "title": "Founder", "evidence": "made up"}  # hallucination

    return FakeLLM({"QueryList": queries, "_Batch": classify, "CompanyList": companies,
                    "_Out": translate, "_OwnerOut": owner})


def _search():
    return FakeSearch({
        "site:linkedin.com/in": [SearchResult("Murugan Selvam", "https://in.linkedin.com/in/murugan-selvam-1?x=1", "")],
        "steel utensils": [
            SearchResult("TN Steel Utensils Association members", ASSOC, "member directory Tamil Nadu"),
            SearchResult("Steel utensils Tamil Nadu - IndiaMART", "https://dir.indiamart.com/x", "suppliers"),
            SearchResult("Facebook group", "https://facebook.com/groups/steel", "x"),
        ],
        '"Murugan Utensils': [SearchResult("Murugan Utensils - Madurai", "https://www.muruganutensils.com/en/", "")],
        '"Sri Ganapathi': [], '"Kaveri': [],
    })


def _pages():
    return {
        ASSOC: fx("assoc.html"), "https://tnsua.org/members?page=2": fx("assoc2.html"),
        "https://www.lakshmisteel.in": fx("lakshmi_home.html"),
        "https://www.lakshmisteel.in/about": fx("lakshmi_about.html"),
        "https://www.lakshmisteel.in/contact-us": fx("lakshmi_contact.html"),
        "https://www.muruganutensils.com": fx("murugan_home.html"),
        "https://www.muruganutensils.com/contact": fx("murugan_contact.html"),
        "https://www.muruganutensils.com/team": fx("murugan_team.html"),
    }


def test_full_pipeline(settings, db, tmp_path):
    llm, search, fetcher = _llm(), _search(), FakeFetcher(_pages())
    backend = CsvBackend(tmp_path / "out")

    # ---- Agent 1 ----
    res = run_discovery(settings, db, llm, search, "steel utensils", "Tamil Nadu", max_queries=3)
    job = res["job_id"]
    urls = {s["url"]: s for s in db.list_sources(job)}
    assert ASSOC in urls and urls[ASSOC]["status"] == "pending_review"
    assert not any("facebook" in u for u in urls)                       # blocked domain never stored
    export_sources(db, backend, job)

    # ---- human review: approve the association only (edit the CSV like a user would) ----
    path = backend.sources_path
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig")))
    for r in rows:
        r["approve"] = "Y" if r["url"] == ASSOC else "N"
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    counts = sync_review(db, backend, job)
    assert counts["approved"] == 1 and counts["rejected"] >= 1

    # re-exporting must not wipe the Y/N marks
    export_sources(db, backend, job)
    assert any(r["approve"] == "Y" for r in csv.DictReader(path.open(encoding="utf-8-sig")))

    # ---- Agent 2 ----
    out = run_extraction(settings, db, llm, search, fetcher, "steel utensils", "Tamil Nadu")
    assert out["stopped_reason"] == ""
    biz = {b["name"]: b for b in db.list_businesses(job)}

    assert "Totally Invented Co" not in biz                              # hallucinated company dropped
    lak = biz["Sri Lakshmi Steel Works"]
    assert lak["phone"] == "+919845012345" and lak["email"] == "sales@lakshmisteel.in"
    assert lak["owner"] == "Ramesh Kumar" and lak["owner_title"].lower().startswith("managing")
    assert lak["linkedin"] == "https://www.linkedin.com/company/sri-lakshmi-steel" and lak["linkedin_source"] == "site"
    assert "+914423456789" in lak["other_phones"]
    assert "GST" not in lak["other_phones"]

    mur = biz["Murugan Utensils Pvt. Ltd."]
    assert mur["website"] == "https://www.muruganutensils.com"           # found via search, homepage only
    assert mur["email"] == "info@muruganutensils.com" and mur["phone"] == "+914522345678"
    assert mur["owner"] == "Murugan Selvam"
    assert mur["linkedin"] == "https://in.linkedin.com/in/murugan-selvam-1" and mur["linkedin_source"] == "search_result"

    gan = biz["Sri Ganapathi Steels"]                                    # translated + flagged
    assert gan["translated"] == 1 and gan["name_original"] == "ஸ்ரீ கணபதி ஸ்டீல்ஸ்" and "company" in gan["translated_fields"]
    assert gan["website"] == "" and "no_website" in gan["flags"] and gan["linkedin_source"] == "search_link"
    assert gan["linkedin"].startswith("https://www.linkedin.com/search/results/companies")

    assert "Kaveri Cookware Co." in biz                                  # pagination followed
    # LLM owner guess "Ravi Shankar" was never on any page, so it must not appear anywhere
    assert all(b["owner"] != "Ravi Shankar" for b in biz.values())

    # duplicate: same company listed twice is stored once
    assert sum(1 for n in biz if n.startswith("Sri Lakshmi Steel Works")) == 1

    # ---- output ----
    assert export_leads(db, backend, job) == len(biz)
    assert export_leads(db, backend, job) == 0                          # idempotent
    rows = list(csv.DictReader(backend.leads_path.open(encoding="utf-8-sig")))
    assert list(rows[0].keys()) == LEAD_COLS
    assert next(r for r in rows if r["company"] == "Sri Ganapathi Steels")["translated"] == "yes"
    assert db.get_source(db.list_sources(job, "done")[0]["id"]) is not None


def test_directory_name_only_policy(settings, db):
    """IndiaMART-style source: names kept, but the directory's phone/site/profile never used."""
    src_url = "https://www.indiamart.com/tn-steel/"
    job = db.get_or_create_job("steel utensils", "Tamil Nadu")
    sid, _ = db.upsert_source(job, src_url, "indiamart.com", "t", "", "directory", 0.9, "")
    db.set_source_status(sid, "approved")
    html = "<html><body><h2>Sri Lakshmi Steel Works</h2><p>Call 9876543210 (IndiaMART number)</p></body></html>"

    llm = FakeLLM({
        "CompanyList": lambda _: {"companies": [
            {"name": "Sri Lakshmi Steel Works", "website": "https://www.indiamart.com/lakshmi/", "city": "Chennai"}]},
        "_OwnerOut": lambda _: {"owner_name": None},
    })
    search = FakeSearch({'"Sri Lakshmi': [
        SearchResult("Sri Lakshmi - IndiaMART", "https://www.indiamart.com/lakshmi/", ""),   # directory hit: ignored
    ]})
    run_extraction(settings, db, llm, search, FakeFetcher({src_url: html}), "steel utensils", "Tamil Nadu")
    b = db.list_businesses(job)[0]
    assert b["name"] == "Sri Lakshmi Steel Works"
    assert b["phone"] == "" and b["website"] == "" and "name_from_directory" in b["flags"]
    assert "9876543210" not in "".join(str(v) for v in dict(b).values())


def test_directories_skip_mode(settings, db):
    settings.directories.mode = "skip"
    job = db.get_or_create_job("steel utensils", "Tamil Nadu")
    sid, _ = db.upsert_source(job, "https://www.indiamart.com/x", "indiamart.com", "", "", "directory", 0.9, "")
    db.set_source_status(sid, "approved")
    out = run_extraction(settings, db, FakeLLM({}), FakeSearch(), FakeFetcher({}), "steel utensils", "Tamil Nadu")
    assert out["sources_skipped"] == 1 and db.list_businesses(job) == []


def test_resume_after_quota_exhaustion(settings, db):
    from leadagents.llm.base import QuotaExhausted

    job = db.get_or_create_job("steel utensils", "Tamil Nadu")
    sid, _ = db.upsert_source(job, ASSOC, "tnsua.org", "", "", "association", 0.9, "")
    db.set_source_status(sid, "approved")

    def boom(_):
        raise QuotaExhausted("daily quota")

    class Boom(FakeLLM):
        def complete_json(self, system, prompt, schema, repair_attempts=1):
            raise QuotaExhausted("daily quota")

    out = run_extraction(settings, db, Boom({}), FakeSearch(), FakeFetcher(_pages()), "steel utensils", "Tamil Nadu")
    assert "quota" in out["stopped_reason"].lower() and "hint" in out
    assert db.get_source(sid)["status"] == "approved"                   # untouched -> resumes next run


def test_interrupted_discovery_does_not_lose_queries(settings, db):
    """Queries must be marked done only after their results are stored, so a crash mid-run loses nothing."""
    import pytest

    class Crash(FakeLLM):
        def complete_json(self, system, prompt, schema, repair_attempts=1):
            if schema.__name__ == "_Batch":
                raise KeyboardInterrupt            # e.g. user presses Ctrl+C during classification
            return super().complete_json(system, prompt, schema, repair_attempts)

    llm = Crash({"QueryList": lambda _: {"queries": []}})
    search = FakeSearch({"steel utensils": [SearchResult("Assoc members", ASSOC, "member directory")]})
    with pytest.raises(KeyboardInterrupt):
        run_discovery(settings, db, llm, search, "steel utensils", "Tamil Nadu", max_queries=3)
    job = db.get_or_create_job("steel utensils", "Tamil Nadu")
    assert not any(db.query_done(job, q) for q in search.queries)     # nothing marked done
    assert db.list_sources(job) == []

    # next run, working LLM: the same queries run again and the source is stored
    llm2 = _llm()
    res = run_discovery(settings, db, llm2, FakeSearch(search.table), "steel utensils", "Tamil Nadu", max_queries=3)
    assert res["queries_skipped"] == 0 and any(s["url"] == ASSOC for s in db.list_sources(job))
    res2 = run_discovery(settings, db, llm2, FakeSearch(search.table), "steel utensils", "Tamil Nadu", max_queries=3)
    assert res2["queries_skipped"] == res["queries_run"]               # now they are skipped


def test_off_sector_company_is_flagged_and_spends_no_search(settings, db):
    src_url = "https://tnsua.org/members"
    job = db.get_or_create_job("steel utensils", "Tamil Nadu")
    sid, _ = db.upsert_source(job, src_url, "tnsua.org", "t", "", "association", 0.9, "")
    db.set_source_status(sid, "approved")
    html = "<html><body><p>Chola Tent Works, Coimbatore</p><p>Sri Lakshmi Steel Works, Chennai</p></body></html>"
    llm = FakeLLM({"CompanyList": lambda _: {"companies": [
        {"name": "Chola Tent Works", "city": "Coimbatore", "relevant": False},
        {"name": "Sri Lakshmi Steel Works", "city": "Chennai", "relevant": True}]},
        "_OwnerOut": lambda _: {"owner_name": None}})
    search = FakeSearch()
    run_extraction(settings, db, llm, search, FakeFetcher({src_url: html}), "steel utensils", "Tamil Nadu")
    biz = {b["name"]: b for b in db.list_businesses(job)}
    assert "off_sector" in biz["Chola Tent Works"]["flags"] and biz["Chola Tent Works"]["confidence"] <= 0.1
    assert not any("Chola" in q for q in search.queries)
    assert "off_sector" not in biz["Sri Lakshmi Steel Works"]["flags"]


def test_directory_rows_keep_the_off_sector_verdict(settings, db):
    src_url = "https://www.indiamart.com/tn-steel/"
    job = db.get_or_create_job("steel utensils", "Tamil Nadu")
    sid, _ = db.upsert_source(job, src_url, "indiamart.com", "t", "", "directory", 0.9, "")
    db.set_source_status(sid, "approved")
    html = "<html><body><h2>Dhanlaxmi Steel Railing</h2><p>Chennai</p></body></html>"
    llm = FakeLLM({"CompanyList": lambda _: {"companies": [
        {"name": "Dhanlaxmi Steel Railing", "city": "Chennai", "relevant": False}]}})
    search = FakeSearch()
    run_extraction(settings, db, llm, search, FakeFetcher({src_url: html}), "steel utensils", "Tamil Nadu")
    b = db.list_businesses(job)[0]
    assert "off_sector" in b["flags"] and "name_from_directory" in b["flags"] and not search.queries


def test_site_that_refuses_us_is_not_retried_for_other_sources(settings, db):
    from leadagents.fetch.http import FetchResult

    job = db.get_or_create_job("steel utensils", "Tamil Nadu")
    ids = []
    for i in range(3):
        sid, _ = db.upsert_source(job, f"https://justdial.com/c/{i}", "justdial.com", "t", "", "directory", 0.9, "")
        db.set_source_status(sid, "approved")
        ids.append(sid)

    class Refusing(FakeFetcher):
        def get(self, url, render_if_thin=False):
            self.calls = getattr(self, "calls", 0) + 1
            return FetchResult(url, status=403, error="http_403")

    f = Refusing({})
    out = run_extraction(settings, db, FakeLLM({}), FakeSearch(), f, "steel utensils", "Tamil Nadu")
    assert f.calls == 1 and out["sources_failed"] == 3
    assert "refused us earlier" in db.get_source(ids[2])["note"]


def test_builtin_directory_domains_are_always_included(tmp_path):
    from leadagents.config import load_settings

    (tmp_path / "config.yaml").write_text("directories:\n  domains: [indiamart.com]\n")
    s = load_settings(tmp_path / "config.yaml")
    assert "infoisinfo.co.in" in s.directories.domains and "indiamart.com" in s.directories.domains


def test_out_of_state_listing_is_flagged_and_llm_503_postpones_source(settings, db):
    from leadagents.llm.base import LLMError

    src_url = "https://www.indiamart.com/tn-steel/"
    job = db.get_or_create_job("steel utensils", "Tamil Nadu")
    sid, _ = db.upsert_source(job, src_url, "indiamart.com", "t", "", "directory", 0.9, "")
    db.set_source_status(sid, "approved")
    html = "<html><body><p>Anax Impex, Rajkot</p></body></html>"
    llm = FakeLLM({"CompanyList": lambda _: {"companies": [
        {"name": "Anax Impex", "city": "Rajkot", "relevant": True, "in_region": False}]}})
    search = FakeSearch()
    run_extraction(settings, db, llm, search, FakeFetcher({src_url: html}), "steel utensils", "Tamil Nadu")
    b = db.list_businesses(job)[0]
    assert "out_of_state" in b["flags"] and b["confidence"] <= 0.1 and not search.queries

    class Busy(FakeLLM):
        def complete_json(self, system, prompt, schema, repair_attempts=1):
            raise LLMError("503 server error")

    sid2, _ = db.upsert_source(job, "https://www.indiamart.com/other/", "indiamart.com", "t", "", "directory", 0.9, "")
    db.set_source_status(sid2, "approved")
    out = run_extraction(settings, db, Busy({}), FakeSearch(),
                         FakeFetcher({"https://www.indiamart.com/other/": html}), "steel utensils", "Tamil Nadu")
    assert out["sources_postponed"] == 1 and db.get_source(sid2)["status"] == "approved"


def test_site_without_the_listed_city_keeps_url_but_withholds_contacts(settings, db):
    src_url = "https://tnsua.org/members"
    job = db.get_or_create_job("steel utensils", "Tamil Nadu")
    sid, _ = db.upsert_source(job, src_url, "tnsua.org", "t", "", "association", 0.9, "")
    db.set_source_status(sid, "approved")
    assoc = "<html><body><p>Kaveri Steel Works, Salem</p></body></html>"
    llm = FakeLLM({"CompanyList": lambda _: {"companies": [{"name": "Kaveri Steel Works", "city": "Salem"}]},
                   "_OwnerOut": lambda _: {"owner_name": None}})
    search = FakeSearch({'"Kaveri': [SearchResult("Kaveri Steel Works", "https://www.kaveristeel.com/", "")]})
    pages = {src_url: assoc, "https://www.kaveristeel.com": "<html><body>Kaveri Steel Works, Pune. "
                                                          "Call 9876543210 <a href='/contact'>Contact</a></body></html>",
             "https://www.kaveristeel.com/contact": "<html><body>Kaveri Steel Works Pune 020 2692 9304</body></html>"}
    run_extraction(settings, db, llm, search, FakeFetcher(pages), "steel utensils", "Tamil Nadu")
    b = db.list_businesses(job)[0]
    assert b["website"] == "https://www.kaveristeel.com" and "contacts_withheld" in b["flags"]
    assert b["phone"] == "" and b["email"] == "" and b["owner"] == ""


def test_association_home_page_links_to_member_list(settings, db):
    from leadagents.htmlutil import member_links

    home = ('<a href="/about">About us</a><a href="/members">Our Members</a><a href="/join">Join us</a>'
            '<a href="https://facebook.com/x">fb</a><a href="/member-directory.pdf">Directory</a>')
    login = '<a href="/login_member?return=x">Members area</a>'
    assert member_links(login, "https://isska.in/") == []                      # never follow a login wall
    assert member_links(home, "https://isska.in/") == ["https://isska.in/members", "https://isska.in/member-directory.pdf"]

    src_url = "https://isska.in/"
    job = db.get_or_create_job("steel utensils", "Tamil Nadu")
    sid, _ = db.upsert_source(job, src_url, "isska.in", "t", "", "association", 0.9, "")
    db.set_source_status(sid, "approved")

    def companies(prompt):
        return {"companies": [{"name": "Sri Lakshmi Steel Works", "city": "Chennai"}]} \
            if "Sri Lakshmi Steel Works" in prompt.split("LINKS")[0] else {"companies": []}

    llm = FakeLLM({"CompanyList": companies, "_OwnerOut": lambda _: {"owner_name": None}})
    pages = {src_url: "<html><body>" + home + "</body></html>",
             "https://isska.in/members": "<html><body><p>Sri Lakshmi Steel Works, Chennai</p></body></html>",
             "https://isska.in/member-directory.pdf": "<html><body>nothing</body></html>"}
    run_extraction(settings, db, llm, FakeSearch(), FakeFetcher(pages), "steel utensils", "Tamil Nadu")
    assert [b["name"] for b in db.list_businesses(job)] == ["Sri Lakshmi Steel Works"]
