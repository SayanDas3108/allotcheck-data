"""Basis of Allotment (the registrar's post-issue advertisement, SEBI ICDR format) -> official application counts.

The summary table "details of the applications received ... (before rejections)" gives, per category, the number of
applications received and shares applied. Each "Allotment to <category> (after rejections)" table ends in a TOTAL row
whose first number is the valid (after rejections) application count; that one is read only when the block is clean
(no bid-price table in between) and the number is plausible (≤ received, ≥ half of it). Anything unsure stays None.
"""
import re

NUM = re.compile(r"(?<![\d.,])\d(?:[\d,]*\d)?(?![\d,]*\.\d)(?![\d])")   # 21,36,888 or 2771156; not 116.26
_LABELS = [
    ("Retail", re.compile(r"retail\s+individual", re.I)),
    ("NII", re.compile(r"non[\s-]*institutional", re.I)),
    ("Employee", re.compile(r"eligible\s+employee|employee\s+reservation", re.I)),
    ("Shareholder", re.compile(r"eligible\s+shareholder|shareholder\s+reservation", re.I)),
    ("QIB", re.compile(r"qualified\s+institutional", re.I)),
    ("Anchor", re.compile(r"^\W*(?:[A-H]\.\s*)?anchor\s+investors?\s*$|^\s*[A-H]\.\s*anchor\s+investors?", re.I | re.M)),
    ("Total", re.compile(r"^\s*(grand\s+)?total\s*$", re.I | re.M)),
]
_BIG = re.compile(r"(?:above|more\s+than)\s*[`₹]?\s*(?:1\.00\s*million|10(?:\.00)?\s*lakhs?)(?!\s*(?:and\s+)?up\s*to)", re.I)
_SMALL = re.compile(r"(?:0\.20\s*million|2(?:\.00)?\s*lakhs?)\s*(?:and\s+)?up\s*to", re.I)
_AMOUNT = re.compile(r"[`₹]?\s*\d+(?:\.\d+)?\s*(?:lakhs?|million|crores?)\b", re.I)
_RATIO = re.compile(r"(?<![\d.,])(\d{1,7})\s*:\s*(\d{1,9})(?![\d.])")


def _int(s):
    return int(s.replace(",", ""))


def _summary_block(text):
    m = re.search(r"details\s+of\s+the\s+applications\s+received.{0,400}?before\s+(?:technical\s+)?rejections?\)?:?", text, re.I | re.S)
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
        nums = NUM.findall(_AMOUNT.sub(" ", window))     # drop "`10 lakhs" / "₹0.20 million" from the label
        if len(nums) < 2:
            continue
        if cat == "NII":
            # The sub-range text sits next to the label, sometimes after the numbers: look on both sides.
            cat = _nii_kind(block[start:nxt]) or ("sNII" if "sNII" not in seen and any(h[2] == "NII" for h in hits[i + 1:]) else
                                                 "bNII" if "sNII" in seen else "NII")
        if cat in seen:
            continue
        seen.add(cat)
        times = re.search(r"(?<![\d,])(\d+\.\d+)(?!\d)", _AMOUNT.sub(" ", window))
        rows.append({"category": cat, "applied": _int(nums[0]), "sharesApplied": _int(nums[1]),
                     "reserved": _int(nums[2]) if len(nums) > 2 else None,
                     "times": float(times.group(1)) if times else None})
    return rows


_SECTION = re.compile(r"^[A-H]\.\s*Allotment to (.+?)\(after\s+(?:technical\s+)?rejections?\)", re.I | re.M)
_TOTAL_ROW = re.compile(r"^\s*(?:TOTAL|Total)\s*$", re.M)


