"""BSE's daily bhavcopy (end-of-day prices for every scrip): a public download file on bseindia.com.

On a new IPO's listing day the bhavcopy row has a previous close of 0.00 (there was no earlier trading day), and its
open is the listing price. That is the only BSE data this service reads: issue prices and subscription multiples are
not in it (they come from the exchange's issue pages on the phone, or the Basis of Allotment).
"""
import csv
import io
from datetime import date, timedelta

import requests

from .http import Blocked, PoliteClient
from .normalize import nkey

URL = "https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{d}_F_0000.CSV"
# Equity series that IPO shares list in: mainboard (A/B/T/X/XT/Z...) and BSE SME (M, MT, MS).
SME_SERIES = {"M", "MT", "MS"}


def url(d: date) -> str:
    return URL.format(d=d.strftime("%Y%m%d"))


def parse(text: str) -> list:
    return [r for r in csv.DictReader(io.StringIO(text)) if r.get("FinInstrmTp") == "STK"]


def _f(v):
    try:
        x = float(v)
        return x if x > 0 else None
    except (TypeError, ValueError):
        return None


def _matches(bhav_name: str, ipo_name: str) -> bool:
    """BSE cuts names at 30 characters ("Monomark Engineering (India) L"), so compare as a prefix."""
    a, b = nkey(bhav_name), nkey(ipo_name)
    if not a or not b:
        return False
    return a == b or (len(a) >= 12 and b.startswith(a)) or (len(b) >= 12 and a.startswith(b))


def listing_row(rows: list, ipo_name: str):
    """The row of [ipo_name] if this bhavcopy is its listing day (previous close 0), else None."""
    for r in rows:
        if _matches(r.get("FinInstrmNm", ""), ipo_name) and (_f(r.get("PrvsClsgPric")) is None) and _f(r.get("OpnPric")):
            return {
                "scrip": r.get("FinInstrmId"), "symbol": r.get("TckrSymb"), "series": r.get("SctySrs"),
                "segment": "SME" if r.get("SctySrs") in SME_SERIES else "MAINBOARD",
                "date": r.get("TradDt"), "listingOpen": _f(r["OpnPric"]), "dayHigh": _f(r.get("HghPric")),
                "dayLow": _f(r.get("LwPric")), "dayClose": _f(r.get("ClsPric")),
            }
    return None


def find_listing(client: PoliteClient, ipo_name: str, start: date, days: int = 8):
    """Looks at up to [days] calendar days of bhavcopies from [start] (normally the issue's close + 1) for the listing
    day. Weekends are skipped; a missing file (holiday) is skipped. Raises Blocked if BSE refuses us."""
    d = start
    for _ in range(days):
        if d.weekday() < 5:
            try:
                rows = parse(client.get(url(d), ttl=3650 * 86400))
            except requests.HTTPError:
                rows = []
            hit = listing_row(rows, ipo_name)
            if hit:
                hit["source"] = url(d)
                return hit
        d += timedelta(days=1)
    return None


__all__ = ["Blocked", "find_listing", "listing_row", "parse", "url"]
