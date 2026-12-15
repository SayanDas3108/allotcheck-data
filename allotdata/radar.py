"""Shareholder quota radar (AllotCheck F3): issues whose offer document reserves shares for the shareholders of a
listed parent, from the Draft RHP onwards. Facts only, each from the document: parent, where the parent is listed,
reservation size, the eligibility sentence quoted with its PDF page, and the stage (DRHP filed → RHP filed → dates).

DRHP list: https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=3&ssid=15&smid=10
The whole document is read: the definitions ("Eligible Shareholders") and "The Offer" summary come early, but where
the parent is listed is in "Our Promoters" (page ~300 of 600).
"""
import re
from datetime import datetime
from html import unescape

from bs4 import BeautifulSoup

DRHP_URL = "https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=3&ssid=15&smid=10"
_RESERVATION = re.compile(r"shareholders?['’]?\s+reservation\s+portion", re.I)


def parse_drhp_listing(html: str):
    """-> [{'date', 'company', 'kind': 'DRHP'|'Addendum', 'url'}]. Titles look like "NLC India Renewables Limited - DRHP"
    or "Pride Hotels Limited - Addendum to the DRHP"."""
    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table", id="sample_1") or soup.find("table")
    out = []
    if not table:
        return out
    for tr in table.select("tbody tr"):
        tds = tr.find_all("td")
        if len(tds) < 2:
            continue
        try:
            date = datetime.strptime(tds[0].get_text(strip=True), "%b %d, %Y").date().isoformat()
        except ValueError:
            continue
        a = tds[1].find("a", href=True)
        if not a:
            continue
        title = re.split(r"<br\s*/?>", unescape(a.get("title") or a.get_text(" ", strip=True)), flags=re.I)[0].strip()
        m = re.search(r"\s*[–_-]?\s*((?:addendum|corrigendum)\s+to\s+(?:the\s+)?)?D(?:raft\s+)?RHP\s*$", title, re.I)
        if not m:
            continue
        kind = "Addendum" if m.group(1) else "DRHP"
        company = title[:m.start()].strip(" -–_")
        out.append({"date": date, "company": company, "kind": kind, "url": a["href"]})
    return out


# The definitions table: "Eligible [RIL ]Shareholder(s) | Individuals and HUFs who are the public equity shareholders of
# our Promoter, <Parent> Limited ... as on the date of [the filing of] this Red Herring Prospectus".
_DEF = re.compile(r"(Eligible (?:[A-Z]{2,10} )?Shareholders?(?:\(s\))?)\s+((?:Individuals?|Public|All|Equity|Persons?)[^“”]{20,700}?"
                  r"as (?:on|of) (?:the date of )?(?:the )?(?:filing of )?(?:this|the) (?:Draft )?Red Herring Prospectus(?: with the RoC)?)")
_CO = r"([A-Z][A-Za-z0-9&.() -]{3,80}?(?:Limited|Ltd\.?))"
_PARENT_IN_DEF = re.compile(r"shareholders of (?:our|the) (?:Corporate )?(?:Promoter|Holding Company|Parent(?: Company)?),?\s*(?:namely,?\s*)?" + _CO, re.I)
_PARENT_ANY = re.compile(r"(?:our|the) (?:Corporate )?Promoter,?\s*(?:namely,?\s*)?" + _CO)


# Page number and repeated table heading at the top of a definitions page.
_PAGE_HEAD = re.compile(r"^\s*\d{1,4}\s+(?:Term(?:\(s\))?\s+Description\s+)?")
_PROMOTER_LISTED = re.compile(r"\bour (?:Corporate )?Promoter is listed on (?:the )?((?:BSE|NSE)(?: and (?:the )?(?:BSE|NSE))?)\b")


def _flat(s):
    return re.sub(r"\s+", " ", s or "").strip()


def _listing(text, parent):
    """Exchanges the parent's equity shares are listed on, as the document says ("Securities of RIL are listed …
    Equity Shares BSE and NSE", "whose equity shares are listed on BSE and NSE"), within 800 characters after a
    mention of the parent. [] when the document doesn't say."""
    if not parent:
        return []
    pat = re.compile(r"(?:equity shares[^.]{0,80}?(?:(?:are|is)\s+)?listed on|listed its equity shares on|Equity Shares)\s+(?:the\s+)?"
                     r"((?:BSE|NSE|National Stock Exchange of India Limited|BSE Limited)(?:\s*(?:and|,|&)\s*(?:the\s+)?(?:BSE|NSE|National Stock Exchange of India Limited|BSE Limited))*)", re.I)
    for m in re.finditer(re.escape(parent[:30]), text, re.I):
        out = set()
        for lm in pat.finditer(text[m.end():m.end() + 800]):
            w = lm.group(1)
            if re.search(r"\bBSE\b", w, re.I):
                out.add("BSE")
            if re.search(r"\bNSE\b|National Stock", w, re.I):
                out.add("NSE")
        if out:
            return sorted(out)
    # "as on the date of this Draft Red Herring Prospectus, our Promoter is listed on NSE and BSE"
    m = _PROMOTER_LISTED.search(text)
    return sorted(set(re.findall(r"BSE|NSE", m.group(1)))) if m else []


