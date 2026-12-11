"""One-off: does BSE's bhavcopy download (a plain CSV, not a web page) serve this runner? One file."""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from allotdata import bhav  # noqa: E402
from allotdata.http import Blocked, PoliteClient  # noqa: E402

c = PoliteClient(".cache")
u = bhav.url(date(2026, 12, 8))
try:
    rows = bhav.parse(c.get(u, ttl=86400))
    print(u, "->", len(rows), "rows; Matangi:", bhav.listing_row(rows, "Matangi Rubber Limited"))
except Blocked as e:
    print(u, "-> REFUSED:", e)
except Exception as e:  # noqa: BLE001
    print(u, "-> ERROR:", type(e).__name__, str(e)[:200])
