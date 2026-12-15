"""Published IPO views of SEBI-registered research analysts, from the analysts' own public pages.

What is kept for an IPO: the analyst's name, SEBI research-analyst number, the verdict word(s), the date and the link to
the note. Never any report text. AllotCheck shows these with attribution and gives no advice of its own.

Rules for a source (owner, 15 Dec 2026): registration checked on SEBI's list of registered intermediaries; robots.txt
obeyed by the shared polite client; a site whose terms forbid automated access, or that refuses us, is skipped; no
social media, no unregistered reviewers, no grey-market sites, no aggregators. A page that doesn't print the registered
number is ignored.
"""
import html as _html
import re
from datetime import date, datetime

from .normalize import nkey

# `checked` = day the number and name were confirmed on
# https://www.sebi.gov.in/sebiweb/other/OtherAction.do?doRecognisedFpi=yes&intmId=14
SOURCES = {
    "canara": {"name": "Canara Bank Securities", "raNo": "INH000001253", "checked": "2026-12-15", "host": "canmoney.in",
               "list": "https://www.canmoney.in/researchipo"},
    "kc": {"name": "KC Securities (Kantilal Chhaganlal)", "raNo": "INH000001428", "checked": "2026-12-15", "host": "kcsecurities.com",
           "list": "https://kcsecurities.com/page-sitemap.xml"},
    "sushil": {"name": "Sushil Finance", "raNo": "INH000000867", "checked": "2026-12-15", "host": "sushilfinance.com",
               "page": "https://www.sushilfinance.com/blogs/IPO-Note/{slug}-IPO"},
}
VERDICTS = ("SUBSCRIBE", "LONG_TERM", "NEUTRAL", "AVOID")
MAX_ORIGINAL = 60


def verdict(words):
    """The analyst's own words -> one of VERDICTS, or None when they don't say (then nothing is shown)."""
    w = re.sub(r"[\s\-–—]+", " ", (words or "").lower()).strip()
    if re.search(r"\bavoid\b|\b(?:do not|don't|not) (?:subscribe|apply)\b|\bskip\b", w):
        return "AVOID"
    if re.search(r"\bneutral\b|\bcautious\b", w):
        return "NEUTRAL"
    if re.search(r"\bsubscribe\b|\bapply\b", w):
        return "LONG_TERM" if re.search(r"\blong term\b", w) and not re.search(r"listing gain", w) else "SUBSCRIBE"
    return None


def _text(s):
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def _day(s, *formats):
    for f in formats:
        try:
            return datetime.strptime(s.strip(), f).date().isoformat()
        except ValueError:
            pass
    return None


def _view(key, words, day, url):
    words = _text(words)
    v = verdict(words)
    if not v or not day or not url.startswith("https://") or len(words) > MAX_ORIGINAL:
        return None
    s = SOURCES[key]
    return {"source": key, "name": s["name"], "raNo": s["raNo"], "verdict": v, "original": words, "date": day, "url": url}


def parse_canara(page):
    """The "IPO/FPO/OFS" research table: date, company, recommendation, PDF. -> [(company, view)]"""
    if SOURCES["canara"]["raNo"] not in page:
        return []
    out = []
    for day, name, words, url in re.findall(
            r"<td>\s*(\w{3} \d{1,2},\s*\d{4})\s*</td>\s*<td>(.*?)</td>\s*<td>(.*?)</td>\s*<td>\s*<a href=['\"]([^'\"]+)['\"]", page, re.S):
        v = _view("canara", words, _day(re.sub(r",\s*", ",", day), "%b %d,%Y"), re.sub(r"(?<!:)//+", "/", url))
        if v:
            out.append((_text(name), v))
    return out


def kc_pages(sitemap):
    """Links of KC's per-IPO report pages, from its sitemap."""
    return [u for u in re.findall(r"<loc>\s*(https://kcsecurities\.com/ipo-report/[^<\s]+)\s*</loc>", sitemap)
            if not u.rstrip("/").endswith("/ipo-report")]


def parse_kc(page, url):
    """One report page -> (company, view) or None."""
    if SOURCES["kc"]["raNo"] not in page:
        return None
    h1 = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S)
    words = re.search(r"Our view:\s*(.*?)</(?:strong|p)>", page, re.S | re.I)
    day = re.search(r'"datePublished"\s*:\s*"(\d{4}-\d{2}-\d{2})', page)
    if not (h1 and words and day):
        return None
    v = _view("kc", words.group(1), day.group(1), url)
    return (re.sub(r"\s*IPO\b.*$", "", _text(h1.group(1)), flags=re.I), v) if v else None


