"""Final subscription of already listed IPOs, from each one's Basis of Allotment.

For every published listing day without an archived subscription: the registrar's document (MUFG, only numbers its page
has listed), else the company's own website as printed on its Prospectus (or the PDF that site links on another host,
e.g. its CDN). A scanned advert is read with Tesseract. What
was tried and why it failed is kept in data/boa_history.json, so a site is searched at most MAX_TRIES times, RETRY_DAYS
apart. Accepted only when the document names the company and the issue price, every "times" figure equals shares applied
÷ shares reserved, and the table adds up."""
import json
import os
from datetime import date
from urllib.parse import urlparse

from . import boa, company, mufg, odds
from .http import Blocked, no_answer
from .normalize import nkey

MAX_SITES_PER_RUN = 10
MAX_TRIES = 3
RETRY_DAYS = 30
FRESH_DAYS = 45      # the registrar's document of a new listing is looked for daily this long


def load(path):
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, state):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(state, f, ensure_ascii=False, indent=1, sort_keys=True)


def missing(days, entries):
    """Listing days without the three category figures the app compares, newest first."""
    def has(d):
        t = (entries.get(nkey(d["name"])) or {}).get("times") or {}
        return "qib" in t and "retail" in t and ("nii" in t or ("snii" in t and "bnii" in t))
    return sorted((d for d in days if not has(d)), key=lambda d: d["listedOn"], reverse=True)


def _age(day, today):
    return (date.fromisoformat(today) - date.fromisoformat(day)).days


def due_site(st, today):
    """The company's site may be searched again."""
    return (st.get("siteTries") or 0) < MAX_TRIES and (not st.get("siteOn") or _age(st["siteOn"], today) >= RETRY_DAYS)


def due_registrar(st, day, today):
    return st.get("mufgOn") != today and (not st.get("mufgOn") or _age(day["listedOn"], today) <= FRESH_DAYS)


_NEVER = ("nseindia.com", "nseindia.in", "bseindia.com")      # NSE: no automated reads; BSE refuses servers


def linked(urls):
    """PDFs a company's page links on another host, without the exchanges' own."""
    def ok(u):
        host = (urlparse(u).hostname or "").lower()
        return host and urlparse(u).path.lower().endswith(".pdf") and not any(host == h or host.endswith("." + h) for h in _NEVER)
    return [u for u in dict.fromkeys(urls) if ok(u)][:2]


def read(pdf, day, pages, ocr=boa.ocr):
    """(archive row without its source, reason). Exactly one of the two is None."""
    text = "\n".join(pages(pdf))
    scanned = boa.subscription(text) is None
    if scanned:
        text = ocr(pdf) or text
    if not company.mentions(boa.clean(text), day["name"]):
        return None, "the document does not name the company" if text.strip() else "a scan that could not be read"
    sub = boa.subscription(text)
    if not sub:
        return None, "its table was not readable or did not add up"
    if not boa.price_matches(text, day["issuePrice"], scanned):
        return None, "the document does not show this issue's price"
    rec = {"name": day["name"], "segment": day.get("segment"), "closeDate": day.get("closeDate"), "issuePrice": day["issuePrice"],
           "boaSubscription": sub}
    rows = boa.parse(text)
    if rows and scanned:         # the counts add up; a ratio of a scan has no such check
        rows = [{k: r.get(k) for k in ("category", "applied", "reserved")} for r in rows]
    if rows:
        rec["applications"] = {"rows": rows, "lot": None if scanned else boa.minimum_bid(text)}
    row = odds.entry(rec)
    return (dict(row, listedOn=day["listedOn"]), None) if row else (None, "no category figures")


def collect(client, days, entries, state, ids, today, pages, website, log=print, ocr=boa.ocr, max_sites=MAX_SITES_PER_RUN):
    """Fills [entries] (odds archive) and [state]; returns {source: rows added}. [website](day) -> the company's site."""
    added, sites, refused = {"MUFG": 0, "company": 0}, 0, False
    for day in missing(days, entries):
        if client.out_of_time():
            log("Subscription history: time is up, the rest on the next run")
            break
        key = nkey(day["name"])
        st = state.setdefault(key, {"name": day["name"]})
        silent = []          # documents whose site didn't answer: not a try, looked for again on the next run

        def take(urls, where, label):
            for url in urls:
                try:
                    pdf = client.get(url, ttl=365 * 86400, binary=True)
                except Blocked:
                    if label == "MUFG":
                        raise
                    st["why"] = f"{label}: the document was refused"
                    continue
                except Exception as e:  # noqa: BLE001 - 404: not published yet
                    code = getattr(getattr(e, "response", None), "status_code", None)
                    st["why"] = f"{label}: " + (f"HTTP {code}" if code else type(e).__name__)
                    if no_answer(e):
                        silent.append(url)
                    continue
                try:
                    row, why = read(pdf, day, pages, ocr)
                except Exception as e:  # noqa: BLE001 - not a PDF, or a broken one
                    row, why = None, f"unreadable ({type(e).__name__})"
                if row:
                    row.update(source=f"Basis of Allotment (registrar to the issue), {where}", url=url)
                    entries[key] = odds.merge(entries.get(key, {}), row)
                    st.update(why=None, url=url)
                    added[label] += 1
                    log(f"Final subscription from the Basis of Allotment ({where}): {day['name']}")
                    return True
                st["why"], st["found"] = f"{label}: {why}", url
            return False

        docs = mufg.documents(ids, day["name"])
        if docs and not refused and due_registrar(st, day, today):
            before, st["mufgOn"] = st.get("mufgOn"), today
            try:
                if take(docs, "MUFG Intime", "MUFG"):
                    continue
            except Blocked as e:
                refused = True
                log(f"MUFG refused its document: {e}")
            if silent:
                st["mufgOn"] = before
                if before is None:
                    st.pop("mufgOn")
        if sites >= max_sites or not due_site(st, today):
            continue
        try:
            site = st.get("site") or website(day)
        except Exception as e:  # noqa: BLE001 - SEBI busy: not a try
            log(f"Prospectus unreadable for {day['name']}: {type(e).__name__}")
            continue
        st["siteOn"], st["siteTries"] = today, (st.get("siteTries") or 0) + 1
        if not site:
            st["why"] = "no website on the Prospectus cover"
            continue
        st["site"], sites = site, sites + 1
        elsewhere = []
        try:
            found = company.find_boa(client, site, company.domain_of(site), log, elsewhere)
            if not found:
                st["why"] = "company: no Basis of Allotment link found"
            if not take(found, "the company's website", "company") and elsewhere:
                # The company's own page links its document on another host (owner, 16 Dec 2026): that one file only.
                take(linked(elsewhere), "linked from the company's website", "company")
        except Blocked as e:
            st["why"] = f"company: refused ({e})"[:160]
        if elsewhere:
            st["elsewhere"] = sorted(set(elsewhere))[:3]
    return added
