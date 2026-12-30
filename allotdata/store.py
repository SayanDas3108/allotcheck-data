"""IPO records on disk (data/ipos/<slug>.json) and the published static JSON (public/v1/ipos.json).

Only PUBLIC issue data lives here. There is no field for, and the validator rejects, anything about users.
Money is in ₹ crore; percentages are plain numbers (72.5 = 72.5 %).
The only phone numbers / e-mails are the company's and registrar's published investor contacts from the RHP.
Every section is published automatically once its check in checks.py passes; a failing section stays hidden and is
listed in data/review.json (a "needs-review" GitHub Issue) until a later run passes.
"""
import json
import os
import re
import shutil
from datetime import datetime, timezone

from . import analysts
from . import SCHEMA
from .normalize import nkey, slug as make_slug

SEGMENTS = {"MAINBOARD", "SME"}
REGISTRARS = {"KFIN", "MUFG", "BIGSHARE", "CAMEO", "SKYLINE", "MAASHITLA", "PURVA", "OTHER"}
FIN_FIELDS = ("revenue", "pat", "assets", "netWorth", "borrowings")
KPI_FIELDS = ("roe", "roce", "pe", "marketCapCr", "eps", "debtEquity")
LOGO_EXT = {".png", ".jpg", ".jpeg", ".webp"}
# Any key that smells like personal data is refused outright.
_FORBIDDEN = re.compile(r"\b(pan|aadhaa?r|email|phone|mobile|demat|dpid|clientid|user)\b", re.I)

ALLOWED_KEYS = {
    "slug", "name", "aliases", "status", "segment", "logo", "registrar", "registrarCode", "leadManagers",
    "exchanges", "faceValue", "issue", "objects", "financials", "kpis", "promoter", "rhpUrl", "sources",
    "updated", "review", "notes", "company", "registrarContact", "reservation", "strengths", "risks",
    "applications", "bse", "shareholderQuota", "preIpo", "analysts", "issuePrice", "prospectusUrl", "boaSubscription", "closeDate",
    "openDate", "rhpDate", "issuePriceUrl", "listing",
}
APP_CATEGORIES = {"QIB", "NII", "bNII", "sNII", "Retail", "Employee", "Shareholder", "Total"}
# Application counts must link to an official document: an exchange, SEBI, or the registrar's own site.
OFFICIAL_HOSTS = (
    "bseindia.com", "bsesme.com", "sebi.gov.in", "kfintech.com", "mpms.mufg.com", "linkintime.co.in",
    "bigshareonline.com", "cameoindia.com", "skylinerta.com", "maashitla.com", "purvashare.com",
)
LISTING_FIELDS = ("issuePrice", "listingOpen", "dayHigh", "dayLow", "overall", "retail", "qib", "nii")
_PHONE = re.compile(r"\+?[\d][\d \-()/]{6,30}")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")


class Invalid(ValueError):
    pass


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _num(v, field, lo=None, hi=None):
    if v is None:
        return None
    if isinstance(v, str):
        v = v.replace(",", "").strip()
        if v == "":
            return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise Invalid(f"{field}: not a number")
    if (lo is not None and f < lo) or (hi is not None and f > hi):
        raise Invalid(f"{field}: out of range")
    return f


def _str(v, field, maxlen=300):
    if v is None:
        return None
    if not isinstance(v, str):
        raise Invalid(f"{field}: not text")
    v = v.strip()
    if len(v) > maxlen:
        raise Invalid(f"{field}: too long")
    return v or None


def _https(v, field):
    v = _str(v, field, 1000)
    if v and not v.startswith("https://"):
        raise Invalid(f"{field}: must be an https:// link")
    return v


# Remote switches for the app and for this service, with what a missing one counts as.
# greyMarket: unofficial figures. bseAutomation: automated reads of BSE by the phones AND BSE data on this service.
FEATURES = {"greyMarket": False, "bseAutomation": True, "nseAutomation": True}
RULE_HOSTS = ("www.sebi.gov.in", "www.indiabudget.gov.in")


