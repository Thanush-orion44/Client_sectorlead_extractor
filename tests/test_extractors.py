from leadagents.agent2_extraction.confidence import confidence
from leadagents.agent2_extraction.contacts import (extract_emails, extract_linkedin, extract_phones,
                                                    linkedin_search_url)
from leadagents.agent2_extraction.owner import regex_owner, relevant_windows, verify_owner
from leadagents.normalize import (dedupe_key, normalize_company_name, normalize_phone, normalize_url,
                                  registered_domain)

SAMPLE = """Contact Us
Call: +91 98450 12345, 044-2345 6789 | Toll free 1800 123 4567
GST No: 33AAAAA0000A1Z5 Fax: 044 2345 1111
Email: sales[at]lakshmisteel[dot]in  info@lakshmisteel.in  you@example.com
Ramesh Kumar
Managing Director
"""


def test_phones_validated_and_gst_fax_ignored():
    nums = [p.e164 for p in extract_phones(SAMPLE, ["tel:+919845012345"])]
    assert nums[0] == "+919845012345"          # tel: link ranks first
    assert "+914423456789" in nums
    assert "+911800123456 7".replace(" ", "") in nums or any(n.startswith("+911800") for n in nums)
    assert not any("2345 1111".replace(" ", "") in n for n in nums)  # fax context skipped
    assert nums[-1].startswith("+911800")      # toll-free ranked last
    assert len(nums) == len(set(nums))


def test_emails_deobfuscated_filtered_company_first():
    emails = extract_emails(SAMPLE, ["mailto:Info@LakshmiSteel.in?subject=hi"], "lakshmisteel.in")
    assert "sales@lakshmisteel.in" in emails and "info@lakshmisteel.in" in emails
    assert "you@example.com" not in emails
    assert all(e.endswith("lakshmisteel.in") for e in emails)


def test_linkedin_company_vs_person_and_junk():
    hits = extract_linkedin([
        "https://in.linkedin.com/company/lakshmi-steel",
        "https://www.linkedin.com/in/ramesh-kumar-123/",
        "https://www.linkedin.com/shareArticle?x=1",
    ])
    assert hits.company == "https://www.linkedin.com/company/lakshmi-steel"
    assert hits.people == ["https://www.linkedin.com/in/ramesh-kumar-123"]


def test_linkedin_search_url_is_encoded():
    assert "keywords=Ramesh%20Kumar%20Sri%20Lakshmi" in linkedin_search_url("Sri Lakshmi", "Ramesh Kumar")
    assert "search/results/companies" in linkedin_search_url("Sri Lakshmi")


def test_regex_owner_title_variants():
    assert regex_owner(SAMPLE).name == "Ramesh Kumar"
    assert regex_owner("Founder: Mr. Suresh Babu").name == "Suresh Babu"
    assert regex_owner("Welcome to Our Company\nDirector | Message") is None   # stop-words rejected


def test_verify_owner_requires_literal_name_near_title():
    assert verify_owner("Ramesh Kumar", SAMPLE)
    assert not verify_owner("Ravi Shankar", SAMPLE)                      # hallucinated name
    assert not verify_owner("Ramesh Kumar", "Ramesh Kumar likes tea. " + "x " * 400 + "Founder")  # not near title
    assert verify_owner("ரமேஷ் குமார்", "நிறுவனர் ரமேஷ் குமார்", original="ரமேஷ் குமார்")


def test_relevant_windows_only_around_titles():
    text = "junk " * 500 + "Founder Ramesh Kumar" + " junk" * 500
    w = relevant_windows(text)
    assert "Ramesh Kumar" in w and len(w) < 1000


def test_normalisation():
    assert normalize_company_name("M/s Sri Ram Steels Pvt. Ltd.") == "sri ram steels"
    assert normalize_company_name("Sri Ram Steels (Regd.) (Unit 2)") == "sri ram steels"
    assert registered_domain("https://www.shop.abc-steel.co.in/x") == "abc-steel.co.in"
    assert normalize_url("HTTPS://www.X.com/a/?utm_source=z&id=1#f") == "https://x.com/a?id=1"
    assert normalize_phone("098450 12345") == "+919845012345"
    assert normalize_phone("12345") is None
    assert dedupe_key("a.in", "x") == "a.in" and dedupe_key("", "x", "+91") == "x|+91"


def test_confidence_bounds_and_ordering():
    full = confidence(website=True, phone=True, email=True, owner_method="regex", linkedin_source="site",
                      translated=False)
    none = confidence(website=False, phone=False, email=False, owner_method="", linkedin_source="search_link",
                      translated=True)
    assert 0 <= none < full <= 1