def parse_tables(text):
    """{category: {"valid": n, "ratio": "a : b"}} from the Retail / sNII / bNII allotment tables.

    A table is used only when it is clean: no bid-price table inside, at least one "a:b" ratio row, and a TOTAL row
    after the first ratio row (header cells like "% of Total" come before it). The first ratio row is the minimum
    application, i.e. the official chance for one minimum bid."""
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
        if not cat or cat in out:
            continue
        nxt = secs[i + 1].start() if i + 1 < len(secs) else len(text)
        body = text[m.end():nxt]
        first = _RATIO.search(body)
        if not first or re.search(r"bid\s+price|final\s+demand", body[:first.start()], re.I):
            continue
        t = _TOTAL_ROW.search(body, first.end())
        if not t or re.search(r"bid\s+price|final\s+demand", body[first.end():t.start()], re.I):
            continue
        row = {"ratio": f"{int(first.group(1))} : {int(first.group(2))}"}
        nums = NUM.findall(body[t.end():t.end() + 120])
        if nums:
            row["valid"] = _int(nums[0])
        out[cat] = row
    return out


def parse_valid(text):
    return {k: v["valid"] for k, v in parse_tables(text).items() if "valid" in v}


def parse(text):
    """Official counts or None. The summary table must add up (anchors included when the table lists them);
    valid counts are kept only when ≤ received and ≥ half of it; ratios only with an a ≤ b ratio row."""
    rows = parse_received(text)
    if not rows:
        return None
    tables = parse_tables(text)
    for r in rows:
        t = tables.get(r["category"]) or {}
        v = t.get("valid")
        if v is not None and r["applied"] * 0.5 <= v <= r["applied"]:
            r["valid"] = v
        ra = t.get("ratio")
        if ra:
            a, b = (int(x) for x in ra.split(" : "))
            if 0 < a <= b:
                r["ratio"] = ra
    total = next((r for r in rows if r["category"] == "Total"), None)
    parts = [r for r in rows if r["category"] != "Total"]
    if not total or not parts or sum(r["applied"] for r in parts) != total["applied"]:
        return None               # no total, or the table did not add up: misread, publish nothing
    return [{k: v for k, v in r.items() if k in ("category", "applied", "valid", "ratio", "reserved") and v is not None}
            for r in rows if r["category"] != "Anchor"]


def minimum_bid(text):
    """Shares in the smallest retail bid (= one lot): the first category row of the complete retail table, whose
    ratio row's "No. of Equity Shares Allotted per Bidder" repeats it. None unless both agree."""
    for m in _SECTION.finditer(text):
        if not re.search(r"retail", m.group(1), re.I):
            continue
        body = text[m.end():m.end() + 4000]
        first = _RATIO.search(body)
        if not first:
            return None
        row = NUM.findall(body[max(0, first.start() - 300):first.start()])
        # [... , category shares, applications, %, shares applied, %, shares allotted per bidder] before the ratio
        nums = [int(x.replace(",", "")) for x in row]
        if len(nums) >= 2 and nums[-1] > 0 and nums[-1] in nums[:-1]:
            return nums[-1]
        return None
    return None


def subscription(text):
    """Final subscription in times, as the Basis of Allotment prints it: the headline "resulting in X times
    subscription" (anchors excluded) and each category's "No. of times subscribed". Combined NII = (sNII + bNII
    shares applied) ÷ (sNII + bNII shares reserved), both from the same table. None unless the table adds up."""
    if parse(text) is None:
        return None
    m = re.search(r"resulting\s+in\s+(?:about\s+)?(\d+(?:\.\d+)?)\s*times\s+subscription", text, re.I)
    if not m:
        return None
    rows = {r["category"]: r for r in parse_received(text)}
    t = lambda c: (rows.get(c) or {}).get("times")
    out = {"overall": float(m.group(1)), "qib": t("QIB"), "retail": t("Retail"), "employee": t("Employee"),
           "snii": t("sNII"), "bnii": t("bNII"), "nii": t("NII")}
    s, b = rows.get("sNII"), rows.get("bNII")
    if s and b and s.get("reserved") and b.get("reserved"):
        out["nii"] = round((s["sharesApplied"] + b["sharesApplied"]) / (s["reserved"] + b["reserved"]), 2)
    return out
