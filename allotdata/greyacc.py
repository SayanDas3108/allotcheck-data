"""How close each unofficial grey-market source came to the official listing price (owner, 23 Dec 2026).

For every IPO that lists, each source's last grey-market price before listing (upper issue price + its premium) is set
against the official listing-day open from BSE's bhavcopy (the listing days the service already publishes). Per source,
over its last [LAST] IPOs: how many, the median error in % of the listing price, and how often it had the direction right
(above / at / below the issue price). Shown only behind the ⓘ of the app's price chart, next to the unofficial figures;
nothing official reads it.

The sources' day-by-day figures are kept in data/grey_history.json (gmp.json keeps only the recent ones). The first run
fills it from the git history of public/v1/gmp.json, so the tracker starts from everything published since 16 Dec 2026.
"""
import json
import os
import statistics
import subprocess
from datetime import date, datetime, timedelta, timezone

from . import greymarket as g

LAST = 20
STALE_DAYS = 3           # a source's last figure more than this before listing day doesn't count as its call
HISTORY_DAYS = 400
OPEN = (10, 0)           # listing-day trading starts 10:00 IST: a figure stamped later that day came after the fact
IST = timezone(timedelta(hours=5, minutes=30))


def _k(name):
    return g.key(name)


def same(a, b):
    """Two names of one company: equal keys, or one a prefix of the other (8+ characters), as in bhav._matches."""
    a, b = _k(a), _k(b)
    return bool(a and b) and (a == b or (min(len(a), len(b)) >= 8 and (a.startswith(b) or b.startswith(a))))


def remember(kept, rows, today):
    """kept + the rows of a gmp.json -> one row per (source, company), histories merged; old ones dropped."""
    by = {(r["source"], _k(r["name"])): dict(r) for r in kept or [] if r.get("name") and r.get("source")}
    for r in rows or []:
        if not (r.get("name") and r.get("source") in g.SOURCES and g.SOURCES[r["source"]]["kind"] == "gmp"):
            continue
        k = (r["source"], _k(r["name"]))
        old = by.get(k) or {}
        by[k] = {"name": old.get("name") or r["name"], "source": r["source"], "url": r.get("url"),
                 "history": _merge(old.get("history"), r.get("history"))}
    floor = (date.fromisoformat(today) - timedelta(days=HISTORY_DAYS)).isoformat()
    return sorted((r for r in by.values() if r["history"] and r["history"][-1]["date"] >= floor), key=lambda r: (r["name"], r["source"]))


def restore(rows, kept, today, keep_days=g.KEEP_DAYS):
    """gmp.json rows + the kept rows that a site no longer lists (it drops an IPO once it lists) whose last figure is at
    most [keep_days] old: the app's price chart shows the dashed part before the listing (owner, 23 Dec 2026)."""
    have = {(r["source"], _k(r["name"])) for r in rows}
    floor = (date.fromisoformat(today) - timedelta(days=keep_days)).isoformat()
    back = [dict(r) for r in kept or [] if (r.get("source"), _k(r.get("name") or "")) not in have and r.get("url")
            and r.get("history") and r["history"][-1]["date"] >= floor]
    return sorted(list(rows) + back, key=lambda r: (r["name"], r["source"]))


def _merge(old, new):
    by = {p["date"]: p for p in old or [] if p.get("date")}
    by.update({p["date"]: p for p in new or [] if p.get("date")})
    return [by[d] for d in sorted(by)]


def seed_from_git(repo, path="public/v1/gmp.json", limit=800):
    """Every published version of gmp.json, oldest first -> remembered rows. Empty when git or the history isn't there."""
    try:
        revs = subprocess.run(["git", "-C", repo, "log", "--format=%H", f"-{limit}", "--", path],
                              capture_output=True, text=True, check=True).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        return []
    kept = []
    for h in reversed(revs):
        try:
            doc = json.loads(subprocess.run(["git", "-C", repo, "show", f"{h}:{path}"], capture_output=True, text=True,
                                            encoding="utf-8", check=True).stdout)
        except (OSError, subprocess.CalledProcessError, ValueError):
            continue
        kept = remember(kept, doc.get("ipos"), date.today().isoformat())
    return kept


def _before_open(p, listed_on):
    """The figure was published before listing-day trading began."""
    if p["date"] < listed_on:
        return True
    if p["date"] > listed_on or not p.get("at"):
        return False
    try:
        t = datetime.fromisoformat(p["at"]).astimezone(IST)
    except ValueError:
        return False
    return (t.hour, t.minute) < OPEN


def call(history, listed_on):
    """A source's last figure before listing, if it was recent enough to count as its call; else None."""
    pts = [p for p in history or [] if p.get("date") and p.get("gmp") is not None and _before_open(p, listed_on)]
    if not pts:
        return None
    p = pts[-1]
    if (date.fromisoformat(listed_on) - date.fromisoformat(p["date"])).days > STALE_DAYS:
        return None
    return p


def _side(price, issue):
    return (price > issue) - (price < issue)


def results(rows, listing_days):
    """One result per (listed IPO, source): its call, the official listing open, the error and the direction."""
    out = []
    for day in listing_days or []:
        issue, opened, listed_on = day.get("issuePrice"), day.get("listingOpen"), day.get("listedOn")
        if not (issue and opened and listed_on and issue > 0 and opened > 0):
            continue
        for r in rows or []:
            if not same(r["name"], day["name"]):
                continue
            p = call(r["history"], listed_on)
            if not p:
                continue
            predicted = round(issue + p["gmp"], 2)
            out.append({"name": day["name"], "source": r["source"], "listedOn": listed_on, "issuePrice": issue,
                        "listingOpen": opened, "predicted": predicted, "figureDate": p["date"],
                        "errorPct": round(abs(predicted - opened) / opened * 100, 2),
                        "right": _side(predicted, issue) == _side(opened, issue)})
    # one result per IPO and source (two listing-day names of one company)
    seen, uniq = set(), []
    for r in sorted(out, key=lambda r: (r["listedOn"], r["name"]), reverse=True):
        k = (r["source"], _k(r["name"]))
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    return uniq


def summary(res, last=LAST):
    """{source: {ipos, medianError, right}} over each source's last [last] listed IPOs, newest first."""
    out = {}
    for src in g.GMP_ORDER:
        mine = [r for r in res if r["source"] == src][:last]
        if mine:
            out[src] = {"ipos": len(mine), "medianError": round(statistics.median(r["errorPct"] for r in mine), 1),
                        "right": sum(1 for r in mine if r["right"])}
    return out


def load(path):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return None


def save(path, obj):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
