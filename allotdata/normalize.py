"""Name normalisation, kept identical to Registrars.normalizeName in the Android app (Store.kt)."""
import re

_IPO_TAIL = re.compile(r"-\s*(SME\s*)?IPO\b.*$")
_IPO = re.compile(r"\b(SME\s*)?IPO\b")
_SUFFIX = re.compile(r"\b(LIMITED|LTD|PVT|PRIVATE|INDIA)\b\.?")
_NON_ALNUM = re.compile(r"[^A-Z0-9]")


def nkey(name: str) -> str:
    """'Travelstack Tech Limited - IPO' and 'TRAVELSTACK TECH LTD' -> 'TRAVELSTACKTECH'."""
    s = name.upper()
    s = _IPO_TAIL.sub("", s)
    s = _IPO.sub("", s)
    s = _SUFFIX.sub("", s)
    return _NON_ALNUM.sub("", s)


def slug(name: str) -> str:
    """'Atomberg Technologies Limited' -> 'atomberg-technologies'."""
    s = re.sub(r"\b(limited|ltd|pvt|private)\b\.?", "", name.lower())
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s or "ipo"
