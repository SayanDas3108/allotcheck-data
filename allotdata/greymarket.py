"""Unofficial figures, kept apart from the official data: IPO grey market premium (GMP) and dealers' prices of unlisted
shares. Written only to public/v1/gmp.json; never to ipos.json, never used for sorting, odds, history or any official
number (owner, 16 Dec 2026; SEBI PR No. 75/2026 asks the market to stop publishing GMP and tells investors not to rely on it).

Rules for a source: its robots.txt allows the page (the polite client checks every address), no legal page of the site
forbids automated access or reuse (all of them read on the `terms` date), the figure is in the public page itself (no
private API, no log-in) and carries its own date. A site that refuses us is skipped for the run and never retried another
way. Every figure keeps its source, link and time. One chart line never mixes two sources.

Switch: rules/rules.json -> "features": {"greyMarket": false} empties gmp.json and hides everything in the app.
"""
import html as _html
import json
import re
from datetime import date, datetime, timedelta, timezone

from .normalize import nkey

IST = timezone(timedelta(hours=5, minutes=30))
SOURCES = {
    "gmpwatch": {"name": "GMPWatch", "kind": "gmp", "host": "www.gmpwatch.in", "terms": "2026-12-16", "list": "https://www.gmpwatch.in/"},
    "ipogyani": {"name": "IPOGyani", "kind": "gmp", "host": "ipogyani.com", "terms": "2026-12-23", "list": "https://ipogyani.com/ipo-gmp-today"},
    "planify": {"name": "Planify", "kind": "unlisted", "host": "www.planify.in", "terms": "2026-12-16", "list": "https://www.planify.in/research-report/"},
}
GMP_ORDER = ("gmpwatch", "ipogyani")      # both read for every IPO; one chart line per source, never mixed (owner, 23 Dec 2026)
MAX_PAGES = 40
MAX_DAYS = 60
MAX_UNLISTED_POINTS = 60
NOTICE = ("Unofficial third-party figures. GMP and unlisted-share dealer quotes are unregulated and unverified; SEBI advises "
          "investors not to rely on GMP (PR No. 75/2026). Not part of the official IPO data and never used with it.")


def _text(s):
    s = re.sub(r"<!--.*?-->", "", s or "", flags=re.S)
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def _amount(s):
    """'₹295' / '+ Rs 100.5' / '-₹4' / '₹1,234' -> number; None when the cell has no figure ('—', '--')."""
    s = _text(s).replace(",", "").replace("−", "-").replace("–", "-")
    m = re.fullmatch(r"([+-]?)\s*(?:₹|Rs\.?)?\s*([+-]?)\s*(\d+(?:\.\d+)?)", s)
    if not m:
        return None
    v = float(m.group(3))
    return -v if "-" in (m.group(1), m.group(2)) else v


def key(name):
    """Company key without a bracketed brand: 'Oravel Stays (OYO)' -> 'ORAVELSTAYS'."""
    return nkey(re.sub(r"\([^)]*\)", " ", name))


def brand(name):
    """The bracketed brand, which a dealer may use as the name: 'Oravel Stays (OYO)' -> 'OYO'."""
    m = re.search(r"\(([^)]{2,40})\)", name)
    k = nkey(m.group(1)) if m else ""
    return k if len(k) >= 3 else None


def _clean(name):
    return re.sub(r"\s+", " ", re.sub(r"\([^)]*\)", " ", name)).strip()


def _exact(page, shown):
    """GMPWatch shows whole rupees and keeps the exact figure in the same cell (₹0.05 is shown as ₹0)."""
    m = re.search(r'data-sort-value="(-?\d+(?:\.\d+)?)"', page)
    return round(float(m.group(1)), 2) if m and abs(float(m.group(1)) - shown) <= 0.5 else shown


def _table(page, *heads):
    """Rows (raw cells) of the first table whose header has every word of [heads]."""
    for t in re.findall(r"<table.*?</table>", page, re.S):
        rows = [[c for c, _ in re.findall(r"(<t([hd])\b[^>]*>.*?</t\2>)", r, re.S)] for r in re.findall(r"<tr.*?</tr>", t, re.S)]
        if rows and all(any(h.lower() in _text(c).lower() for c in rows[0]) for h in heads):
            return [_text(c) for c in rows[0]], rows[1:]
    return [], []


