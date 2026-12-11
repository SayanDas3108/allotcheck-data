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
        out.append({"date": date, "company": _KIND.sub("", title).strip(), "kind": kind, "url": a["href"]})
    return out


def parse_filing_pdf(html: str):
    """Filing page -> the PDF URL inside its viewer iframe (…/web/?file=<pdf>)."""
    m = re.search(r"file=(https://www\.sebi\.gov\.in/[^\"'&]+\.pdf)", html)
    return m.group(1) if m else None


_PRICE = re.compile(r"at a price of\s*₹\s*([\d,]+(?:\.\d+)?)[*^#@]*\s*per equity share", re.I)
_TIMES = re.compile(r"(?:offer|issue) price is\s*([\d.]+)\s*times the face value", re.I)
_FACE = re.compile(r"face value of (?:each equity share is |₹\s*)?₹?\s*([\d.]+)\s*each", re.I)


def parse_issue_price(cover: str):
    """Prospectus cover -> the final issue price (₹), or None. Cross-checked with "price is N times the face value"
    when both are printed; a mismatch returns None rather than a guess."""
    t = re.sub(r"\s+", " ", cover or "")
    # The cover can also quote a pre-IPO placement price: take the one labelled as the offer / issue price.
    m = next((x for x in _PRICE.finditer(t)
              if re.search(r"(offer|issue) price", t[x.end():x.end() + 160], re.I)
              and not re.search(r"pre-?ipo|placement", t[max(0, x.start() - 60):x.start()], re.I)), None)
    if not m:
        return None
    price = float(m.group(1).replace(",", ""))
    tm, fm = _TIMES.search(t), _FACE.search(t)
    if tm and fm:
        try:
            if abs(float(tm.group(1)) * float(fm.group(1)) - price) > 0.01 * price:
                return None
        except ValueError:
            pass
    return price if price > 0 else None
