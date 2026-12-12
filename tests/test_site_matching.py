"""Regression tests from the first live run: unrelated sites must never be attached to a company."""
from conftest import FakeFetcher, FakeLLM, FakeSearch

from leadagents.agent2_extraction.confidence import confidence
from leadagents.agent2_extraction.pipeline import run_extraction
from leadagents.agent2_extraction.site_finder import domain_score, find_website, site_matches_company
from leadagents.normalize import distinctive_tokens, name_tokens, normalize_company_name
from leadagents.search.base import SearchResult

BLOCK, DIRS = ["facebook.com"], ["tradeindia.com", "indiamart.com"]


def _find(name, *results):
    return find_website(FakeSearch({"": list(results)}), name, "Chennai", BLOCK, DIRS)


def test_title_match_on_unrelated_domain_is_rejected():
    # live-run bug: "Swastik Traders" -> piceapp.com because the page title mentioned the name
    assert _find("Swastik Traders", SearchResult("Swastik Traders - Chennai", "https://piceapp.com/x")) is None
    assert _find("Ganesh Impex", SearchResult("Ganesh Impex", "https://www.casemine.com/judgment/1")) is None


def test_domain_with_distinctive_word_is_accepted():
    assert _find("Jvl Classicware", SearchResult("x", "https://jvlclassicware.com/")) == "https://jvlclassicware.com"
    assert _find("Ganesh Impex", SearchResult("x", "https://www.ganeshimpex.com/about")) == "https://www.ganeshimpex.com"


def test_generic_trade_words_never_match():
    assert _find("J. K. Stainless", SearchResult("x", "https://stainlesssteelworld.com/")) is None
    assert _find("J. K. Stainless", SearchResult("x", "https://www.jkstainless.com/")) == "https://www.jkstainless.com"
    assert domain_score("Sri Lakshmi Steel Works", "https://steelworks.in") == 0.0


def test_initials_and_ms_prefix():
    assert name_tokens("J. K. Stainless") == ["jk", "stainless"]
    assert distinctive_tokens("J. K. Stainless") == ["jk"]
    assert normalize_company_name("M/s S. K. Steels Pvt. Ltd.") == "s k steels"
    assert normalize_company_name("M/s Sri Ram Steels Pvt. Ltd.") == "sri ram steels"
    assert distinctive_tokens("Steel Traders") == ["steel", "traders"]      # nothing distinctive -> keep all


def test_site_text_must_mention_the_company():
    ok, city = site_matches_company("Swastik Traders", "Pice - payments app. Chennai office.", "Chennai")
    assert ok is False and city is True
    ok, city = site_matches_company("Swastik Traders", "Welcome to SWASTIK trading co, Madurai", "Chennai")
    assert ok is True and city is False
    assert site_matches_company("X Steels", "x steels", "")[1] is None


def test_confidence_penalty_when_city_missing():
    kw = dict(website=True, phone=True, email=True, owner_method="", linkedin_source="search_link", translated=False)
    assert confidence(**kw, city_on_site=False) < confidence(**kw, city_on_site=None)


def test_pipeline_drops_site_that_does_not_mention_company(settings, db):
    src = "https://tnsua.org/members"
    listing = '<html><body><a href="https://www.piceapp.com">Swastik Traders</a> - Chennai</body></html>'
    pice = "<html><body>Pice: payments app. Call 9663635025 or hello@pice.one. " \
           '<a href="https://www.linkedin.com/company/picehq">in</a></body></html>'
    job = db.get_or_create_job("steel utensils", "Tamil Nadu")
    sid, _ = db.upsert_source(job, src, "tnsua.org", "", "", "association", 0.9, "")
    db.set_source_status(sid, "approved")
    llm = FakeLLM({
        "CompanyList": lambda _: {"companies": [
            {"name": "Swastik Traders", "website": "https://www.piceapp.com", "city": "Chennai"}]},
        "_OwnerOut": lambda _: {"owner_name": None},
    })
    run_extraction(settings, db, llm, FakeSearch(), FakeFetcher({src: listing, "https://www.piceapp.com": pice}),
                   "steel utensils", "Tamil Nadu")
    b = db.list_businesses(job)[0]
    assert b["name"] == "Swastik Traders"
    assert b["website"] == "" and b["phone"] == "" and b["email"] == "" and b["owner"] == ""
    assert "site_mismatch" in b["flags"] and b["linkedin_source"] == "search_link"
    assert "picehq" not in b["linkedin"] and b["confidence"] <= 0.2