# ---------- GMPWatch ----------
def parse_gmpwatch_list(page, today):
    """Issues that have a date and aren't listed yet -> [{name, url}]."""
    out = {}
    for raw in re.findall(r'data-save-ipo="([^"]+)"', page):
        try:
            r = json.loads(_html.unescape(raw))
        except ValueError:
            continue
        d = r.get("dates") or {}
        if not d.get("open") or (d.get("listing") or "") < today or not str(r.get("url", "")).startswith("https://www.gmpwatch.in/"):
            continue
        out[key(r["name"])] = {"name": _clean(r["name"]), "url": r["url"], "brand": brand(r["name"])}
    return list(out.values())


def parse_gmpwatch(page):
    """Day-wise table of one IPO -> [{date, gmp, at}], oldest first. `at` = the site's own "Last updated" time."""
    heads, rows = _table(page, "GMP date", "Last updated")
    out = []
    for r in rows:
        at = re.search(r'datetime="([^"]+)"', r[-1]) if len(r) == len(heads) else None
        v = _amount(r[1]) if at else None
        if v is None:
            continue
        try:
            t = datetime.fromisoformat(at.group(1)).astimezone(IST)
        except ValueError:
            continue
        out.append({"date": t.date().isoformat(), "gmp": _exact(r[1], v), "at": t.isoformat(timespec="minutes")})
    return sorted(out, key=lambda p: p["date"])


# ---------- IPOGyani ----------
def parse_ipogyani_list(page):
    out = {}
    for path in re.findall(r'href="(/ipo/[a-z0-9-]+/gmp)"', page):
        name = re.sub(r"-ipo$", "", path.split("/")[2]).replace("-", " ").title()
        out[key(name)] = {"name": name, "url": "https://ipogyani.com" + path}
    return list(out.values())


def parse_ipogyani(page):
    """-> [{date, gmp, at}], oldest first, one row per IST day. Since 23 Dec 2026 the page has a table of "Recorded GMP
    observations", each with its own time (several a day: the day's newest is kept); before that, a day-wise table
    ("16 Dec", no year) with one "Last updated" time."""
    new = _ipogyani_observations(page)
    if new:
        return new
    m = re.search(r"Last updated\s*(\d{1,2} \w{3} \d{4}), (\d{1,2}:\d{2} [ap]m) IST", _text(page), re.I)
    if not m:
        return []
    at = datetime.strptime(f"{m.group(1)} {m.group(2).upper()}", "%d %b %Y %I:%M %p").replace(tzinfo=IST)
    _, rows = _table(page, "Date", "GMP", "Est. Listing")
    out = []
    for r in rows:
        d = re.match(r"(\d{1,2} \w{3})\b", _text(r[0])) if len(r) >= 2 else None
        v = _amount(r[1]) if d else None
        if v is None:
            continue
        day = datetime.strptime(f"{d.group(1)} {at.year}", "%d %b %Y").date()
        if day > at.date():
            day = day.replace(year=day.year - 1)
        out.append({"date": day.isoformat(), "gmp": v, "at": at.isoformat(timespec="minutes") if day == at.date() else None})
    return sorted(out, key=lambda p: p["date"])


def _ipogyani_observations(page):
    m = re.search(r'<table[^>]*data-testid="company-gmp-history-table".*?</table>', page or "", re.S)
    if not m:
        return []
    by_day = {}
    for row in re.findall(r"<tr[^>]*company-gmp-history-row-\d+.*?</tr>", m.group(0), re.S):
        t = re.search(r'<time[^>]*dateTime="([^"]+)"', row, re.I)
        v = re.search(r'data-testid="company-gmp-history-value-\d+"[^>]*>(.*?)</td>', row, re.S)
        gmp = _amount(v.group(1)) if v else None
        if not t or gmp is None:
            continue
        try:
            at = datetime.fromisoformat(t.group(1).replace("Z", "+00:00")).astimezone(IST)
        except ValueError:
            continue
        d = at.date().isoformat()
        if d not in by_day or at > by_day[d][0]:
            by_day[d] = (at, gmp)
    return [{"date": d, "gmp": g, "at": a.isoformat(timespec="minutes")} for d, (a, g) in sorted(by_day.items())]