def validate_rules(doc: dict) -> dict:
    """Switches (rules/rules.json) + rules (data/rules_read.json, written by allotdata/rules.py only): every rule has
    text, a named official source with its link, the page and the day it was read; a numeric value must be a positive
    amount. A value without a page and a read date was typed by somebody and is refused. Raises Invalid otherwise (the
    build then fails rather than publish it)."""
    from urllib.parse import urlparse
    if doc.get("schema") != 1:
        raise Invalid("rules: schema 1 is required")
    out = {}
    for k, r in (doc.get("rules") or {}).items():
        if not re.fullmatch(r"[A-Za-z]{2,40}", k) or not _str(r.get("text"), f"rules.{k}.text", 400) or not _str(r.get("source"), f"rules.{k}.source", 300):
            raise Invalid(f"rules.{k}: text and source are required")
        url = r.get("url")
        if not url or not url.startswith("https://") or urlparse(url).hostname not in RULE_HOSTS:
            raise Invalid(f"rules.{k}: link must be an official https page")
        v = r.get("value")
        if v is not None and (not isinstance(v, (int, float)) or v <= 0):
            raise Invalid(f"rules.{k}: value must be a positive number")
        if not isinstance(r.get("page"), int) or not r.get("quote") or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", r.get("read") or ""):
            raise Invalid(f"rules.{k}: only rules read from the document (page, sentence, day) are published")
        out[k] = {"value": v, "text": r["text"], "source": r["source"], "url": url, "page": r["page"], "read": r["read"]}
    feats = doc.get("features") or {}
    if any(k not in FEATURES or not isinstance(v, bool) for k, v in feats.items()):
        raise Invalid("rules.features: only known switches, true or false")
    return {"schema": 1, "verified": min((r["read"] for r in out.values()), default=None), "features": {k: feats.get(k, d) for k, d in FEATURES.items()}, "rules": out}


