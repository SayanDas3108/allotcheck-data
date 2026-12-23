"""Fallback for the IPO LIST only (owner, 17 Dec 2026): name, dates, price band, lot size and exchange of open and upcoming
IPOs from third-party sites whose terms allow reuse. Written to public/v1/fallback.json, its own file. The app uses a row
only while its own read of that exchange's list fails, and labels it with the site's name; exchange data always wins.

Sources: GMPWatch first, IPOGyani fills what it doesn't have. robots.txt and every legal page of both were read on
16 Dec 2026: nothing forbids automated access or reuse. NOT used: Groww (terms read 17 Dec 2026: section IV.2 forbids
copying, redistributing or entering its content into a database) and Chittorgarh (forbids automated access).

Only the fields above are kept: no grey-market price, no subscription figure, no opinion.
"closed" (owner, 22 Dec 2026): the same fields for issues closed in the last 45 days, read from the same list pages, so a
fresh install isn't missing them while the phone hasn't read the exchanges' own past lists yet.
The same pages are already fetched for gmp.json, so this step costs no extra request while that step runs first.

`coverage` = the daily check on our side: what these sites list against our own records (SEBI). An open mainboard IPO that
we don't have becomes a needs-review issue. NSE and BSE lists are compared on the phone (servers may not read them).
"""
import html as _html
import json
import re
from datetime import date, datetime, timedelta, timezone

from .greymarket import MAX_PAGES, SOURCES, _clean, _text, key

ORDER = ("gmpwatch", "ipogyani")
LOOK_AHEAD_DAYS = 60
EXCHANGES = {"BSE, NSE": ["BSE", "NSE"], "NSE, BSE": ["BSE", "NSE"], "BSE SME": ["BSE"], "NSE SME": ["NSE"], "NSE EMERGE": ["NSE"],
             "BSE": ["BSE"], "NSE": ["NSE"]}


def _day(s):
    try:
        return date.fromisoformat(s or "").isoformat()
    except ValueError:
        return None


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if 0 < f < 1_000_000 else None


def _lot(v):
    """A lot of 1 is the sites' placeholder for "not announced"."""
    n = _num(v)
    return int(n) if n and n > 1 else None


def _not_an_ipo(name):
    """InvITs and REITs are trust units, not company shares."""
    return re.search(r"\b(invit|reit)\b", name, re.I) is not None


def parse_gmpwatch(page):
    out = []
    for raw in re.findall(r'data-save-ipo="([^"]+)"', page):
        try:
            r = json.loads(_html.unescape(raw))
        except ValueError:
            continue
        d = r.get("dates") or {}
        kind = str(r.get("type") or "").upper()
        url = str(r.get("url") or "")
        if kind not in ("SME", "MAINBOARD") or not url.startswith("https://www.gmpwatch.in/"):
            continue
        out.append({"name": _clean(r.get("name") or ""), "segment": "SME" if kind == "SME" else "MAINBOARD", "exchanges": [],
                    "openDate": _day(d.get("open")), "closeDate": _day(d.get("close")), "priceLow": None,
                    "priceHigh": _num(r.get("price")), "lotSize": _lot(r.get("lot_size")), "url": url})
    return out


def details_gmpwatch(page):
    """The IPO's own page: "Listing at" and "Price band" from its <dt>/<dd> table."""
    dd = {_text(a).lower(): _text(b) for a, b in re.findall(r"<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", page, re.S)}
    out = {"exchanges": EXCHANGES.get(dd.get("listing at", "").upper(), [])}
    n = [float(x.replace(",", "")) for x in re.findall(r"₹\s*([\d,]+(?:\.\d+)?)", dd.get("price band", ""))]
    if n:
        out["priceLow"], out["priceHigh"] = n[0], n[-1]
    return out


def parse_ipogyani(page):
    """The list the page itself carries for its table (JSON inside the page's own script)."""
    out = {}
    s = page.replace('\\"', '"')
    for m in re.finditer(r'\{"id":\d+,"name":"([^"]+)","slug":"[a-z0-9-]+"', s):
        body = s[m.start():m.start() + 1500]
        nxt = body.find('{"id":', 5)
        body = body[:nxt] if nxt > 0 else body

        def f(k):
            x = re.search(rf'"{k}":(?:"([^"]*)"|([\d.]+))', body)
            return (x.group(1) or x.group(2)) if x else None
        ex = f("exchange") or ""
        out.setdefault(key(m.group(1)), {
            "name": _clean(m.group(1)), "segment": "SME" if "SME" in ex.upper() else "MAINBOARD",
            "exchanges": ["BSE", "NSE"] if ex == "Mainboard" else EXCHANGES.get(ex.upper(), []),
            "openDate": _day(f("openDate")), "closeDate": _day(f("closeDate")),
            "priceLow": _num(f("priceMin")), "priceHigh": _num(f("priceMax")), "lotSize": _lot(f("lotSize"))})
    return list(out.values())


def current(r, today):
    last = (date.fromisoformat(today) + timedelta(days=LOOK_AHEAD_DAYS)).isoformat()
    return bool(r["name"]) and r["openDate"] and r["closeDate"] and r["openDate"] <= r["closeDate"] \
        and r["closeDate"] >= today and r["openDate"] <= last