def sushil_url(name):
    """The public address of Sushil's note for an IPO: the company name with dashes."""
    words = re.findall(r"[A-Za-z0-9&]+", name.replace("&", " and "))
    words = [w if not w.isupper() or len(w) <= 3 else w.title() for w in words]
    return SOURCES["sushil"]["page"].format(slug="-".join(words))


def parse_sushil(page, url):
    """One note page -> (company, view) or None."""
    if SOURCES["sushil"]["raNo"] not in page:
        return None
    badge = re.search(r'class="analyst-badge"[^>]*>(.*?)</span>', page, re.S)
    title = re.search(r"<title[^>]*>(.*?)</title>", page, re.S)
    day = re.search(r'class="minutes"[^>]*>\s*(\d{1,2} \w+ \d{4})', page)
    if not (badge and title and day):
        return None
    v = _view("sushil", re.sub(r"^.*?:\s*", "", _text(badge.group(1))), _day(day.group(1), "%d %B %Y", "%d %b %Y"), url)
    return (re.sub(r"\s*IPO\b.*$", "", _text(title.group(1)), flags=re.I), v) if v else None


def wanted(rec, today):
    """Views are shown only while an issue is upcoming or open."""
    c = rec.get("closeDate")
    return bool(c) and c >= today


def merge(old, new, read):
    """Views of the sources read now replace the stored ones; a source that couldn't be read keeps what it had."""
    keep = [v for v in old or [] if v.get("source") not in read and v.get("source") in SOURCES]
    return sorted(keep + new, key=lambda v: (v["date"], v["name"]), reverse=True)


def fits(rec, view, today):
    """A note about this issue: dated at most 30 days before the opening day, not after today."""
    o = rec.get("openDate")
    if view["date"] > today:
        return False
    return not o or (date.fromisoformat(o) - date.fromisoformat(view["date"])).days <= 30


def collect(client, records, today, log, blocked=Exception):
    """-> ({nkey: [view]}, {sources read}, notes). One list page per source, one page per open/upcoming issue."""
    recs = {nkey(r["name"]): r for r in records if wanted(r, today)}
    for r in list(recs.values()):
        for a in r.get("aliases") or []:
            recs.setdefault(nkey(a), r)
    out, read, notes = {}, set(), []
    if not recs:
        return out, read, notes

    def add(company, v):
        r = recs.get(nkey(company))
        if r and fits(r, v, today):
            out.setdefault(nkey(r["name"]), []).append(v)

    def source(key, fn):
        try:
            fn()
            read.add(key)
        except blocked as e:
            notes.append(f"{key} refused")
            log(f"Analyst source {key} refused us, skipped: {e}")
        except Exception as e:  # noqa: BLE001 - one site down must not stop the run
            notes.append(f"{key} unreadable")
            log(f"Analyst source {key} unreadable: {type(e).__name__}: {e}")

    def canara():
        page = client.get(SOURCES["canara"]["list"], ttl=3 * 3600)
        rows = parse_canara(page)
        if not rows:
            raise ValueError("no recommendation table")
        for company, v in rows:
            add(company, v)

    def kc():
        for u in kc_pages(client.get(SOURCES["kc"]["list"], ttl=3 * 3600)):
            slug = nkey(u.rstrip("/").rsplit("/", 1)[-1].replace("-", " "))
            if not any(slug.startswith(k[:10]) or k.startswith(re.sub(r"(IPO|NOTE)+$", "", slug)) for k in recs):
                continue
            hit = parse_kc(client.get(u, ttl=12 * 3600), u)
            if hit:
                add(*hit)

    def sushil():
        for r in {id(r): r for r in recs.values()}.values():
            if r.get("segment") == "SME":
                continue
            u = sushil_url(r["name"])
            page = client.find(u, ttl=12 * 3600)
            hit = page and parse_sushil(page, u)
            if hit:
                add(*hit)

    for key, fn in (("canara", canara), ("kc", kc), ("sushil", sushil)):
        source(key, fn)
    return out, read, notes