def validate(rec: dict) -> dict:
    """Returns a cleaned copy or raises Invalid."""
    for k in rec:
        if k not in ALLOWED_KEYS or _FORBIDDEN.search(k):
            raise Invalid(f"unknown field: {k}")
    name = _str(rec.get("name"), "name", 200)
    if not name:
        raise Invalid("name is required")
    out = {"slug": rec.get("slug") or make_slug(name), "name": name}
    if not re.fullmatch(r"[a-z0-9-]{1,80}", out["slug"]):
        raise Invalid("slug: letters, digits and dashes only")
    out["aliases"] = [a for a in (_str(x, "aliases", 200) for x in rec.get("aliases") or []) if a]
    out["status"] = rec.get("status") if rec.get("status") in ("draft", "published") else "draft"
    seg = (rec.get("segment") or "MAINBOARD").upper()
    if seg not in SEGMENTS:
        raise Invalid("segment: MAINBOARD or SME")
    out["segment"] = seg
    logo = _str(rec.get("logo"), "logo", 200)
    if logo and not re.fullmatch(r"logos/[a-z0-9-]+\.(png|jpe?g|webp)", logo):
        raise Invalid("logo: must be a file under logos/")
    out["logo"] = logo
    out["registrar"] = _str(rec.get("registrar"), "registrar", 200)
    code = rec.get("registrarCode")
    if code is not None and code not in REGISTRARS:
        raise Invalid("registrarCode: unknown")
    out["registrarCode"] = code
    out["leadManagers"] = [x for x in (_str(v, "leadManagers", 200) for v in rec.get("leadManagers") or []) if x]
    out["exchanges"] = [x for x in (rec.get("exchanges") or []) if x in ("BSE", "NSE")]
    out["faceValue"] = _num(rec.get("faceValue"), "faceValue", 0, 10000)
    iss = rec.get("issue") or {}
    out["issue"] = {k: _num(iss.get(k), f"issue.{k}", 0, 1e6) for k in ("freshCr", "ofsCr", "totalCr")}
    # Shares allotted to anchor investors, from the exchange's "Allocation to Anchor Investors" notice.
    out["issue"]["anchorShares"] = _num(iss.get("anchorShares"), "issue.anchorShares", 0, 1e11)
    # Every share in the issue, anchor portion included: the source of truth for the full issue size. BSE's own
    # "Issue Size – No. of Shares" drops the anchor shares once the anchor notice is out.
    out["issue"]["totalShares"] = _num(iss.get("totalShares"), "issue.totalShares", 1, 1e11)
    out["applications"] = _applications(rec.get("applications"), [h for h in [company_host(rec)] if h])
    out["boaSubscription"] = _boa_subscription(rec.get("boaSubscription"))
    for f in ("openDate", "closeDate", "rhpDate"):
        d = _str(rec.get(f), f, 10)
        if d and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
            raise Invalid(f"{f}: YYYY-MM-DD")
        out[f] = d
    if out["openDate"] and out["closeDate"] and out["openDate"] > out["closeDate"]:
        raise Invalid("openDate after closeDate")
    # UPI mandate end time on the closing day, as printed on the RHP cover ("HH:mm", IST).
    me = _str(iss.get("mandateEnd"), "issue.mandateEnd", 5)
    if me and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", me):
        raise Invalid("issue.mandateEnd: HH:mm")
    out["issue"]["mandateEnd"] = me
    # Closing times of the bidding programme (RHP): institutional + HNI, and individual bidders ("HH:mm", IST).
    for k in ("closeInstitutional", "closeIndividual"):
        ct = _str(iss.get(k), "issue." + k, 5)
        if ct and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", ct):
            raise Invalid(f"issue.{k}: HH:mm")
        out["issue"][k] = ct
    out["issuePrice"] = _num(rec.get("issuePrice"), "issuePrice", 0, 1e6)
    out["prospectusUrl"] = _official(rec.get("prospectusUrl"), "prospectusUrl")
    # Issue price from the registrar's Basis of Allotment, while SEBI hasn't listed the final Prospectus yet.
    out["issuePriceUrl"] = _official(rec.get("issuePriceUrl"), "issuePriceUrl", (company_host(rec),) if company_host(rec) else ())
    out["listing"] = _listing(rec.get("listing"))
    out["bse"] = _bse(rec.get("bse"))
    out["shareholderQuota"] = _quota(rec.get("shareholderQuota"))
    out["preIpo"] = _pre_ipo(rec.get("preIpo"))
    out["analysts"] = _analysts(rec.get("analysts"))
    out["company"] = _contact(rec.get("company"), "company", address=True)
    out["registrarContact"] = _contact(rec.get("registrarContact"), "registrarContact")
    rs = rec.get("reservation") or {}
    res = {f: _num(rs.get(f), f"reservation.{f}", 0, 100) for f in ("qibPct", "niiPct", "retailPct", "anchorOfQibPct")}
    res["employeeCr"] = _num(rs.get("employeeCr"), "reservation.employeeCr", 0, 1e5)
    if all(res[f] is not None for f in ("qibPct", "niiPct", "retailPct")) and abs(res["qibPct"] + res["niiPct"] + res["retailPct"] - 100) > 0.01:
        raise Invalid("reservation: QIB + NII + retail must add up to 100")
    out["reservation"] = res if any(v is not None for v in res.values()) else None
    out["strengths"] = _points(rec.get("strengths"), "strengths")
    out["risks"] = _points(rec.get("risks"), "risks")
    out["objects"] = []
    for i, o in enumerate(rec.get("objects") or []):
        t = _str(o.get("text"), f"objects[{i}].text", 500)
        if t:
            out["objects"].append({"text": t, "amountCr": _num(o.get("amountCr"), f"objects[{i}].amountCr", 0, 1e6)})
    fin = rec.get("financials") or {}
    periods = []
    for i, p in enumerate(fin.get("periods") or []):
        label = _str(p.get("label"), f"financials[{i}].label", 40)
        if not label:
            continue
        row = {"label": label, "end": _str(p.get("end"), "end", 10)}
        for f in FIN_FIELDS:
            row[f] = _num(p.get(f), f"financials[{i}].{f}", -1e7, 1e7)
        periods.append(row)
    out["financials"] = {"unit": "INR_CR", "periods": periods}
    k = rec.get("kpis") or {}
    out["kpis"] = {f: _num(k.get(f), f"kpis.{f}", -1e6, 1e7) for f in KPI_FIELDS}
    pr = rec.get("promoter") or {}
    out["promoter"] = {f: _num(pr.get(f), f"promoter.{f}", 0, 100) for f in ("pre", "post")}
    out["rhpUrl"] = _https(rec.get("rhpUrl"), "rhpUrl")
    src = rec.get("sources") or {}
    out["sources"] = {k2: _https(v, f"sources.{k2}") for k2, v in src.items() if k2 in ("sebi", "rhp")}
    out["review"] = {k2: v for k2, v in (rec.get("review") or {}).items() if k2 in ("prefilled", "prefilledAt", "prefillVersion", "checks", "failedSince", "boaSearchedAt", "boaSearches", "absent", "present")}
    out["notes"] = _str(rec.get("notes"), "notes", 2000)
    out["updated"] = rec.get("updated")
    return out


def _official(url, field, extra=()):
    """An exchange, SEBI or registrar link; [extra] adds the company's own site as declared in its RHP/Prospectus."""
    url = _https(url, field)
    if url:
        host = re.sub(r"^https://([^/:]+).*$", r"\1", url).lower()
        if not any(host == h or host.endswith("." + h) for h in tuple(OFFICIAL_HOSTS) + tuple(extra)):
            raise Invalid(f"{field}: must be an exchange, SEBI, registrar or the company's own (RHP-declared) link")
    return url


def company_host(rec):
    """The company's own domain from the website on its SEBI-filed RHP/Prospectus cover ("www." dropped)."""
    site = ((rec or {}).get("company") or {}).get("website") or ""
    m = re.match(r"^https?://(?:www\.)?([^/:]+)", site.strip(), re.I)
    return m.group(1).lower() if m else None


