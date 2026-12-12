"""Offline sanity checks that a phone number's region fits the company's state."""
from __future__ import annotations

import phonenumbers
from phonenumbers import PhoneNumberType, geocoder

_CITY_ONLY = {"mumbai": "maharashtra", "new delhi": "delhi", "delhi": "delhi"}   # geocoder gives no state for these
_ALIASES = {"tamilnadu": "tamil nadu", "orissa": "odisha", "pondicherry": "puducherry",
            "new delhi": "delhi", "nct of delhi": "delhi", "delhi ncr": "delhi"}


def _norm(s: str) -> str:
    s = " ".join((s or "").lower().replace(".", " ").split())
    return _ALIASES.get(s, s)


def phone_state(e164: str) -> str:
    """State of a LANDLINE number from its STD code ('+918047645485' -> 'karnataka'); '' for mobiles,
    toll-free and anything the offline data cannot place."""
    try:
        n = phonenumbers.parse(e164, None)
    except phonenumbers.NumberParseException:
        return ""
    if phonenumbers.number_type(n) != PhoneNumberType.FIXED_LINE:
        return ""
    desc = geocoder.description_for_number(n, "en")
    if "," in desc:
        return _norm(desc.rsplit(",", 1)[1])
    return _CITY_ONLY.get(_norm(desc), "")


def other_state_landline(e164: str, state: str) -> bool:
    """True when the number is a landline registered in a different state than the company's."""
    st = phone_state(e164)
    return bool(st) and st != _norm(state)
