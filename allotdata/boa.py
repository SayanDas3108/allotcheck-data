"""Basis of Allotment (the registrar's post-issue advertisement, SEBI ICDR format) -> official application counts.

The summary table "details of the applications received ... (before rejections)" gives, per category, the number of
applications received and shares applied. Each "Allotment to <category> (after rejections)" table ends in a TOTAL row
whose first number is the valid (after rejections) application count; that one is read only when the block is clean
(no bid-price table in between) and the number is plausible (≤ received, ≥ half of it). Anything unsure stays None.
"""
import re

NUM = re.compile(r"(?<![\d.])\d{1,3}(?:,\d{2,3})*(?:,\d{3})?(?![\d,]*\.\d)(?![\d,])")
_LABELS = [
    ("Retail", re.compile(r"retail\s+individual", re.I)),
    ("NII", re.compile(r"non[\s-]*institutional", re.I)),
    ("Employee", re.compile(r"eligible\s+employee|employee\s+reservation", re.I)),
    ("Shareholder", re.compile(r"eligible\s+shareholder|shareholder\s+reservation", re.I)),
    ("QIB", re.compile(r"qualified\s+institutional", re.I)),
    ("Total", re.compile(r"^\s*(grand\s+)?total\s*$", re.I | re.M)),
]
_BIG = re.compile(r"above\s*[`₹]?\s*(1\.00\s*million|10\s*lakh)|more\s+than\s*[`₹]?\s*(1\.00\s*million|10\s*lakh)(?!\s*(and\s+)?up\s*to)", re.I)
_SMALL = re.compile(r"(0\.20\s*million|2\s*lakh)\s*(and\s+)?up\s*to", re.I)


def _int(s):
    return int(s.replace(",", ""))


def _summary_block(text):
    m = re.search(r"details of the applications received.{0,400}?before\s+rejections?", text, re.I | re.S)
    if not m:
        return None
    end = re.search(r"^\s*TOTAL\s*$.{0,200}", text[m.end():], re.I | re.M | re.S)
    if not end:
        return None
    return text[m.end(): m.end() + end.end()]


def _nii_kind(window):
    if _SMALL.search(window):
        return "sNII"
    if _BIG.search(window):
        return "bNII"
    return None


def parse_received(text):
    """Rows {category, applied} from the summary table (applications received, before rejections)."""
    block = _summary_block(text)
    if not block:
        return []
    hits = []
    for cat, rx in _LABELS:
        for m in rx.finditer(block):
            hits.append((m.start(), m.end(), cat))
    hits.sort()
    rows, seen = [], set()
    for i, (start, end, cat) in enumerate(hits):
        nxt = hits[i + 1][0] if i + 1 < len(hits) else len(block)
        window = block[end:nxt]
        nums = NUM.findall(window)
        if len(nums) < 2:
            continue
        if cat == "NII":
            # The sub-range text sits next to the label, sometimes after the numbers: look on both sides.
            cat = _nii_kind(block[start:nxt]) or ("sNII" if "sNII" not in seen and any(h[2] == "NII" for h in hits[i + 1:]) else
                                                 "bNII" if "sNII" in seen else "NII")
        if cat in seen:
            continue
        seen.add(cat)
        rows.append({"category": cat, "applied": _int(nums[0]), "sharesApplied": _int(nums[1])})
    return rows


_SECTION = re.compile(r"^[A-H]\.\s*Allotment to (.+?)\(after rejections?\)", re.I | re.M)


def parse_valid(text):
    """{category: valid applications} from the per-category allotment tables, only where unambiguous."""
    out = {}
    secs = list(_SECTION.finditer(text))
    for i, m in enumerate(secs):
        label = m.group(1)
        if re.search(r"retail", label, re.I):
            cat = "Retail"
        elif re.search(r"non[\s-]*institutional", label, re.I):
            cat = _nii_kind(label)
        else:
            continue              # QIB / employee tables have other layouts
        if not cat:
            continue
        nxt = secs[i + 1].start() if i + 1 < len(secs) else len(text)
        body = text[m.end():nxt]
        t = re.search(r"^\s*TOTAL\s*$", body, re.M)       # upper case: the row, not the "Total ..." column headers
        if not t or re.search(r"bid\s+price|final\s+demand", body[:t.start()], re.I):
            continue
        nums = NUM.findall(body[t.end():t.end() + 120])
        if nums:
            out[cat] = _int(nums[0])
    return out


def parse(text):
    """Official counts or None. Valid counts are kept only when ≤ received and ≥ half of it."""
    rows = parse_received(text)
    if not rows:
        return None
    valid = parse_valid(text)
    for r in rows:
        v = valid.get(r["category"])
        if v is not None and r["applied"] * 0.5 <= v <= r["applied"]:
            r["valid"] = v
    total = next((r for r in rows if r["category"] == "Total"), None)
    parts = [r for r in rows if r["category"] != "Total"]
    if total and parts and sum(r["applied"] for r in parts) != total["applied"]:
        return None               # the table did not add up: misread, publish nothing
    return [{k: v for k, v in r.items() if k != "sharesApplied"} for r in rows]
