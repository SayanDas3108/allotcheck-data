"""Shareholder reservation (parent-company quota) from an RHP. Informational only; every value comes from the text.

Standard RHP wording: "Eligible Shareholders: Individuals and HUFs who are the public equity shareholders of our
Promoter, <Parent> Limited ... as on the date of the Red Herring Prospectus" and "Shareholders Reservation Portion ...
aggregating up to ₹ X million". Eligibility is fixed on the RHP date, so that is the record date.
"""
import re

_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
_DATE = re.compile(rf"\b({_MONTHS})\s+(\d{{1,2}}),\s*(\d{{4}})", re.I)


def _iso(m):
    mi = _MONTHS.split("|").index(m.group(1).lower()) + 1
    return f"{int(m.group(3)):04d}-{mi:02d}-{int(m.group(2)):02d}"


def parse(pages):
    text = re.sub(r"\s+", " ", "\n".join(pages))
    if not re.search(r"shareholders?['’]?\s+reservation\s+portion", text, re.I):
        return None
    parent = None
    m = re.search(r"eligible shareholders?[^.]{0,200}?shareholders of (?:our (?:promoter|holding company|corporate promoter),?\s*(?:namely,?\s*)?)?([A-Z][A-Za-z0-9&.,()' -]{3,80}?(?:Limited|Ltd\.?))", text, re.I)
    if m:
        parent = m.group(1).strip().rstrip(",")
    size = None
    m = re.search(r"shareholders?['’]?\s+reservation\s+portion[^.]{0,220}?(?:aggregating|amounting)\s+(?:up\s*to\s+)?₹\s*([\d,]+(?:\.\d+)?)\s*(million|crore|lakh)", text, re.I)
    if m:
        v = float(m.group(1).replace(",", ""))
        size = round(v * {"million": 0.1, "crore": 1.0, "lakh": 0.01}[m.group(2).lower()], 2)
    record = None
    m = re.search(r"\bdated\s*:?\s*(" + _MONTHS + r")\s+(\d{1,2}),\s*(\d{4})", text[:20000], re.I)
    if m:
        record = f"{int(m.group(3)):04d}-{_MONTHS.split('|').index(m.group(1).lower()) + 1:02d}-{int(m.group(2)):02d}"
    max_bid = 200000 if re.search(r"shareholders?[^.]{0,120}(two lakhs?|₹\s*0?\.?2\s*million|200,000)", text, re.I) else None
    return {"parent": parent, "sizeCr": size, "recordDate": record, "maxBidRupees": max_bid}