def _boa_subscription(v):
    """Final subscription (times) as printed in the Basis of Allotment: overall and per category."""
    if not v:
        return None
    out = {k: _num(v.get(k), f"boaSubscription.{k}", 0, 1e5) for k in ("overall", "qib", "nii", "snii", "bnii", "retail", "employee")}
    return out if out.get("overall") is not None else None


def _applications(v, extra=()):
    """Official application counts (exchange bid data / Basis of Allotment). Every number needs a named source."""
    if not v:
        return None
    rows = []
    for i, r in enumerate(v.get("rows") or []):
        cat = (r or {}).get("category")
        if cat not in APP_CATEGORIES:
            raise Invalid(f"applications[{i}].category: one of {sorted(APP_CATEGORIES)}")
        row = {"category": cat}
        for f in ("applied", "valid", "uniquePans"):
            n = _num(r.get(f), f"applications[{i}].{f}", 0, 1e9)
            if n is not None and n != int(n):
                raise Invalid(f"applications[{i}].{f}: whole numbers only")
            row[f] = None if n is None else int(n)
        row["ratio"] = _str(r.get("ratio"), f"applications[{i}].ratio", 80)
        n = _num(r.get("reserved"), f"applications[{i}].reserved", 1, 1e11)   # shares reserved (BoA, per Prospectus)
        row["reserved"] = None if n is None else int(n)
        if any(row[f] is not None for f in ("applied", "valid", "uniquePans", "ratio")):
            rows.append(row)
    if not rows:
        return None
    source = _str(v.get("source"), "applications.source", 200)
    if not source:
        raise Invalid("applications.source: name the official document the counts come from")
    lot = _num(v.get("lot"), "applications.lot", 1, 1e7)
    return {"source": source, "url": _official(v.get("url"), "applications.url", extra), "lot": None if lot is None else int(lot),
            "asOf": _str(v.get("asOf"), "applications.asOf", 40), "rows": rows}


def validate_listing(r: dict, i: int = 0) -> dict:
    """One listed IPO for the app's "How similar IPOs listed". Official numbers only; all required ones present."""
    name = _str(r.get("name"), f"listings[{i}].name", 200)
    if not name:
        raise Invalid(f"listings[{i}].name is required")
    seg = (r.get("segment") or "MAINBOARD").upper()
    if seg not in SEGMENTS:
        raise Invalid(f"listings[{i}].segment")
    d = _str(r.get("listedOn"), f"listings[{i}].listedOn", 10)
    if d and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
        raise Invalid(f"listings[{i}].listedOn: YYYY-MM-DD")
    out = {"name": name, "segment": seg, "listedOn": d}
    for f in LISTING_FIELDS:
        out[f] = _num(r.get(f), f"listings[{i}].{f}", 0, 1e6)
    for f in ("issuePrice", "listingOpen", "overall"):
        if out[f] is None or (f != "overall" and out[f] <= 0):
            raise Invalid(f"listings[{i}].{f} is required")
    src = r.get("sources") or {}
    # A Basis of Allotment on the company's own site counts for "subscription" when that site is the one its
    # SEBI-filed Prospectus declares (kept as sources.site).
    site = _str(src.get("site"), f"listings[{i}].sources.site", 120)
    out["sources"] = {k: _official(u, f"listings[{i}].sources.{k}", [site] if (k == "subscription" and site) else ())
                      for k, u in src.items() if k in ("listing", "subscription", "issuePrice")}
    if site:
        out["sources"]["site"] = site
    return out


DAY_FIELDS = ("issuePrice", "listingOpen", "dayHigh", "dayLow", "dayClose")


def validate_listing_day(r: dict, i: int = 0) -> dict:
    """One IPO's official listing day (v0.9 "subscription → listing history"): issue price from the SEBI-filed
    Prospectus and BSE's bhavcopy for the first trading day (open, high, low, close). No subscription here: the phone
    joins it with the category subscription it reads on the exchange's own pages. Official numbers only."""
    name = _str(r.get("name"), f"listingDays[{i}].name", 200)
    if not name:
        raise Invalid(f"listingDays[{i}].name is required")
    seg = (r.get("segment") or "MAINBOARD").upper()
    if seg not in SEGMENTS:
        raise Invalid(f"listingDays[{i}].segment")
    d = _str(r.get("listedOn"), f"listingDays[{i}].listedOn", 10)
    if not d or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
        raise Invalid(f"listingDays[{i}].listedOn: YYYY-MM-DD")
    c = _str(r.get("closeDate"), f"listingDays[{i}].closeDate", 10)
    if c and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", c):
        raise Invalid(f"listingDays[{i}].closeDate: YYYY-MM-DD")
    out = {"name": name, "segment": seg, "listedOn": d, "closeDate": c}
    for f in DAY_FIELDS:
        out[f] = _num(r.get(f), f"listingDays[{i}].{f}", 0, 1e6)
    for f in ("issuePrice", "listingOpen", "dayClose"):
        if not out[f]:
            raise Invalid(f"listingDays[{i}].{f} is required")
    src = r.get("sources") or {}
    out["sources"] = {k: _official(u, f"listingDays[{i}].sources.{k}") for k, u in src.items() if k in ("listing", "issuePrice")}
    return out


