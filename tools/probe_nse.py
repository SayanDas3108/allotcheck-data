"""One-off: does NSE's archive serve this runner? Two known public files, then stop."""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from allotdata import nse  # noqa: E402
from allotdata.http import Blocked  # noqa: E402

os.makedirs("probe", exist_ok=True)
with nse.NseArchive(".cache") as a:
    for name, url in (("adv", nse.adv_url("INE101P01016", date(2026, 11, 25))), ("bhav", nse.bhavcopy_url(date(2026, 12, 10)))):
        try:
            body = a.get(url)
            print(name, url, "->", "404" if body is None else f"{len(body)} bytes")
            if body:
                open(f"probe/{name}", "wb").write(body)
        except Blocked as e:
            print(name, url, "-> REFUSED:", e)
            break