# ---------- Planify (dealer quotes of unlisted shares) ----------
def parse_planify_list(page):
    """{company key: {name, url}} of the companies it has a page for."""
    out = {}
    for path, inner in re.findall(r'<a[^>]+href="(/research-report/[^"/]+/)"[^>]*>(.*?)</a>', page, re.S):
        name = re.sub(r"[\s-]+(unlisted|share|shares|price)\b", "", _text(inner), flags=re.I).replace("-", " ").strip()
        if name and len(name) <= 80:
            out.setdefault(key(name), {"name": name, "url": "https://www.planify.in" + path})
    return out


def parse_planify(page):
    """The page's public price chart -> [{date, price}], oldest first. The page's "As of <today>" line is ignored: it is
    today's date, whatever the price's age."""
    m = re.search(r'"graph"\s*:\s*\{\s*"data"\s*:\s*(\[[^\]]*\])', page)
    out = {}
    for p in json.loads(m.group(1)) if m else []:
        try:
            d = datetime.strptime(p["date"], "%d %B %Y").date().isoformat()
            v = float(p["price"])
        except (KeyError, TypeError, ValueError):
            continue
        if v > 0:
            out[d] = v
    return [{"date": d, "price": out[d]} for d in sorted(out)]


def thin(points):
    """Keeps the points where the price changed, plus the first and the last (the dealer repeats a quote every day)."""
    keep = [p for i, p in enumerate(points) if i in (0, len(points) - 1) or p["price"] != points[i - 1]["price"]]
    return keep[-MAX_UNLISTED_POINTS:]


# ---------- putting it together ----------
def merge(old, new):
    """One source's days: what was stored, replaced by what the site says now for the same day."""
    by = {p["date"]: p for p in old or []}
    by.update({p["date"]: p for p in new})
    return [by[d] for d in sorted(by)][-MAX_DAYS:]


KEEP_DAYS = 45            # an IPO's rows stay this long after their last figure: the app's price chart shows them after listing
RETRY_WAIT_S = 30         # one more try of a source's list page that gave nothing (owner, 23 Dec 2026)


def title(page):
    return ((re.search(r"<title[^>]*>([^<]*)", page or "") or [0, "none"])[1]).strip()[:60]