def _listing(v):
    """BSE's scrip code and symbol from the listing day's bhavcopy row (an official BSE download file)."""
    if not v:
        return None
    code = _str(v.get("scripCode"), "listing.scripCode", 8)
    if not code or not re.fullmatch(r"\d{6}", code):
        raise Invalid("listing.scripCode: six digits")
    d = _str(v.get("listedOn"), "listing.listedOn", 10)
    if d and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
        raise Invalid("listing.listedOn: YYYY-MM-DD")
    sym = _str(v.get("symbol"), "listing.symbol", 20)
    if sym and not re.fullmatch(r"[A-Z0-9&\-]{1,20}", sym):
        raise Invalid("listing.symbol")
    return {"scripCode": code, "symbol": sym, "listedOn": d, "source": _official(v.get("source"), "listing.source")}


def _bse(v):
    """What the fetcher read on BSE's issue page (dates, band, lot, anchor notice, pre-anchor share count)."""
    if not v:
        return None
    out = {}
    for k in ("open", "close", "listedOn"):
        d = _str(v.get(k), f"bse.{k}", 10)
        if d and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
            raise Invalid(f"bse.{k}: YYYY-MM-DD")
        out[k] = d
    for k in ("priceLow", "priceHigh"):
        out[k] = _num(v.get(k), f"bse.{k}", 0, 1e6)
    for k in ("lotSize", "minBidQty", "issueShares", "preAnchorShares"):
        n = _num(v.get(k), f"bse.{k}", 0, 1e11)
        out[k] = None if n is None else int(n)
    out["anchorDone"] = bool(v.get("anchorDone"))
    out["ipoNo"] = _str(v.get("ipoNo"), "bse.ipoNo", 12)
    out["symbol"] = _str(v.get("symbol"), "bse.symbol", 20)
    for k in ("detailUrl", "anchorNoticeUrl", "allotmentNoticeUrl", "boaTried"):
        out[k] = _official(v.get(k), f"bse.{k}")
    out["seen"] = _str(v.get("seen"), "bse.seen", 30)
    return out


def _quota(v):
    if not v:
        return None
    d = _str(v.get("recordDate"), "shareholderQuota.recordDate", 10)
    if d and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
        raise Invalid("shareholderQuota.recordDate: YYYY-MM-DD")
    return {"parent": _str(v.get("parent"), "shareholderQuota.parent", 120), "recordDate": d,
            "sizeCr": _num(v.get("sizeCr"), "shareholderQuota.sizeCr", 0, 1e6),
            "maxBidRupees": _num(v.get("maxBidRupees"), "shareholderQuota.maxBidRupees", 0, 1e7),
            "parentListing": [x for x in (v.get("parentListing") or []) if x in ("BSE", "NSE")],
            "eligibility": _str(v.get("eligibility"), "shareholderQuota.eligibility", 800),
            "eligibilityPage": None if v.get("eligibilityPage") is None else int(_num(v.get("eligibilityPage"), "shareholderQuota.eligibilityPage", 1, 5000))}


def _pre_ipo(v):
    """Pre-IPO share deals from the RHP (allotdata/preipo.py): dates, prices per share, type, RHP page. No names."""
    if not v:
        return None
    deals = []
    for i, d in enumerate(v.get("deals") or []):
        f = f"preIpo.deals[{i}]"
        day = _str(d.get("date"), f + ".date", 10)
        if not day or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            raise Invalid(f + ".date: YYYY-MM-DD")
        if d.get("type") not in ("primary", "secondary", "promoter"):
            raise Invalid(f + ".type")
        price = _num(d.get("price"), f + ".price", 0, 1e7)
        if not price:
            raise Invalid(f + ".price")
        deals.append({"date": day, "price": price, "type": d["type"], "nature": _str(d.get("nature"), f + ".nature", 80),
                      "page": int(_num(d.get("page"), f + ".page", 1, 5000))})
    w = {k: _num((v.get("waca") or {}).get(k), f"preIpo.waca.{k}", 0, 1e7) for k in ("primary", "secondary", "all")}
    page = v.get("wacaPage")
    out = {"deals": deals[:40], "waca": w if any(w.values()) else None,
           "wacaPage": None if page is None else int(_num(page, "preIpo.wacaPage", 1, 5000))}
    return out if out["deals"] or out["waca"] else None


