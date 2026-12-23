"""A polite HTTP client for public pages.

- Honest User-Agent (no browser impersonation, no faked headers).
- robots.txt is checked and obeyed, its Crawl-delay included.
- At least MIN_INTERVAL seconds between requests to the same host.
- Responses are cached on disk; a cached copy younger than its TTL is used instead of a new request.
- A 403/429 is reported, never retried around: we do not get past bot protection.
- A site that doesn't answer is given up for the rest of the run after HOST_STRIKES tries, and the run (or one step of
  it) can have a time limit. On 17 Dec 2026 one slow site held a run for 3 h 25 min.
"""
import contextlib
import hashlib
import json
import os
import time
import urllib.robotparser
from urllib.parse import urlparse

import requests

USER_AGENT = os.environ.get(
    "ALLOTDATA_USER_AGENT",
    "IPOwlData/0.1 (public IPO data for the IPOwl app; low request rate)",
)
MIN_INTERVAL = 3.0
TIMEOUT = (10, 45)       # s to connect, s without a single byte
HOST_STRIKES = 3         # unanswered requests in a row before a host is left alone for this run
MAX_FILE_S = 15 * 60     # one file, with all its resumes


def _read_json(path):
    with open(path) as f:
        return json.load(f)


class Blocked(Exception):
    """The site refused us (robots.txt, 403, 429). Stop; don't work around it."""


class GivenUp(requests.ConnectionError):
    """Not asked: the host didn't answer earlier in this run, or the time for this step is up. Says nothing about the
    document itself, so callers must not count it as "read" or "tried"."""


def no_answer(e) -> bool:
    """The network failed (timeout, dropped connection, given up), as opposed to an answer such as 404 or a bad file."""
    return isinstance(e, (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError))


class PoliteClient:
    def __init__(self, cache_dir: str, min_interval: float = MIN_INTERVAL, user_agent: str = USER_AGENT, session=None):
        self.cache_dir = cache_dir
        self.min_interval = min_interval
        self.user_agent = user_agent
        self.session = session or requests.Session()
        self._last = {}
        self._robots = {}
        self._delay = {}
        self._strikes = {}
        self.deadline = None        # time.monotonic() after which nothing new is requested (cached copies still work)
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

    @contextlib.contextmanager
    def limit(self, seconds):
        """Inside: no new request once [seconds] are over (or the run's own deadline, if that is earlier)."""
        old, mine = self.deadline, time.monotonic() + seconds
        self.deadline = mine if old is None else min(old, mine)
        try:
            yield self
        finally:
            self.deadline = old

    def out_of_time(self) -> bool:
        return self.deadline is not None and time.monotonic() >= self.deadline

    def _check(self, host):
        if self.out_of_time():
            raise GivenUp("no time left for this step")
        if self._strikes.get(host, 0) >= HOST_STRIKES:
            raise GivenUp(f"{host} did not answer {HOST_STRIKES} times on this run")

    def _allowed(self, url: str) -> bool:
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        rp = self._robots.get(base)
        if rp is None:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self._request(base + "/robots.txt")
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])
            except GivenUp:
                raise
            except requests.RequestException:
                rp.parse([])
            self._robots[base] = rp
            # A site's own "Crawl-delay" (IPOGyani asks 10 s, read 23 Dec 2026) is kept between our requests too.
            try:
                d = rp.crawl_delay(self.user_agent)
            except Exception:  # noqa: BLE001 - a malformed line counts as none
                d = None
            if d:
                self._delay[p.netloc] = float(d)
        return rp.can_fetch(self.user_agent, url)

    def interval(self, host: str) -> float:
        """Seconds between two requests to [host]: ours, or the site's Crawl-delay when that is longer."""
        return max(self.min_interval, self._delay.get(host, 0.0))

    def _request(self, url: str):
        host = urlparse(url).netloc
        self._check(host)
        wait = self._last.get(host, 0) + self.interval(host) - time.time()
        if wait > 0:
            time.sleep(wait)
        try:
            r = self.session.get(url, headers={"User-Agent": self.user_agent}, timeout=TIMEOUT)
            self._strikes[host] = 0
            return r
        except (requests.Timeout, requests.ConnectionError):
            self._strikes[host] = self._strikes.get(host, 0) + 1
            raise
        finally:
            self._last[host] = time.time()

    def _download(self, url: str, max_resumes: int = 8) -> bytes:
        """GET the whole body. Large PDFs often drop mid-transfer on the server side; resume with a standard
        Range request from where it stopped (plain, slow, a few times at most)."""
        buf, start = bytearray(), time.monotonic()
        for attempt in range(max_resumes + 1):
            host = urlparse(url).netloc
            self._check(host)
            if time.monotonic() - start > MAX_FILE_S:
                raise GivenUp(f"{host}: the file took longer than {MAX_FILE_S // 60} min")
            had = len(buf)
            wait = self._last.get(host, 0) + self.interval(host) - time.time()
            if wait > 0:
                time.sleep(wait)
            headers = {"User-Agent": self.user_agent}
            if buf:
                headers["Range"] = f"bytes={len(buf)}-"
            try:
                with self.session.get(url, headers=headers, timeout=TIMEOUT, stream=True) as r:
                    if r.status_code in (401, 403, 429):
                        raise Blocked(f"HTTP {r.status_code} from {host}")
                    if buf and r.status_code != 206:
                        buf.clear()  # server ignored Range: start over
                    r.raise_for_status()
                    for chunk in r.iter_content(256 * 1024):
                        buf.extend(chunk)
                self._strikes[host] = 0
                return bytes(buf)
            except (requests.exceptions.ChunkedEncodingError, requests.exceptions.ConnectionError, requests.Timeout):
                # Bytes arrived: the site is alive and the file is resumed. Nothing at all: a strike.
                self._strikes[host] = 0 if len(buf) > had else self._strikes.get(host, 0) + 1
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