def collect(client, previous, records, today, log, blocked=Exception, sleep=None):
    """-> (doc, notes, counts). Both sources are read for every IPO and both kept (owner, 23 Dec 2026): the app shows the
    newer of the two when they agree within ₹2, both when they don't, the other when one is missing. [previous] is the
    last gmp.json: every source's rows are kept, with their own old times, until [KEEP_DAYS] after their last figure, so
    a site that gives nothing (down, refused, a bot check) leaves its last good rows in place. [counts] = rows read now
    per source (0 = nothing: the run logs an ERROR and the watchdog opens an issue after two such runs). [records] = our
    official IPO records, used only to know which companies to look for at the unlisted-share dealer."""
    import time as _time
    sleep = sleep or _time.sleep
    ipos, notes, refused, counts = {}, [], set(), {}
    prev = {(r.get("source"), key(r["name"])): r for r in (previous or {}).get("ipos") or [] if r.get("name")}

    def get(src, url, ttl):
        if src in refused:
            return None
        try:
            return client.get(url, ttl=ttl)
        except blocked as e:
            refused.add(src)
            notes.append(f"{src} refused")
            log(f"Grey-market source {src} refused us, skipped: {e}")
        except Exception as e:  # noqa: BLE001 - one page down must not stop the run
            log(f"Grey-market page unreadable ({src}): {type(e).__name__}: {e}")
        return None

    def listed(src, page):
        return (parse_gmpwatch_list(page, today) if src == "gmpwatch" else parse_ipogyani_list(page)) if page else []

    wanted = {}
    for src in GMP_ORDER:
        page = get(src, SOURCES[src]["list"], 3600)
        rows = listed(src, page)
        if not rows and src not in refused:
            # One plain second try, same honest request (never another way round a refusal or a bot check).
            sleep(RETRY_WAIT_S)
            page = get(src, SOURCES[src]["list"], 0)
            rows = listed(src, page)
        if not rows and page is not None:
            notes.append(f"{src}: no list ({len(page)} characters, title \"{title(page)}\")")
        counts[src] = 0
        for r in rows[:MAX_PAGES]:
            k = key(r["name"])
            wanted.setdefault(k, r)
            p = get(src, r["url"], 3600)
            hist = (parse_gmpwatch if src == "gmpwatch" else parse_ipogyani)(p) if p else []
            if not hist:
                continue
            old = prev.get((src, k)) or {}
            ipos[(src, k)] = {"name": r["name"], "source": src, "url": r["url"], "history": merge(old.get("history"), hist)}
            counts[src] += 1
        if counts[src] == 0:
            log(f"ERROR: grey-market source {src} gave 0 rows; its last good rows are kept with their own times")
    # Rows not read now (a site down, an IPO gone from its list after listing): kept with their own times for a while.
    floor = (date.fromisoformat(today) - timedelta(days=KEEP_DAYS)).isoformat()
    for k, r in prev.items():
        if k not in ipos and k[0] in SOURCES and r.get("history") and r["history"][-1]["date"] >= floor:
            ipos[k] = r

    unlisted = []
    names = {}
    for rec in records:
        if rec.get("closeDate") and rec["closeDate"] < (date.fromisoformat(today) - timedelta(days=7)).isoformat():
            continue
        for n in [rec["name"], *(rec.get("aliases") or [])]:
            names[key(n)] = rec["name"]
    for k, r in wanted.items():
        # "Oravel Stays Oyo" (a source that writes the brand behind the name): our Oravel Stays, brand OYO.
        own = next((n for n in names if len(n) >= 8 and k != n and k.startswith(n) and 3 <= len(k) - len(n) <= 6), None)
        if own and k not in names:
            names[k] = names[own]
            r = dict(r, brand=r.get("brand") or k[len(own):])
            for src in GMP_ORDER:
                if (src, k) in ipos:
                    ipos[(src, k)]["name"] = names[own]
        for n in (k, r.get("brand")):
            if n:
                names.setdefault(n, names.get(k, r["name"]))
    page = get("planify", SOURCES["planify"]["list"], 12 * 3600)
    for k, r in (parse_planify_list(page) if page else {}).items():
        if k not in names or len(unlisted) >= MAX_PAGES:
            continue
        p = get("planify", r["url"], 12 * 3600)
        pts = thin(parse_planify(p)) if p else []
        if pts:
            unlisted.append({"name": names[k], "source": "planify", "url": r["url"], "points": pts})
    doc = {"schema": 1, "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "notice": NOTICE,
           "sources": {k: {"name": s["name"], "url": "https://" + s["host"] + "/"} for k, s in SOURCES.items()},
           "ipos": sorted(ipos.values(), key=lambda r: (r["name"], r["source"])), "unlisted": sorted(unlisted, key=lambda r: r["name"])}
    return validate(doc), notes, counts


def empty():
    """What is published while the switch is off."""
    return {"schema": 1, "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "notice": NOTICE,
            "sources": {}, "ipos": [], "unlisted": []}


def validate(doc):
    """Every figure has a known source, a link on that source's own host and a date; nonsense values are dropped."""
    def ok_link(r):
        s = SOURCES.get(r.get("source"))
        return bool(s) and str(r.get("url", "")).startswith(f"https://{s['host']}/") and bool(r.get("name"))

    def dated(p):
        return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.get("date") or ""))

    for r in doc["ipos"]:
        r["history"] = [p for p in r["history"] if dated(p) and -5000 <= p["gmp"] <= 20000]
    for r in doc["unlisted"]:
        r["points"] = [p for p in r["points"] if dated(p) and 0 < p["price"] < 1_000_000]
    doc["ipos"] = [r for r in doc["ipos"] if ok_link(r) and r["history"] and SOURCES[r["source"]]["kind"] == "gmp"]
    doc["unlisted"] = [r for r in doc["unlisted"] if ok_link(r) and r["points"] and SOURCES[r["source"]]["kind"] == "unlisted"]
    return doc