def _analysts(v):
    """Views of SEBI-registered research analysts (allotdata/analysts.py): only a known source, its registered name and
    number, a verdict with the note's own few words, the date and a link on the analyst's own site."""
    out = []
    for i, a in enumerate(v or []):
        f = f"analysts[{i}]"
        s = analysts.SOURCES.get(a.get("source"))
        if not s or a.get("raNo") != s["raNo"] or a.get("name") != s["name"]:
            raise Invalid(f + ": not a verified SEBI-registered source")
        if a.get("verdict") not in analysts.VERDICTS:
            raise Invalid(f + ".verdict")
        day = _str(a.get("date"), f + ".date", 10)
        if not day or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            raise Invalid(f + ".date: YYYY-MM-DD")
        words = _str(a.get("original"), f + ".original", analysts.MAX_ORIGINAL)
        url = _https(a.get("url"), f + ".url")
        host = re.sub(r"^https://([^/:?#]+).*$", r"\1", url or "").lower()
        if not words or not (host == s["host"] or host.endswith("." + s["host"])):
            raise Invalid(f + ": needs the note's words and a link on " + s["host"])
        out.append({"source": a["source"], "name": s["name"], "raNo": s["raNo"], "verdict": a["verdict"], "original": words, "date": day, "url": url})
    return out


def _contact(v, field, address=False):
    v = v or {}
    out = {}
    if address:
        out["address"] = _str(v.get("address"), f"{field}.address", 300)
    ph = _str(v.get("phone"), f"{field}.phone", 40)
    if ph and not _PHONE.fullmatch(ph):
        raise Invalid(f"{field}.phone: digits, spaces, + - ( ) / only")
    em = _str(v.get("email"), f"{field}.email", 120)
    if em and not _EMAIL.fullmatch(em):
        raise Invalid(f"{field}.email: not an e-mail address")
    out.update(phone=ph, email=em, website=_https(v.get("website"), f"{field}.website"))
    return out if any(x is not None for x in out.values()) else None


def _points(v, field):
    """Strengths / risks: at most 8 short points, a heading (≤ 120 chars) and an optional line (≤ 220 chars)."""
    out = []
    for i, p in enumerate(v or []):
        t = _str((p or {}).get("title"), f"{field}[{i}].title", 120)
        if t:
            out.append({"title": t, "detail": _str(p.get("detail"), f"{field}[{i}].detail", 220)})
    if len(out) > 8:
        raise Invalid(f"{field}: at most 8 points")
    return out


