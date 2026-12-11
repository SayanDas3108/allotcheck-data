"""One-off: does NSE's archive serve this runner? Opens two known public files the way a browser tab would."""
import os
import sys

os.makedirs("probe", exist_ok=True)
from playwright.sync_api import sync_playwright  # noqa: E402

URLS = ["https://nsearchives.nseindia.com/corporate/ADV_INE101P01016_25NOV2026.pdf",
        "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_20261210_F_0000.csv.zip"]
with sync_playwright() as p:
    b = p.chromium.launch(headless=True)
    page = b.new_context(accept_downloads=True).new_page()
    for i, u in enumerate(URLS):
        try:
            with page.expect_download(timeout=45000) as d:
                try:
                    page.goto(u, timeout=45000)
                except Exception as e:  # noqa: BLE001 - a download aborts the navigation
                    print("goto:", str(e).splitlines()[0][:160])
            d.value.save_as(f"probe/f{i}")
            print(u, "->", os.path.getsize(f"probe/f{i}"), "bytes")
        except Exception as e:  # noqa: BLE001
            print(u, "-> REFUSED/none:", str(e).splitlines()[0][:160])
            break
        page.wait_for_timeout(3000)
    b.close()
