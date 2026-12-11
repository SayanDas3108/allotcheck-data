"""NSE's public file archive (nsearchives.nseindia.com): Basis of Allotment adverts and the daily bhavcopy.

Download-only, through Playwright's own browser request context (its default user agent; no faked headers), one
request at a time, ≥ MIN_INTERVAL s apart, files cached on disk (a 404 is cached too, so a missing file is not asked
for again soon). Only this host. A 401/403/429 or a dropped connection means NSE refused us: raise Blocked and stop.
"""
import hashlib
import json
import os
import time
from urllib.parse import urlparse

from .http import Blocked

HOST = "nsearchives.nseindia.com"
MIN_INTERVAL = 3.0
MISSING_TTL = 3 * 86400


def adv_url(isin, day):
    """The exchange's advert file for an issuer on a day, e.g. ADV_INE101P01016_25NOV2026.pdf."""
    return f"https://{HOST}/corporate/ADV_{isin}_{day.strftime('%d%b%Y').upper()}.pdf"


def bhavcopy_url(day):
    return f"https://{HOST}/content/cm/BhavCopy_NSE_CM_0_0_0_{day.strftime('%Y%m%d')}_F_0000.csv.zip"


class NseArchive:
    def __init__(self, cache_dir, min_interval=MIN_INTERVAL):
        self.cache_dir, self.min_interval = cache_dir, min_interval
        os.makedirs(cache_dir, exist_ok=True)
        self._last = 0.0
        self._pw = self._browser = self._ctx = None
        self.requests = 0

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=True)
        self._ctx = self._browser.new_context()
        return self

    def __exit__(self, *a):
        try:
            self._browser and self._browser.close()
        finally:
            self._pw and self._pw.stop()

    def _path(self, url):
        return os.path.join(self.cache_dir, "nse_" + hashlib.sha256(url.encode()).hexdigest()[:32])

    def get(self, url, ttl=365 * 86400):
        """Bytes, or None when the file does not exist (404). Raises Blocked when NSE refuses."""
        if (urlparse(url).hostname or "") != HOST:
            raise Blocked(f"not the NSE archive: {url}")
        path = self._path(url)
        meta = path + ".json"
        if os.path.exists(meta):
            with open(meta) as f:
                m = json.load(f)
            age = time.time() - m["t"]
            if m.get("missing") and age < MISSING_TTL:
                return None
            if not m.get("missing") and age < ttl:
                with open(path, "rb") as f:
                    return f.read()
        wait = self._last + self.min_interval - time.time()
        if wait > 0:
            time.sleep(wait)
        try:
            self.requests += 1
            r = self._ctx.request.get(url, timeout=60000, fail_on_status_code=False)
        except Exception as e:  # noqa: BLE001 - reset / protocol error = refused
            raise Blocked(f"{HOST} dropped the connection ({str(e).splitlines()[0][:120]})")
        finally:
            self._last = time.time()
        if r.status in (401, 403, 429):
            raise Blocked(f"HTTP {r.status} from {HOST}")
        if r.status == 404:
            with open(meta, "w") as f:
                json.dump({"t": time.time(), "url": url, "missing": True}, f)
            return None
        if r.status != 200:
            raise RuntimeError(f"HTTP {r.status} for {url}")
        body = r.body()
        with open(path, "wb") as f:
            f.write(body)
        with open(meta, "w") as f:
            json.dump({"t": time.time(), "url": url}, f)
        return body
