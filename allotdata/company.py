"""Fallback for the Basis of Allotment: the company's own website, as declared on its SEBI-filed RHP/Prospectus.

Exchanges' archives refuse servers, and the registrars' sites sit behind bot protection, but many companies post the
Basis of Allotment advert on their investor page. We open the home page, follow at most a few same-site links that
look like an investor / IPO / offer-documents page, and take a link whose text or address says "basis of allotment".
Only the company's own domain is fetched (the polite client: honest user agent, robots.txt, ≥ 3 s per host).
"""
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .http import Blocked

_HUB = re.compile(r"investor|\bipo\b|offer\s*doc|public\s*issue|disclosure|shareholder|download", re.I)
_BOA = re.compile(r"basis[\s_-]*of[\s_-]*allot|\bboa\b", re.I)
MAX_HUBS = 5


def _same_site(url, domain):
    host = (urlparse(url).hostname or "").lower()
    return host == domain or host.endswith("." + domain)


def _links(html, base, domain):
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for a in soup.find_all("a", href=True):
        u = urljoin(base, a["href"]).split("#")[0]
        if u.startswith(("http://", "https://")) and _same_site(u, domain):
            out.append((a.get_text(" ", strip=True), u))
    return out


def find_boa(client, website, domain, log=print):
    """URLs of Basis-of-Allotment documents on the company's site (most likely first). Blocked propagates."""
    home = website if website.startswith("http") else "https://" + website
    try:
        links = _links(client.get(home, ttl=86400), home, domain)
    except Blocked:
        raise
    except Exception as e:  # noqa: BLE001 - a dead site is a skip, not a failure
        log(f"company site unreadable ({domain}): {type(e).__name__}")
        return []
    found = [u for t, u in links if _BOA.search(t + " " + u)]
    hubs = []
    for t, u in links:
        if _HUB.search(t + " " + urlparse(u).path) and u not in hubs and u.rstrip("/") != home.rstrip("/"):
            hubs.append(u)
    for hub in hubs[:MAX_HUBS]:
        if found:
            break
        try:
            found += [u for t, u in _links(client.get(hub, ttl=86400), hub, domain) if _BOA.search(t + " " + u)]
        except Blocked:
            raise
        except Exception:  # noqa: BLE001
            continue
    out = []
    for u in found:
        if u in out:
            continue
        if urlparse(u).path.lower().endswith(".pdf"):
            out.append(u)
            continue
        # A web page about the Basis of Allotment: take the PDF(s) it links to on the same site.
        try:
            pdfs = [v for t, v in _links(client.get(u, ttl=86400), u, domain) if urlparse(v).path.lower().endswith(".pdf")]
        except Blocked:
            raise
        except Exception:  # noqa: BLE001
            continue
        pdfs.sort(key=lambda v: not _BOA.search(v))
        out += [v for v in pdfs[:2] if v not in out]
    return out[:3]


def mentions(text, name):
    """The document names the company (first two significant words of its name)."""
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in ("limited", "ltd", "india", "the", "private")][:2]
    flat = re.sub(r"\s+", " ", text.lower())
    return bool(words) and all(w in flat for w in words)