def test_phone_other_state_landline():
    from leadagents.agent2_extraction.geo import other_state_landline, phone_state

    assert phone_state("+918047645485") == "karnataka" and phone_state("+919894429610") == ""
    assert other_state_landline("+918047645485", "Tamil Nadu")          # Bangalore 080 for a Chennai firm
    assert other_state_landline("+917949355895", "Tamil Nadu")          # Ahmedabad 079
    assert not other_state_landline("+914448684427", "Tamil Nadu")      # Chennai 044
    assert not other_state_landline("+919894429610", "Tamil Nadu")      # mobile: never judged
    assert not other_state_landline("+918047645485", "Karnataka")


def test_label_and_owner_guards():
    from leadagents.agent2_extraction.pipeline import _is_category_label, _owner_is_company_name

    assert _is_category_label("tamilnadu stainless steel utensils manufacturers", "Tamil Nadu")
    assert not _is_category_label("sri lakshmi steel works", "Tamil Nadu")
    assert _owner_is_company_name("Raj Krupa", "Raj Krupa Incorporation")
    assert not _owner_is_company_name("Ashok Kumar", "J. K. Stainless")


def test_title_cleaning():
    from leadagents.agent2_extraction.pipeline import clean_title

    assert clean_title("GST Partner / CEO") == "Partner / CEO"
    assert clean_title("Managing Director") == "Managing Director" and clean_title("") == ""
    assert clean_title("Partner Name") == "Partner"


def test_pdf_text_becomes_readable_html():
    import io
    from reportlab.pdfgen import canvas

    from leadagents.fetch.http import pdf_to_html
    from leadagents.htmlutil import visible_text

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for i, line in enumerate(["Members of the Tamil Nadu Steel Utensils Association", "Sri Lakshmi Steel Works, Chennai",
                              "Murugan Utensils Pvt Ltd, Madurai - 98450 12345"]):
        c.drawString(72, 750 - 20 * i, line)
    c.save()
    html = pdf_to_html(buf.getvalue())
    assert "Sri Lakshmi Steel Works" in visible_text(html)
    assert pdf_to_html(b"not a pdf") == ""


def test_domain_must_not_carry_extra_unrelated_words():
    from leadagents.agent2_extraction.site_finder import domain_leftover_ok as ok

    assert not ok("Jayalakshmi Stores", "https://jayalakshmisilks.com")       # a silk shop
    assert not ok("Trishla Industries", "https://www.trishlacornindia.com")
    assert not ok("S.S.Industries", "http://www.ssiemulsion.in")
    assert not ok("Mahindra Steel", "https://www.mahindraaccelo.com")
    assert ok("Pradeep Stainless India Pvt Ltd", "https://pradeepstainless.com")
    assert ok("Rk Steel", "https://rksteel.co.in") and ok("S.M.Traders", "https://www.smtraders.in")
    assert ok("Infinia Home And Kitchen", "https://infiniahomeandkitchen.com")
    assert ok("Diamond Metal Corporation", "https://diamondcooker.com")
    assert ok("Jvl Classicware", "https://jvlclassicware.com")


def test_owner_that_is_a_business_phrase_is_rejected_and_mumbai_landline_flagged():
    from leadagents.agent2_extraction.geo import other_state_landline
    from leadagents.agent2_extraction.pipeline import _owner_is_company_name as bad

    assert bad("Tech Solutions", "S.M.Traders") and not bad("Ramesh Chand", "Pradeep Stainless")
    assert other_state_landline("+912224935185", "Tamil Nadu")                 # Mumbai
    assert not other_state_landline("+914423463153", "Tamil Nadu")