def parse(pages):
    """Pages of a DRHP/RHP -> {parent, parentListing, sizeCr, eligibility, eligibilityPage} or None when the document
    has no shareholders' reservation. Values not in the text stay None (a DRHP often shows "[●]" for amounts)."""
    flat = [_flat(p) for p in pages]
    text = " ".join(flat)
    if not _RESERVATION.search(text):
        return None
    quote, page = None, None
    for k, p in enumerate(flat):
        # A definition can run over the page break (IL JIN DRHP, pages 13-14): the next page is joined on.
        follow = _PAGE_HEAD.sub("", flat[k + 1]) if k + 1 < len(flat) else ""
        d = _DEF.search(p + " " + follow)
        if d and d.start() < len(p):
            quote = _flat(d.group(1)) + ": " + _flat(d.group(2))[:700]
            page = k + 1
            break
    parent = None
    if quote:
        m = _PARENT_IN_DEF.search(quote)
        if m:
            parent = m.group(1).strip().rstrip(",")
        elif re.search(r"promoter|holding company|parent", quote, re.I):
            m = _PARENT_ANY.search(text)
            if m:
                parent = m.group(1).strip().rstrip(",")
    size = None
    m = re.search(r"shareholders?['’]?\s+reservation\s+portion[^.]{0,220}?(?:aggregating|amounting)\s+(?:up\s*to\s+)?₹\s*([\d,]+(?:\.\d+)?)\s*(million|crore|lakh)", text, re.I)
    if m:
        v = float(m.group(1).replace(",", ""))
        size = round(v * {"million": 0.1, "crore": 1.0, "lakh": 0.01}[m.group(2).lower()], 2)
    return {"parent": parent, "parentListing": _listing(text, parent), "sizeCr": size,
            "eligibility": quote, "eligibilityPage": page}


# Raised when [parse] learns to read more: documents with a reservation but no parent found are read once more then.
PARSER = 2


def unread(row):
    """A DRHP with a shareholders' reservation whose parent an older reader didn't find."""
    q = row.get("quota")
    return bool(q) and not q.get("parent") and row.get("parser", 1) < PARSER


VALIDITY_MONTHS = 12
VALIDITY_SOURCE = ("SEBI (ICDR) Regulations, 2018, Regulation 44(1): a public issue may be opened within twelve months "
                   "from the date of issuance of the observations by the Board")


def _lapsed(entry, today):
    """True once SEBI's observation on a DRHP is older than 12 months with no RHP (ICDR Reg. 44(1)). Unknown date = not lapsed."""
    obs = entry.get("observationDate")
    if entry.get("stage") != "DRHP filed" or not obs:
        return False
    y, m, d = (int(x) for x in obs.split("-"))
    y2, m2 = (y + (m - 1 + VALIDITY_MONTHS) // 12, (m - 1 + VALIDITY_MONTHS) % 12 + 1)
    import calendar
    end = f"{y2:04d}-{m2:02d}-{min(d, calendar.monthrange(y2, m2)[1]):02d}"
    return today > end


def entries(st, records, today=None):
    """
    Published radar entries: DRHPs with a quota, plus RHP/Prospectus records with one (same company once).
    v0.9: only issues not closed yet (DRHP/RHP filed, upcoming or open); a DRHP whose SEBI observation lapsed is dropped.
    """
    from datetime import date
    today = today or date.today().isoformat()
    return [e for e in _entries(st, records) if not (e.get("close") and e["close"] < today) and not _lapsed(e, today)]


def _entries(st, records):
    from .normalize import nkey
    out, have = [], set()
    by_key = {nkey(r["name"]): r for r in records}
    for row in sorted(st.get("seen", {}).values(), key=lambda r: r["date"], reverse=True):
        q = row.get("quota")
        k = nkey(row["company"])
        if not q or k in have:
            continue
        rec = by_key.get(k)
        out.append({"nkey": k, "company": row["company"], **{f: q.get(f) for f in ("parent", "parentListing", "sizeCr", "eligibility", "eligibilityPage")},
                    "document": "DRHP", "documentDate": row["date"], "documentUrl": row.get("pdf") or row["url"],
                    "observationDate": row.get("observationDate"), **stage(row, rec)})
        have.add(k)
    for r in records:
        q = r.get("shareholderQuota")
        k = nkey(r["name"])
        if not q or k in have or not q.get("parent"):
            continue
        out.append({"nkey": k, "company": r["name"], **{f: q.get(f) for f in ("parent", "parentListing", "sizeCr", "eligibility", "eligibilityPage")},
                    "document": "RHP", "documentDate": r.get("rhpDate"), "documentUrl": r.get("rhpUrl") or r.get("prospectusUrl"), **stage(None, r)})
        have.add(k)
    return out


def publish(st, store, path):
    import json
    import os
    from datetime import datetime, timezone
    items = entries(st, store.all())
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"schema": 1, "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "notice": "Shareholder reservations quoted from SEBI offer documents. Facts only, not advice.",
                   "validity": VALIDITY_SOURCE,
                   "entries": items}, f, ensure_ascii=False, separators=(",", ":"))
    return len(items)


def stage(entry, record):
    """Where the issue is: 'DRHP filed' → 'RHP filed' (our record has an RHP) → 'Dates announced' (bid dates known).
    rhpDate = the date printed on the RHP (eligibility is "as on" that date), never the day SEBI listed it; None when
    it couldn't be read."""
    if record:
        printed = (record.get("shareholderQuota") or {}).get("recordDate")
        if record.get("openDate") and record.get("closeDate"):
            return {"stage": "Dates announced", "open": record["openDate"], "close": record["closeDate"], "rhpDate": printed}
        if record.get("rhpUrl"):
            return {"stage": "RHP filed", "rhpDate": printed}
    return {"stage": "DRHP filed"}
