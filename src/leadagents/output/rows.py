"""Column layouts shared by every output backend."""
from __future__ import annotations

SOURCE_COLS = ["approve", "id", "url", "domain", "type", "score", "reason", "title", "hits", "sector", "state"]

LEAD_COLS = [
    "company", "company_original", "owner_founder", "owner_title", "phone", "other_phones", "email",
    "other_emails", "website", "linkedin", "linkedin_source", "city", "state", "sector", "source_url",
    "source_type", "translated", "translated_fields", "confidence", "flags", "date_scraped",
]


def safe_cell(value):
    """Scraped text starting like a formula ('=HYPERLINK(...)') must open as text in Excel, not run.
    '+91 ...' phone numbers are left alone."""
    if isinstance(value, str) and value and (
            value[0] in "=@\t\r" or (value[0] in "+-" and not value[1:2].isdigit())):
        return "'" + value
    return value


def source_row(src, sector: str, state: str, approve: str = "") -> list:
    return [approve, src["id"], src["url"], src["domain"], src["type"], src["score"], src["reason"],
            src["title"], src["hits"], sector, state]


def display_phone(value: str) -> str:
    """'+919845012345' -> '+91 98450 12345'. The spaces stop Excel from turning phone numbers into
    scientific notation (9.18E+11) or dropping the '+'. The database keeps the plain E.164 form.
    Accepts several numbers separated by ';'."""
    import phonenumbers

    out = []
    for part in (value or "").split(";"):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(phonenumbers.format_number(phonenumbers.parse(part, None),
                                                  phonenumbers.PhoneNumberFormat.INTERNATIONAL))
        except phonenumbers.NumberParseException:
            out.append(part)
    return "; ".join(out)


def lead_row(b) -> list:
    return [
        b["name"], b["name_original"], b["owner"], b["owner_title"], display_phone(b["phone"]),
        display_phone(b["other_phones"]),
        b["email"], b["other_emails"], b["website"], b["linkedin"], b["linkedin_source"], b["city"],
        b["state"], b["sector"], b["source_url"], b["source_type"], "yes" if b["translated"] else "",
        b["translated_fields"], round(b["confidence"], 2), b["flags"], b["scraped_at"],
    ]


_YES = {"y", "yes", "true", "1", "approve", "approved", "ok", "✓", "✔"}
_NO = {"n", "no", "false", "0", "reject", "rejected", "x"}


def parse_decision(value) -> str | None:
    """'Y'/'yes'/TRUE -> 'approve', 'N'/'no' -> 'reject', anything else -> None (leave pending)."""
    v = str(value or "").strip().lower()
    if v in _YES:
        return "approve"
    if v in _NO:
        return "reject"
    return None
