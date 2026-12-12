from __future__ import annotations


def confidence(*, website: bool, phone: bool, email: bool, owner_method: str, linkedin_source: str,
               translated: bool, city_on_site: bool | None = None) -> float:
    """0-1 heuristic. A company name found on an approved source page is the 0.15 baseline.

    +0.20 own website found, +0.20 phone, +0.15 email,
    +0.20 owner via regex next to a title / +0.15 via LLM (both verified verbatim on the page),
    +0.10 LinkedIn link published on the company's own site / +0.03 from a search result,
    -0.05 when any field was translated, -0.10 when the company's city is not mentioned on its site.
    """
    s = 0.15
    s += 0.20 if website else 0
    s += 0.20 if phone else 0
    s += 0.15 if email else 0
    s += {"regex": 0.20, "llm": 0.15}.get(owner_method, 0)
    s += {"site": 0.10, "search_result": 0.03}.get(linkedin_source, 0)
    s -= 0.05 if translated else 0
    s -= 0.10 if (city_on_site is False and website) else 0
    return round(max(0.0, min(1.0, s)), 2)
