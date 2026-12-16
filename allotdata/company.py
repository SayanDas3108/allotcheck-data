"""The Basis of Allotment on the company's own website, as declared on its SEBI-filed RHP/Prospectus.

Exchanges' archives refuse servers, and most registrars' sites sit behind bot protection, but many companies post the
Basis of Allotment advert on their investor page. We start at the home page and the sitemap the site publishes, follow
same-site links that look like an investor / IPO / offer-documents page (a few levels, at most MAX_PAGES pages), and
take a link whose text or address says "basis of allotment". Only the company's own domain is fetched (the polite
client: honest user agent, robots.txt, ≥ 3 s per host); a refusal ends the search of that site.
"""
import re
from urllib.parse import unquote, urljoin, urlparse

from bs4 import BeautifulSoup

from .http import Blocked

_BOA = re.compile(r"basis[\s_+-]*(?:of|for)?[\s_+-]*(?:the[\s_+-]*)?allot|\bboa\b|(?<![a-z])boa(?![a-z])|allotment[\s_+-]*(?:ad|advert)", re.I)
# Most promising first: an IPO page beats an investor page beats a general one.
_HUBS = (re.compile(r"\bipo\b|public[\s_-]*issue|offer[\s_-]*doc|offer[\s_-]*relat|\br?hp\b|prospectus|post[\s_-]*(?:issue|offer)", re.I),
         re.compile(r"investor|shareholder|disclosure|regulation[\s_-]*46", re.I),
         re.compile(r"announce|newspaper|advert|publication|download|document|notice|financ|filing|corporate[\s_-]*(?:gov|info)|stock[\s_-]*exch", re.I))
_FILE = re.compile(r"\.(?:jpe?g|png|gif|svg|webp|zip|docx?|xlsx?|pptx?|mp4|css|js)$", re.I)
MAX_PAGES = 14
MAX_DEPTH = 3


def _same_site(url, domain):
    host = (urlparse(url).hostname or "").lower()
    return host == domain or host.endswith("." + domain)


def _path(url):
    p = urlparse(url)
    return unquote(p.path + ("?" + p.query if p.query else ""))


def _links(html, base, domain, elsewhere=None):
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for a in soup.find_all("a", href=True):
        u = urljoin(base, a["href"].strip()).split("#")[0]
        if not u.startswith(("http://", "https://")):
            continue
        # A bare "View" / "Download" link: the row or list item it stands in names the document.
        text = a.get_text(" ", strip=True) or a.get("title") or a.get("aria-label") or ""
        if len(text) < 15:
            row = a.find_parent(["tr", "li"])
            around = row.get_text(" ", strip=True) if row and len(row.find_all("a", href=True)) == 1 else ""
            text = (text + " " + around) if len(around) < 160 else text
        if _same_site(u, domain):
            out.append((text, u))
        elif elsewhere is not None and _BOA.search(text + " " + _path(u)):
            elsewhere.append(u)
    return out


def _rank(text, url):
    t = text + " " + _path(url)
    return next((k for k, rx in enumerate(_HUBS) if rx.search(t)), None)


def _sitemap(client, home, domain):
    """Addresses from the site's own sitemap (and one level of its index)."""
    out = []
    root = urljoin(home, "/")
    todo, seen = [root + "sitemap.xml", root + "sitemap_index.xml"], 0
    while todo and seen < 6:
        url = todo.pop(0)
        seen += 1
        try:
            locs = re.findall(r"<loc>\s*(?:<!\[CDATA\[)?\s*(.*?)\s*(?:\]\]>)?\s*</loc>", client.get(url, ttl=7 * 86400), re.S)
        except Blocked:
            raise
        except Exception:  # noqa: BLE001 - no sitemap
            continue
        if url.endswith("sitemap.xml") and locs and todo:
            todo = todo[1:] if todo[0].endswith("sitemap_index.xml") else todo
        for u in locs:
            if not _same_site(u, domain):
                continue
            if u.endswith(".xml"):
                if re.search(r"page|doc|investor|media|attach|post", u, re.I):
                    todo.append(u)
            else:
                out.append(("", u))
    return out


def find_boa(client, website, domain, log=print, elsewhere=None, render=None):
    """URLs of Basis-of-Allotment documents on the company's site (most likely first). Blocked propagates.
    [elsewhere] collects Basis-of-Allotment links that lead to another host: never fetched, only counted.
    [render] (url -> html) is used for pages that arrive without any link (sites drawn by JavaScript)."""
    home = website if website.startswith("http") else "https://" + website
    found, seen, queue, pages = [], set(), [], 0

    def take(links, depth):
        for t, u in links:
            key = u.rstrip("/")
            if key in seen:
                continue
            if _BOA.search(t + " " + _path(u)):
                seen.add(key)
                found.append(u)
                continue
            path = urlparse(u).path.lower()
            rank = _rank(t, u)
            if rank is None or path.endswith(".pdf") or _FILE.search(path) or depth > MAX_DEPTH:
                continue
            seen.add(key)
            queue.append((rank, depth, len(queue), u))

    def read(url):
        html = client.get(url, ttl=7 * 86400)
        links = _links(html, url, domain, elsewhere)
        if render and len(links) < 3:
            links = _links(render(url) or "", url, domain, elsewhere) or links
        return links

    seen.add(home.rstrip("/"))
    try:
        take(read(home), 1)
    except Blocked:
        raise
    except Exception as e:  # noqa: BLE001 - a dead site is a skip, not a failure
        log(f"company site unreadable ({domain}): {type(e).__name__}")
        return []
    if not found:
        take(_sitemap(client, home, domain), 1)
    while queue and not found and pages < MAX_PAGES:
        queue.sort()
        _, depth, _, url = queue.pop(0)
        pages += 1
        try:
            take(read(url), depth + 1)
        except Blocked:
            raise
        except Exception:  # noqa: BLE001
            continue
    out = []
    for u in found[:8]:
        if u in out:
            continue
        if urlparse(u).path.lower().endswith(".pdf"):
            out.append(u)
            continue
        # A web page about the Basis of Allotment: take the PDF(s) it links to on the same site.
        try:
            links = read(u)
        except Blocked:
            raise
        except Exception:  # noqa: BLE001
            continue
        pdfs = [v for t, v in links if urlparse(v).path.lower().endswith(".pdf")]
        pdfs.sort(key=lambda v: not _BOA.search(_path(v)))
        out += [v for v in pdfs[:2] if v not in out]
    return out[:4]


def mentions(text, name):
    """The document names the company (first two significant words of its name)."""
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in ("limited", "ltd", "india", "the", "private")][:2]
    flat = re.sub(r"\s+", " ", text.lower())
    return bool(words) and all(w in flat for w in words)


def domain_of(site):
    """"https://www.example.com/x" -> "example.com"."""
    host = urlparse(site if "//" in site else "https://" + site).hostname or ""
    return host.lower().removeprefix("www.")