class Store:
    def __init__(self, root: str):
        self.root = root
        self.ipos_dir = os.path.join(root, "data", "ipos")
        self.logos_dir = os.path.join(root, "data", "logos")
        self.public_dir = os.path.join(root, "public")
        os.makedirs(self.ipos_dir, exist_ok=True)
        os.makedirs(self.logos_dir, exist_ok=True)

    def _path(self, s: str) -> str:
        if not re.fullmatch(r"[a-z0-9-]{1,80}", s):
            raise Invalid("bad slug")
        return os.path.join(self.ipos_dir, s + ".json")

    def all(self):
        out = []
        for f in sorted(os.listdir(self.ipos_dir)):
            if f.endswith(".json"):
                out.append(_load(os.path.join(self.ipos_dir, f)))
        return out

    def get(self, s: str):
        p = self._path(s)
        return _load(p) if os.path.exists(p) else None

    def save(self, rec: dict) -> dict:
        clean = validate(rec)
        clean["updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(self._path(clean["slug"]), "w", encoding="utf-8") as f:
            json.dump(clean, f, ensure_ascii=False, indent=2)
        return clean

    def find(self, name: str):
        k = nkey(name)
        for r in self.all():
            if nkey(r["name"]) == k or any(nkey(a) == k for a in r.get("aliases", [])):
                return r
        return None

    def save_logo(self, s: str, ext: str, data: bytes) -> str:
        ext = ext.lower()
        if ext not in LOGO_EXT or len(data) > 300_000:
            raise Invalid("logo: png/jpg/webp up to 300 KB")
        magic = {b"\x89PNG": ".png", b"\xff\xd8\xff": ".jpg", b"RIFF": ".webp"}
        if not any(data.startswith(m) for m in magic):
            raise Invalid("logo: not an image")
        self._path(s)
        name = f"{s}{'.jpg' if ext == '.jpeg' else ext}"
        with open(os.path.join(self.logos_dir, name), "wb") as f:
            f.write(data)
        return "logos/" + name

    @property
    def listings_path(self) -> str:
        return os.path.join(self.root, "data", "listings.json")

    def listings(self) -> list:
        if not os.path.exists(self.listings_path):
            return []
        return [validate_listing(r, i) for i, r in enumerate(_load(self.listings_path).get("listings") or [])]

    def save_listings(self, rows: list) -> int:
        clean = [validate_listing(r, i) for i, r in enumerate(rows)]
        seen, out = set(), []
        for r in sorted(clean, key=lambda x: x.get("listedOn") or "", reverse=True):
            k = (nkey(r["name"]), r.get("listedOn"))
            if k not in seen:
                seen.add(k)
                out.append(r)
        with open(self.listings_path, "w", encoding="utf-8") as f:
            json.dump({"listings": out}, f, ensure_ascii=False, indent=1)
        return len(out)

    @property
    def listing_days_path(self) -> str:
        return os.path.join(self.root, "data", "listing_days.json")

    def listing_days(self) -> list:
        if not os.path.exists(self.listing_days_path):
            return []
        return [validate_listing_day(r, i) for i, r in enumerate(_load(self.listing_days_path).get("listingDays") or [])]

    def save_listing_days(self, rows: list) -> int:
        clean = [validate_listing_day(r, i) for i, r in enumerate(rows)]
        seen, out = set(), []
        for r in sorted(clean, key=lambda x: x["listedOn"], reverse=True):
            k = nkey(r["name"])
            if k not in seen:
                seen.add(k)
                out.append(r)
        with open(self.listing_days_path, "w", encoding="utf-8") as f:
            json.dump({"listingDays": out}, f, ensure_ascii=False, indent=1)
        return len(out)

    def feature(self, name: str) -> bool:
        """A switch from rules/rules.json (its default when there is no rules file)."""
        p = os.path.join(self.root, "rules", "rules.json")
        return validate_rules({**_load(p), "rules": {}})["features"][name] if os.path.exists(p) else FEATURES[name]

    @property
    def rules_path(self):
        return os.path.join(self.root, "data", "rules_read.json")

    def drop_bse(self) -> None:
        """bseAutomation is off: no BSE figure stays in the data folder (listing days, listings, issue-page details).
        `fetch.py --backfill 730` reads them again after the switch is back on."""
        if self.listing_days():
            self.save_listing_days([])
        if self.listings():
            self.save_listings([])
        for rec in self.all():
            if rec.get("bse") or rec.get("listing"):
                rec["bse"], rec["listing"] = None, None
                self.save(rec)

    def build(self, status: dict | None = None) -> dict:
        """Writes public/v1/ipos.json, public/v1/history.json and public/status.json. Each section of a record is
        included only if its check passes (checks.py); failing sections are left out, never guessed."""
        from . import checks as _checks

        bse = self.feature("bseAutomation")
        pub = [r if bse else {**r, "bse": None, "listing": None} for r in self.all()]
        pub = [r for r in pub if r.get("rhpUrl") or r.get("prospectusUrl") or r.get("bse")]
        out_ipos = []
        for r in pub:
            r = validate(r)
            item = {k: v for k, v in r.items() if k not in ("status", "review", "notes", "sources")}
            res = _checks.run(r)
            empty = {"financials": {"unit": "INR_CR", "periods": []}, "objects": [], "strengths": [], "risks": [],
                     "reservation": None, "shareholderQuota": None}
            for section, reason in res.items():
                if reason is not None and section in empty:
                    item[section] = empty[section]
            if res.get("issue") is not None:
                item["issue"] = {k: v for k, v in item["issue"].items() if k in ("totalShares", "anchorShares", "mandateEnd", "closeInstitutional", "closeIndividual")}
            if item.get("bse") and item["bse"].get("preAnchorShares") and not item["issue"].get("totalShares"):
                item["issue"]["totalShares"] = item["bse"]["preAnchorShares"]
            item["nkey"] = nkey(r["name"])
            out_ipos.append(item)
        v1 = os.path.join(self.public_dir, "v1")
        if os.path.isdir(os.path.join(self.public_dir, "logos")):
            shutil.rmtree(os.path.join(self.public_dir, "logos"))
        os.makedirs(os.path.join(self.public_dir, "logos"), exist_ok=True)
        os.makedirs(v1, exist_ok=True)
        for item in out_ipos:
            if item.get("logo"):
                src = os.path.join(self.root, "data", item["logo"])
                if os.path.exists(src):
                    shutil.copy(src, os.path.join(self.public_dir, item["logo"]))
                else:
                    item["logo"] = None
        listings, listing_days = (self.listings(), self.listing_days()) if bse else ([], [])
        doc = {
            "schema": SCHEMA,
            "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "notice": "Public IPO data compiled from offer documents. Not investment advice.",
            "ipos": out_ipos,
            "listings": [{k: v for k, v in r.items() if k != "sources"} for r in listings],
            # Listing day for every past IPO we could match in BSE's bhavcopy (with their source links).
            "listingDays": listing_days,
        }
        src_rules = os.path.join(self.root, "rules", "rules.json")
        if os.path.exists(src_rules):
            with open(os.path.join(v1, "rules.json"), "w", encoding="utf-8") as f:
                read = _load(self.rules_path)["rules"] if os.path.exists(self.rules_path) else {}
                json.dump(validate_rules({**_load(src_rules), "rules": read}), f, ensure_ascii=False, separators=(",", ":"))
        # Registrar page selectors for the app, signed with Ed25519 (tools/sign_adapters.py): copied byte for byte,
        # because the signature covers the exact bytes. Unsigned files are never published.
        src_ad = os.path.join(self.root, "adapters", "adapters.json")
        if os.path.exists(src_ad) and os.path.exists(src_ad + ".sig"):
            for name in ("adapters.json", "adapters.json.sig"):
                with open(os.path.join(self.root, "adapters", name), "rb") as fi, open(os.path.join(v1, name), "wb") as fo:
                    fo.write(fi.read())
        with open(os.path.join(v1, "history.json"), "w", encoding="utf-8") as f:
            json.dump({"schema": SCHEMA, "generated": doc["generated"], "listings": listings, "listingDays": doc["listingDays"]}, f, ensure_ascii=False, separators=(",", ":"))
        st = dict(status or self.read_status())
        st["generated"] = doc["generated"]
        st["counts"] = {"ipos": len(out_ipos), "listings": len(doc["listings"]), "needsReview": len(self.review_items())}
        with open(os.path.join(self.public_dir, "status.json"), "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
        with open(os.path.join(v1, "ipos.json"), "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
        with open(os.path.join(self.public_dir, "index.html"), "w", encoding="utf-8") as f:
            f.write("<!doctype html><title>IPOwl data</title><p>Public IPO data for the IPOwl app: "
                    "<a href='v1/ipos.json'>v1/ipos.json</a>. No personal data is collected or published.</p>")
        return {"published": len(out_ipos), "drafts": len(self.all()) - len(pub), "listings": len(doc["listings"])}

    # ---- run status and review items (data/status.json, data/review.json) ----
    def read_status(self) -> dict:
        p = os.path.join(self.root, "data", "status.json")
        return _load(p) if os.path.exists(p) else {}

    def write_status(self, st: dict):
        with open(os.path.join(self.root, "data", "status.json"), "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)

    STALE_DAYS = 3

    def review_items(self, today: str = None) -> list:
        """Sections that failed their check: one GitHub Issue each (labelled needs-review).

        An IPO whose bidding closed more than STALE_DAYS days ago no longer matters for review: its items are left
        out, so tools/issues.py closes its issue on the next run (no manual triage)."""
        from . import checks as _checks
        from datetime import timedelta
        if today is None:
            today = (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d")   # IST date
        limit = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=self.STALE_DAYS)).strftime("%Y-%m-%d")
        out = []
        for r in self.all():
            close = r.get("closeDate") or (r.get("bse") or {}).get("close")
            if isinstance(close, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", close) and close < limit:
                continue
            try:
                v = validate(r)
            except Invalid as e:
                out.append({"slug": r.get("slug"), "name": r.get("name"), "section": "record", "reason": str(e)})
                continue
            rv = v.get("review") or {}
            read = bool(rv.get("prefilledAt"))              # document read
            absent = set(rv.get("absent") or [])            # sections the document itself doesn't have (yet)
            for section, reason in _checks.run(v).items():
                if not reason or section in absent:
                    continue
                if reason == "none found":
                    # Only a real parse failure: the document was read and has the section's heading.
                    # Optional extras (strengths, risks, reservation) don't open issues; core sections do.
                    if not (read and section in ("financials", "objects", "issue") and section in (rv.get("present") or [])):
                        continue
                    reason = "heading found in the document, content not read"
                out.append({"slug": v["slug"], "name": v["name"], "section": section, "reason": reason})
        # Daily coverage check (allotdata/weblist.py): an open mainboard IPO that we don't have at all.
        p = os.path.join(self.root, "data", "coverage.json")
        cov = _load(p) if os.path.exists(p) else {}
        if cov.get("date") == today:
            out += [{"slug": make_slug(n), "name": n, "section": "coverage",
                     "reason": "open or opening tomorrow on other sites' lists, but not in our records"} for n in cov.get("missing") or []]
        return out
