"""SEBI's public list of Red Herring Prospectuses filed with the RoC (mainboard IPOs).

Listing: https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=3&ssid=15&smid=11
Each row: a date and a title like "Atomberg Technologies Limited – RHP", linking to a filing page whose
iframe points at the PDF.
"""
import re
from datetime import datetime
from html import unescape

from bs4 import BeautifulSoup

LISTING_URL = "https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=3&ssid=15&smid=11"
# "Final Offer Documents filed with RoC": the Prospectus filed after pricing; its cover states the issue price.
FINAL_URL = "https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=3&ssid=15&smid=12"
_KIND = re.compile(r"\s*[–-]?\s*(Corrigendum to RHP|Addendum to RHP|Abridged Prospectus|RHP|Prospectus)\s*$", re.I)


def company_name(s: str) -> str:
    """SEBI's list cuts or mistypes the last word now and then ("Sagar Defence Engineering Limite", 17 Dec 2026)."""
    return re.sub(r"\b(?:Limite|Limted|Limitd|Limied|Lmited|Limit)$", "Limited", s.strip(), flags=re.I)


def parse_listing(html: str):
    """-> [{'date': 'YYYY-MM-DD', 'company': str, 'kind': 'RHP'|..., 'url': str}] for each row's main link."""
    soup = BeautifulSoup(html, "lxml")
    out = []
    table = soup.find("table", id="sample_1") or soup.find("table")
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
        # The title attribute holds HTML for a second (abridged) link; the first text line is the main title.
        title = unescape(a.get("title") or a.get_text(" ", strip=True))
        title = re.split(r"<br\s*/?>", title, flags=re.I)[0].strip()
        m = _KIND.search(title)
        if not m:
            continue
        kind = m.group(1)
        kind = "RHP" if kind.upper() == "RHP" else kind.title()
        if kind == "Prospectus" and re.search(r"abridged|red herring", title, re.I):
            continue
        out.append({"date": date, "company": company_name(_KIND.sub("", title)), "kind": kind, "url": a["href"]})
    return out


def browse_final_listing(days, min_interval=3.0, max_pages=40, log=print):
    """Rows of "Final Offer Documents filed with RoC" back to [days] ago. The list pages with a JavaScript "Next"
    link, so it is opened in a headless browser and Next is clicked like a person would, ≥ min_interval s apart.
    Raises Blocked on 401/403/429."""
    import os
    import time
    from datetime import date, timedelta

    from playwright.sync_api import sync_playwright

    from .http import Blocked
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    out, seen = [], set()
    with sync_playwright() as p:
        kw = {"channel": os.environ["ALLOTDATA_BROWSER_CHANNEL"]} if os.environ.get("ALLOTDATA_BROWSER_CHANNEL") else {}
        b = p.chromium.launch(headless=True, **kw)
        try:
            page = b.new_page()
            r = page.goto(FINAL_URL, wait_until="domcontentloaded", timeout=60000)
            if r and r.status in (401, 403, 429):
                raise Blocked(f"HTTP {r.status} from www.sebi.gov.in")
            for n in range(max_pages):
                rows = parse_listing(page.content())
                for row in rows:
                    if row["url"] not in seen:
                        seen.add(row["url"])
                        out.append(row)
                if not rows or min(x["date"] for x in rows) < cutoff:
                    break
                nxt = page.locator("a[title='Next']")
                if nxt.count() == 0:
                    break
                first = rows[0]["url"]
                time.sleep(min_interval)
                nxt.first.click()
                for _ in range(40):            # wait until the table shows the next page
                    page.wait_for_timeout(500)
                    now = parse_listing(page.content())
                    if now and now[0]["url"] != first:
                        break
                else:
                    log(f"SEBI list: page {n + 2} did not load; stopping the walk")
                    break
        finally:
            b.close()
    return [x for x in out if x["date"] >= cutoff]


def parse_filing_pdf(html: str):
    """Filing page -> the PDF URL inside its viewer iframe (…/web/?file=<pdf>)."""
    # SEBI writes the extension either way ("….pdf" or "….PDF", e.g. Oravel Stays, Dec 2026).
    m = re.search(r"file=(https://www\.sebi\.gov\.in/[^\"'&]+\.pdf)", html, re.I)
    return m.group(1) if m else None


_PRICE = re.compile(r"at a price of\s*₹\s*([\d,]+(?:\.\d+)?)(?:/-|[*^#@])*\s*per equity share", re.I)
_TIMES = re.compile(r"(?:offer|issue) price is\s*([\d.]+)\s*times the face value", re.I)
_FACE = re.compile(r"face value of (?:each equity share is |₹\s*)?₹?\s*([\d.]+)\s*each", re.I)


def parse_issue_price(cover: str):
    """Prospectus cover -> the final issue price (₹), or None. Cross-checked with "price is N times the face value"
    when both are printed; a mismatch returns None rather than a guess."""
    t = re.sub(r"\s+", " ", cover or "")
    # The cover can also quote a pre-IPO placement price: take the one labelled as the offer / issue price.
    m = next((x for x in _PRICE.finditer(t)
              if re.search(r"(offer|issue) price|[“\"(]\s*the (offer|issue)\s*[”\")]", t[x.end():x.end() + 160], re.I)
              and not re.search(r"pre-?ipo|placement|employee|shareholder reservation", t[max(0, x.start() - 60):x.start()], re.I)
              and not re.search(r"discount", t[x.end():x.end() + 120], re.I)), None)
    if not m:
        return None
    price = float(m.group(1).replace(",", ""))
    # Cross-check: "price is N times the face value" must agree with one of the face values printed (the cover can
    # also mention other instruments' face values, e.g. ₹100 preference shares).
    tm, faces = _TIMES.search(t), [m.group(1) for m in _FACE.finditer(t)]
    if tm and faces:
        try:
            if not any(abs(float(tm.group(1)) * float(f) - price) <= 0.01 * price for f in faces):
                return None
        except ValueError:
            pass
    return price if price > 0 else None