CLOSED_DAYS = 45


def recent(r, today):
    """Closed in the last [CLOSED_DAYS] days (owner, 22 Dec 2026, F1: a fresh install shows the same closed issues)."""
    first = (date.fromisoformat(today) - timedelta(days=CLOSED_DAYS)).isoformat()
    return bool(r["name"]) and r["openDate"] and r["closeDate"] and r["openDate"] <= r["closeDate"] \
        and first <= r["closeDate"] < today


RETRY_WAIT_S = 30


def collect(client, previous, records, today, log, blocked=Exception, sleep=None):
    """-> (doc, coverage, notes, counts). [previous] = the last fallback.json: a site that gives nothing now (down, refused,
    a bot check) keeps its last good rows, with their own older time (owner, 23 Dec 2026). [counts] = rows per site now.

    doc["closed"]: issues closed in the last 45 days, from the same list pages (no extra request, no detail page): the app
    shows one when no exchange list it has read carries it (owner, 23 Dec 2026, BSE's short historical list)."""
    import time as _time
    sleep = sleep or _time.sleep
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    notes, rows, refused, seen, closed, counts = [], {}, set(), {}, {}, {}

    def get(src, url, ttl=3600):
        if src in refused:
            return None
        try:
            return client.get(url, ttl=ttl)
        except blocked as e:
            refused.add(src)
            notes.append(f"{src} refused")
            log(f"List source {src} refused us, skipped: {e}")
        except Exception as e:  # noqa: BLE001 - one page down must not stop the run
            log(f"List page unreadable ({src}): {type(e).__name__}: {e}")
        return None

    def parse(src, page):
        return (parse_gmpwatch(page) if src == "gmpwatch" else parse_ipogyani(page)) if page else []

    for src in ORDER:
        page = get(src, SOURCES[src]["list"])
        all_rows = parse(src, page)
        if not all_rows and src not in refused:
            sleep(RETRY_WAIT_S)                       # one plain second try, the same honest request
            page = get(src, SOURCES[src]["list"], ttl=0)
            all_rows = parse(src, page)
        counts[src] = len(all_rows)
        if not all_rows:
            log(f"ERROR: list source {src} gave 0 rows; its last good rows are kept")
            if page is not None:
                notes.append(f"{src}: no list in the page")
            continue
        found = [r for r in all_rows if current(r, today)]
        seen[src] = [r for r in found if not _not_an_ipo(r["name"])]
        for r in all_rows:
            if recent(r, today) and not _not_an_ipo(r["name"]):
                c = {k: v for k, v in r.items() if k != "url"}
                k = key(r["name"])
                if k in closed:
                    if not closed[k]["exchanges"] and c["exchanges"]:
                        closed[k]["exchanges"] = c["exchanges"]
                    continue
                closed[k] = dict(c, source=SOURCES[src]["name"], asOf=now)
        for r in seen[src][:MAX_PAGES]:
            k = key(r["name"])
            url = r.pop("url", None)
            if url:
                p = get(src, url)
                r.update(details_gmpwatch(p) if p else {})
            if k in rows:
                old = rows[k]
                if not old["exchanges"] and r["exchanges"]:       # only empty fields, never a mix of two dates
                    old["exchanges"] = r["exchanges"]
                continue
            rows[k] = dict(r, source=SOURCES[src]["name"], asOf=now)
    # A site that gave nothing now: its last good rows stay (with their own time), where the other site hasn't the issue.
    names = {src: SOURCES[src]["name"] for src in ORDER}
    for src in ORDER:
        if counts.get(src):
            continue
        for r in (previous or {}).get("ipos") or []:
            if r.get("source") == names[src] and current(r, today):
                rows.setdefault(key(r["name"]), r)
        for r in (previous or {}).get("closed") or []:
            if r.get("source") == names[src] and recent(r, today):
                closed.setdefault(key(r["name"]), r)
    doc = {"schema": 1, "generated": now, "ipos": sorted(rows.values(), key=lambda r: (r["openDate"], r["name"])),
           "closed": sorted(closed.values(), key=lambda r: (r["closeDate"], r["name"]), reverse=True)}
    return doc, coverage(seen, rows, records, today), notes, counts


def coverage(seen, rows, records, today):
    """What the sites list against our own records. SEBI has no SME documents, so only the mainboard counts as missing."""
    ours = {key(n) for rec in records for n in [rec["name"], *(rec.get("aliases") or [])]}

    def have(k):
        return k in ours or any(len(o) >= 8 and len(k) >= 8 and (k.startswith(o) or o.startswith(k)) for o in ours)
    table = [{"name": r["name"], "segment": r["segment"], "exchanges": r["exchanges"], "openDate": r["openDate"],
              "closeDate": r["closeDate"], "official": have(k),
              "sites": [SOURCES[s]["name"] for s in ORDER if any(key(x["name"]) == k for x in seen.get(s, []))]}
             for k, r in rows.items()]
    soon = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
    return {"date": today, "table": sorted(table, key=lambda r: (r["openDate"], r["name"])),
            "missing": sorted(r["name"] for r in table if r["segment"] == "MAINBOARD" and not r["official"] and r["openDate"] <= soon)}


def empty():
    return {"schema": 1, "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "ipos": [], "closed": []}
