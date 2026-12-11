"""BSE's public issue pages: list, issue detail, cumulative demand (subscription).

These pages render their tables in the browser, so the fetcher opens them in a headless browser (Playwright) the way a
person would, with the browser's own honest user agent, one page at a time and at least MIN_INTERVAL seconds apart.
If BSE answers 401/403/429 we stop (Blocked) and log it: no retries around bot protection, no faked headers, and no
calls to BSE's private API. The parsers below are ports of the app's Kotlin parsers (BseParsers.kt) and are tested on
the same real pages captured on a phone.
"""
import re
import time
from datetime import date
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .http import Blocked
from .normalize import nkey

ALLOWED_HOSTS = {"www.bseindia.com", "bseindia.com", "www.bsesme.com", "bsesme.com"}
LIVE_URL = "https://www.bseindia.com/publicissue.html"
HISTORICAL_URL = "https://www.bseindia.com/markets/PublicIssues/IPOIssues?id=2&Type=P"
MIN_INTERVAL = 4.0

_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


# ---------------- small helpers (same rules as Num / Dates in the app) ----------------

def num(s):
    """First number in s: '1,23,456.50' -> 123456.5."""
    if s is None:
        return None
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?", s.replace(" ", " "))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def price_band(s):
    """'625.00 - 657.00' -> (625.0, 657.0); '91.00' -> (91.0, 91.0)."""
    vals = [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", s or "")]
    vals = [v for v in vals if v > 0]
    if not vals:
        return None, None
    return min(vals[:2]), max(vals[:2])


def dates_in(s):
    out = []
    for m in re.finditer(r"(\d{1,2})[-/ ]([A-Za-z]{3,9}|\d{1,2})[-/ ,]+(\d{2,4})", s or ""):
        d, mo, y = m.groups()
        month = (_MONTHS.index(mo[:3].lower()) + 1) if mo[:3].lower() in _MONTHS else (int(mo) if mo.isdigit() else None)
        if not month:
            continue
        year = int(y) + (2000 if int(y) < 100 else 0)
        try:
            out.append(date(year, month, int(d)).isoformat())
        except ValueError:
            continue
    return out


def _text(el):
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()


# ---------------- list ----------------

def parse_feed(html, base="https://www.bseindia.com/", historical=False):
    """Rows of BSE's live or historical public-issue list: IPOs only (link type=IPO, or Book Building / Fixed Price)."""
    soup = BeautifulSoup(html, "lxml")
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        hidx = next((i for i, r in enumerate(rows) if _is_header([_text(c) for c in r.find_all(["th", "td"])])), None)
        if hidx is None:
            continue
        header = [_text(c) for c in rows[hidx].find_all(["th", "td"])]

        def col(rx):
            return next((i for i, h in enumerate(header) if re.search(rx, h, re.I)), None)

        c_name, c_plat, c_start, c_end = col("security name|issue name|company") or 0, col("platform|segment|board"), col("start|open"), col("end|clos")
        c_price, c_face, c_type = col("offer price|issue price|price"), col("face"), col("type")
        out = []
        for r in rows[hidx + 1:]:
            cells = r.find_all("td")
            if len(cells) < 3 or c_name >= len(cells):
                continue
            name = _text(cells[c_name])
            if not name or name.lower() == "security name":
                continue
            a = cells[c_name].find("a", href=True)
            link = urljoin(base, a["href"].replace("&amp;", "&")) if a else None
            ltype = re.search(r"[?&]type=([A-Za-z]+)", link or "")
            typ = _text(cells[c_type]) if c_type is not None and c_type < len(cells) else "IPO"
            if ltype:
                if ltype.group(1).upper() != "IPO":
                    continue
            elif typ.upper() not in ("", "IPO", "BOOK BUILDING", "FIXED PRICE") and not typ.upper().startswith("IPO"):
                continue
            plat = _text(cells[c_plat]) if c_plat is not None and c_plat < len(cells) else ""
            lo, hi = price_band(_text(cells[c_price])) if c_price is not None and c_price < len(cells) else (None, None)
            ipo_no = re.search(r"[?&]IPONo=(\d+)", link or "", re.I)
            out.append({
                "name": re.sub(r"\s*-\s*(SME\s*)?IPO\s*$", "", name, flags=re.I).strip(),
                "segment": "SME" if re.search("SME", plat + " " + name, re.I) else "MAINBOARD",
                "open": (dates_in(_text(cells[c_start])) or [None])[0] if c_start is not None and c_start < len(cells) else None,
                "close": (dates_in(_text(cells[c_end])) or [None])[0] if c_end is not None and c_end < len(cells) else None,
                "priceLow": lo, "priceHigh": hi, "ipoNo": ipo_no.group(1) if ipo_no else None,
                "detailUrl": link, "historical": historical,
            })
        if out:
            seen, uniq = set(), []
            for o in out:
                if nkey(o["name"]) not in seen:
                    seen.add(nkey(o["name"]))
                    uniq.append(o)
            return uniq
    return []


def _is_header(cells):
    j = "|".join(cells).lower()
    return ("security name" in j or "issue name" in j or "company" in j) and ("start" in j or "open" in j)


def demand_url(ipo_no):
    return f"https://www.bseindia.com/markets/publicIssues/CummDemandSchedule?ID={ipo_no}&status=L"


# ---------------- detail ----------------

def _pairs(soup):
    out = []
    for tr in soup.find_all("tr"):
        cells = [c for c in tr.find_all(["td", "th"], recursive=False)]
        if len(cells) == 2 or (len(cells) in (3, 4) and all(not _text(c) for c in cells[2:])):
            label = re.sub(r"[:*]+\s*$", "", _text(cells[0])).strip()
            if label and len(label) < 80:
                out.append((label, _text(cells[1]), cells[1]))
    return out


def parse_detail(html, base="https://www.bseindia.com/"):
    """Issue page -> dict of the fields the fetcher uses. Missing fields are None."""
    soup = BeautifulSoup(html, "lxml")
    pairs = _pairs(soup)

    def v(rx):
        return next((val for lab, val, _ in pairs if re.search(rx, lab, re.I) and val), None)

    period = v(r"^issue period|^bid.*period|^offer period")
    pd = dates_in(period or "")
    lo, hi = price_band(v(r"^price band|^issue price|^offer price|^price") or "")
    size = next(((lab, val) for lab, val, _ in pairs if re.search(r"^issue size|^size of the issue|^offer size", lab, re.I) and val), None)
    shares = int(num(size[1])) if size and re.search("shares", size[0] + " " + size[1], re.I) and num(size[1]) else None
    links = [(_text(a), urljoin(base, a["href"])) for a in soup.find_all("a", href=True)]

    def link(rx):
        return next((u for t, u in links if re.search(rx, t, re.I) and u.startswith("https://")), None)

    anchor = link(r"allocation to anchor|anchor investors?\b.*allocat")
    boa = link(r"basis of allotment")
    rhp = None
    for lab, _, cell in pairs:
        if re.search(r"\bRHP\b|red\s*herring|prospectus", lab, re.I) and not re.search("abridged", lab, re.I):
            a = cell.find("a", href=True)
            if a:
                rhp = urljoin(base, a["href"])
                break
    cum = link(r"cumulative demand")
    ipo_no = re.search(r"CummDemandSchedule\?ID=(\d+)", cum or "", re.I)
    lot = v(r"^minimum bid quantity|^market lot|^minimum bid|^lot size")
    return {
        "open": pd[0] if pd else None, "close": pd[1] if len(pd) > 1 else None,
        "priceLow": lo, "priceHigh": hi,
        "lotSize": int(num(v(r"^market lot") or lot or "") or 0) or None,
        "minBidQty": int(num(v(r"^minimum bid quantity") or "") or 0) or None,
        "faceValue": num(v(r"^face value")),
        "issueShares": shares, "anchorDone": anchor is not None,
        "anchorNoticeUrl": anchor, "allotmentNoticeUrl": boa, "rhpUrl": rhp,
        "ipoNo": ipo_no.group(1) if ipo_no else None,
        "symbol": v(r"^symbol$"),
    }


# ---------------- cumulative demand ----------------

_CAT = re.compile(r"qualified institution|\bQIBs?\b|non[- ]?institution|\bNIIs?\b|retail|\bRIIs?\b|employee|share ?holder|policy ?holder|\btotal\b|market maker", re.I)


def short_category(label):
    l = label.lower()
    if re.search(r"two lakh|2 ?lakh|\bsnii\b|small", l):
        return "sNII"
    if re.search(r"ten lakh|10 ?lakh|\bbnii\b|big", l):
        return "bNII"
    if re.search(r"qualified|qib", l):
        return "QIB"
    if re.search(r"non[- ]?institution|\bnii|hni", l):
        return "NII"
    if re.search(r"retail|\brii", l):
        return "Retail"
    if "employee" in l:
        return "Employee"
    if re.search(r"share ?holder", l):
        return "Shareholder"
    if re.search(r"policy ?holder", l):
        return "Policyholder"
    if "market maker" in l:
        return "Market maker"
    if "total" in l:
        return "Total"
    return label


def parse_demand(html):
    """Cumulative demand table -> {'rows': [{category, offered, bid, times}], 'total': x, 'asOf': str} or None."""
    soup = BeautifulSoup(html, "lxml")
    body = _text(soup.body) if soup.body else ""
    if re.search(r"no records? found", body, re.I) and not soup.find("td", string=re.compile(r"\d+\.\d{2}")):
        return None
    for t in soup.find_all("table"):
        rows = [[_text(c) for c in r.find_all(["th", "td"])] for r in t.find_all("tr")]
        rows = [r for r in rows if r]
        hidx = next((i for i, r in enumerate(rows) if any(re.search(r"times|subscri", c, re.I) for c in r)), None)
        if hidx is None:
            continue
        h = rows[hidx]
        w = len(h)
        times_c = max(i for i, c in enumerate(h) if re.search(r"times|subscri", c, re.I))
        off_c = next((i for i, c in enumerate(h) if re.search("offered|reserved", c, re.I) and "times" not in c.lower()), -1)
        bid_c = next((i for i, c in enumerate(h) if re.search("bid for|applied", c, re.I) and "times" not in c.lower()), -1)
        sr_c = next((i for i, c in enumerate(h) if re.match(r"sr\.?\s*no", c, re.I)), -1)
        cat_c = next((i for i, c in enumerate(h) if re.match("category", c, re.I)), -1)
        out = []
        for r in rows[hidx + 1:]:
            def at(c):
                k = c - max(0, w - len(r))
                return r[k] if 0 <= c and 0 <= k < len(r) else None
            sr = r[sr_c] if sr_c >= 0 and len(r) == w else ""
            if re.match(r"^\d+(\.\d+)?\s*\([a-zA-Z]\)$", sr):
                continue
            label = at(cat_c) if cat_c >= 0 else None
            if not label or not (_CAT.search(label) or "total" in label.lower()) or "anchor" in label.lower():
                continue
            off, bid, times = num(at(off_c)), num(at(bid_c)), num(at(times_c))
            if off is None and bid is None and times is None:
                continue
            out.append({"category": short_category(label), "offered": int(off) if off else None, "bid": int(bid) if bid else None, "times": times})
        if sum(1 for o in out if o["category"] != "Total") >= 2:
            total = next((o["times"] for o in out if o["category"] == "Total"), None)
            m = re.search(r"last updated on\s*(\d{1,2} [A-Za-z]{3} \d{4})(?:\s*\|\s*(\d{1,2}:\d{2}:\d{2} [AP]M))?", body, re.I)
            return {"rows": out, "total": total, "asOf": " ".join(x for x in m.groups() if x) if m else None}
    return None


# ---------------- browser loader ----------------

class BseBrowser:
    """One headless Chromium page; honest default user agent; ≥ MIN_INTERVAL s between pages; stops on 401/403/429."""

    def __init__(self, min_interval=MIN_INTERVAL):
        self.min_interval = min_interval
        self._last = 0.0
        self._pw = self._browser = self._page = None

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=True)
        self._page = self._browser.new_page()
        return self

    def __exit__(self, *a):
        try:
            self._browser and self._browser.close()
        finally:
            self._pw and self._pw.stop()

    def get(self, url, wait_for="table", timeout_ms=45000):
        host = urlparse(url).hostname or ""
        if host not in ALLOWED_HOSTS:
            raise Blocked(f"not a BSE host: {host}")
        wait = self._last + self.min_interval - time.time()
        if wait > 0:
            time.sleep(wait)
        try:
            resp = self._page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        finally:
            self._last = time.time()
        status = resp.status if resp else 0
        if status in (401, 403, 429):
            raise Blocked(f"HTTP {status} from {host}")
        final = urlparse(self._page.url).hostname or ""
        if final not in ALLOWED_HOSTS:
            raise Blocked(f"redirected to {final}")
        try:
            self._page.wait_for_selector(wait_for, timeout=20000)
            self._page.wait_for_load_state("networkidle", timeout=20000)
        except Exception:  # noqa: BLE001 - some pages never go idle; parse what rendered
            pass
        return self._page.content()
