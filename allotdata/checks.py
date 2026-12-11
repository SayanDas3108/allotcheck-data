"""Automatic publishing checks. A section of an IPO record is published only if its check passes; otherwise it stays
hidden, is listed in data/review.json (the workflow opens a "needs-review" GitHub Issue for it) and is retried on the
next run. Nothing is estimated or filled in: a check can only shorten text or reject.
"""
import re

_PLACEHOLDER = re.compile(r"\[\s*[●•]\s*\]|\[•\]|\[●\]")


_ABBR = re.compile(r"\b(Mr|Ms|Mrs|Dr|Ltd|No|Co|Pvt|St|vs|i\.e|e\.g)\.$", re.I)


def _sentences(t):
    """Sentence split that doesn't break after "Mr." / "Ltd." etc."""
    out, buf = [], ""
    for part in re.split(r"(?<=[.!?])\s+", (t or "").strip()):
        buf = f"{buf} {part}".strip() if buf else part
        if not _ABBR.search(buf):
            out.append(buf)
            buf = ""
    if buf:
        out.append(buf)
    return [x for x in out if x]


def tidy_point(p):
    """Shorten a strength/risk to a heading (≤ 120 chars) + at most 2 sentences (≤ 220 chars). Never adds words."""
    title = re.sub(r"\s+", " ", (p.get("title") or "")).strip().rstrip(".:;")
    if title.isupper():
        title = title.capitalize()
    if len(title) > 120:
        cut = title[:118].rsplit(" ", 1)[0]
        title = cut.rstrip(",;:") + "…"
    detail = re.sub(r"\s+", " ", (p.get("detail") or "")).strip()
    detail = re.sub(r"\s*\((?:source|see)[^)]*\)", "", detail, flags=re.I)       # "(Source: Redseer Report, page 49)"
    detail = re.sub(r"\s+([,.;])", r"\1", detail)
    detail = re.sub(r"(\w)- (\w)", r"\1-\2", detail)                              # "in- house" (PDF line break)
    sents = [x for x in _sentences(detail) if not x.endswith("…") and not _ABBR.search(x) and x[-1:] in ".!?"][:2]
    while sents and len(" ".join(sents)) > 220:
        sents = sents[:-1]
    detail = " ".join(sents) or None
    return {"title": title, "detail": detail}


def check_points(points):
    if not points:
        return "none found"
    if len(points) < 2:
        return "fewer than 2 points"
    for p in points:
        t, d = p.get("title") or "", p.get("detail") or ""
        if not (8 <= len(t) <= 120):
            return f"heading length {len(t)}"
        if d and (len(d) > 220 or len(_sentences(d)) > 2):
            return "detail longer than 2 lines"
        if _PLACEHOLDER.search(t + d):
            return "placeholder [●] in text"
        if re.search(r"\bpage \d+|\bsee (the )?section\b", (t + " " + d).lower()):
            return "cross-reference left in text"
    if len({p["title"].lower() for p in points}) != len(points):
        return "duplicate headings"
    return None


def period_key(p):
    """Sortable (year, month) for a period: its end date, or its label ("FY26", "H1 FY27", "9M FY26", "Q1 FY27")."""
    e = p.get("end")
    if e and re.fullmatch(r"\d{4}-\d{2}-\d{2}", e):
        return int(e[:4]), int(e[5:7]), False
    m = re.fullmatch(r"(?:(H1|9M|Q1|Q3|6M|3M)\s*)?FY\s*(\d{2}|\d{4})", (p.get("label") or "").strip(), re.I)
    if not m:
        return None
    y = int(m.group(2)) + (2000 if len(m.group(2)) == 2 else 0)
    stub = (m.group(1) or "").upper()
    month = {"": 3, "H1": 9, "6M": 9, "9M": 12, "Q3": 12, "Q1": 6, "3M": 6}[stub]
    return (y if month == 3 else y - 1), month, bool(stub)


def check_financials(fin):
    periods = (fin or {}).get("periods") or []
    if not periods:
        return "none found"
    if len(periods) < 2:
        return "fewer than 2 periods"
    keys = [period_key(p) for p in periods]
    if any(k is None for k in keys):
        return "period labels or dates not readable"
    if len({k[:2] for k in keys}) != len(keys):
        return "duplicate periods"
    # RHPs list stub periods (H1 / 9M) and full years separately; each group must run in one direction.
    for group in ([k[:2] for k in keys if not k[2]], [k[:2] for k in keys if k[2]]):
        if group and not (group == sorted(group) or group == sorted(group, reverse=True)):
            return "periods not in order"
    for p in periods:
        rev, assets, nw, borr = p.get("revenue"), p.get("assets"), p.get("netWorth"), p.get("borrowings")
        if rev is None and p.get("pat") is None:
            return f"{p.get('label')}: no revenue or profit"
        if rev is not None and rev < 0:
            return f"{p.get('label')}: negative revenue"
        if assets is not None and nw is not None and nw > assets * 1.001:
            return f"{p.get('label')}: net worth above total assets"
        if assets is not None and borr is not None and borr > assets * 1.001:
            return f"{p.get('label')}: borrowings above total assets"
        if rev is not None and p.get("pat") is not None and abs(p["pat"]) > max(rev, 1) * 5:
            return f"{p.get('label')}: profit out of scale with revenue (unit?)"
    return None


def check_objects(objects, issue):
    if not objects:
        return "none found"
    for o in objects:
        if not (5 <= len(o.get("text") or "") <= 500):
            return "object text length"
        if _PLACEHOLDER.search(o.get("text") or ""):
            return "placeholder [●] in text"
    amounts = [o["amountCr"] for o in objects if o.get("amountCr") is not None]
    fresh = (issue or {}).get("freshCr")
    if amounts and fresh and sum(amounts) > fresh * 1.02:
        return f"objects add up to {sum(amounts):.2f} cr, more than the fresh issue {fresh:.2f} cr"
    return None


def check_issue(issue):
    i = issue or {}
    f, o, t = i.get("freshCr"), i.get("ofsCr"), i.get("totalCr")
    if f is None and o is None and t is None and i.get("totalShares") is None:
        return "none found"
    if f is not None and o is not None and t is not None and abs(f + o - t) > max(0.02 * t, 0.5):
        return "fresh + OFS doesn't add up to the total"
    return None


def check_reservation(r):
    if not r:
        return "none found"
    q, n, rt = r.get("qibPct"), r.get("niiPct"), r.get("retailPct")
    if None in (q, n, rt):
        return "incomplete split"
    if abs(q + n + rt - 100) > 0.01:
        return "QIB + NII + retail is not 100"
    return None


def check_quota(q):
    if not q:
        return None
    if not q.get("parent") or not q.get("recordDate"):
        return "parent company or eligibility date missing"
    return None


SECTIONS = {
    "financials": lambda r: check_financials(r.get("financials")),
    "objects": lambda r: check_objects(r.get("objects"), r.get("issue")),
    "issue": lambda r: check_issue(r.get("issue")),
    "reservation": lambda r: check_reservation(r.get("reservation")),
    "strengths": lambda r: check_points(r.get("strengths")),
    "risks": lambda r: check_points(r.get("risks")),
    "shareholderQuota": lambda r: check_quota(r.get("shareholderQuota")),
}


def run(rec):
    """-> {section: None (ok) | reason}. Sections with nothing extracted are reported as 'none found'."""
    return {name: fn(rec) for name, fn in SECTIONS.items()}
