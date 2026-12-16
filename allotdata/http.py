"""A polite HTTP client for public pages.

- Honest User-Agent (no browser impersonation, no faked headers).
- robots.txt is checked and obeyed.
- At least MIN_INTERVAL seconds between requests to the same host.
- Responses are cached on disk; a cached copy younger than its TTL is used instead of a new request.
- A 403/429 is reported, never retried around: we do not get past bot protection.
"""
import hashlib
import json
import os
import time
import urllib.robotparser
from urllib.parse import urlparse

import requests

USER_AGENT = os.environ.get(
    "ALLOTDATA_USER_AGENT",
    "AllotCheckData/0.1 (public IPO data for the AllotCheck app; low request rate)",
)
MIN_INTERVAL = 3.0


def _read_json(path):
    with open(path) as f:
        return json.load(f)


class Blocked(Exception):
    """The site refused us (robots.txt, 403, 429). Stop; don't work around it."""


class PoliteClient:
    def __init__(self, cache_dir: str, min_interval: float = MIN_INTERVAL, user_agent: str = USER_AGENT, session=None):
        self.cache_dir = cache_dir
        self.min_interval = min_interval
        self.user_agent = user_agent
        self.session = session or requests.Session()
        self._last = {}
        self._robots = {}
        os.makedirs(cache_dir, exist_ok=True)

    def _cache_path(self, url: str) -> str:
        return os.path.join(self.cache_dir, hashlib.sha256(url.encode()).hexdigest()[:32])

    def forget(self, host: str) -> int:
        """Deletes every cached copy that came from [host]."""
        n = 0
        for f in os.listdir(self.cache_dir):
            if not f.endswith(".json"):
                continue
            meta = os.path.join(self.cache_dir, f)
            if urlparse(_read_json(meta).get("url") or "").hostname == host:
                for p in (meta, meta[:-5]):
                    if os.path.exists(p):
                        os.remove(p)
                n += 1
        return n

    def _allowed(self, url: str) -> bool:
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        rp = self._robots.get(base)
        if rp is None:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self._request(base + "/robots.txt")
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])
            except requests.RequestException:
                rp.parse([])
            self._robots[base] = rp
        return rp.can_fetch(self.user_agent, url)

    def _request(self, url: str):
        host = urlparse(url).netloc
        wait = self._last.get(host, 0) + self.min_interval - time.time()
        if wait > 0:
            time.sleep(wait)
        try:
            return self.session.get(url, headers={"User-Agent": self.user_agent}, timeout=120)
        finally:
            self._last[host] = time.time()

    def _download(self, url: str, max_resumes: int = 8) -> bytes:
        """GET the whole body. Large PDFs often drop mid-transfer on the server side; resume with a standard
        Range request from where it stopped (plain, slow, a few times at most)."""
        buf = bytearray()
        for attempt in range(max_resumes + 1):
            host = urlparse(url).netloc
            wait = self._last.get(host, 0) + self.min_interval - time.time()
            if wait > 0:
                time.sleep(wait)
            headers = {"User-Agent": self.user_agent}
            if buf:
                headers["Range"] = f"bytes={len(buf)}-"
            try:
                with self.session.get(url, headers=headers, timeout=120, stream=True) as r:
                    if r.status_code in (401, 403, 429):
                        raise Blocked(f"HTTP {r.status_code} from {host}")
                    if buf and r.status_code != 206:
                        buf.clear()  # server ignored Range: start over
                    r.raise_for_status()
                    for chunk in r.iter_content(256 * 1024):
                        buf.extend(chunk)
                return bytes(buf)
            except (requests.exceptions.ChunkedEncodingError, requests.exceptions.ConnectionError):
                if attempt == max_resumes:
                    raise
            finally:
                self._last[host] = time.time()
        return bytes(buf)

    def get(self, url: str, ttl: float = 6 * 3600, binary: bool = False, cache: bool = True):
        """Returns the body (str or bytes). Raises Blocked or requests.HTTPError. cache=False: don't keep the file
        (large one-off PDFs in the backfill)."""
        path = self._cache_path(url)
        meta = path + ".json"
        if os.path.exists(meta) and time.time() - _read_json(meta)["t"] < ttl:
            with open(path, "rb") as f:
                data = f.read()
            return data if binary else data.decode("utf-8", "replace")
        if not self._allowed(url):
            raise Blocked(f"robots.txt disallows {url}")
        content = self._download(url)
        if not cache:
            return content if binary else content.decode("utf-8", "replace")
        with open(path, "wb") as f:
            f.write(content)
        with open(meta, "w") as f:
            json.dump({"t": time.time(), "url": url}, f)
        return content if binary else content.decode("utf-8", "replace")

    def find(self, url: str, ttl: float = 6 * 3600):
        """Like get(), but None when the page doesn't exist (404/410)."""
        try:
            return self.get(url, ttl=ttl)
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code in (404, 410):
                return None
            raise
