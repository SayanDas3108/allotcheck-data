"""The scheduled fetch (GitHub Actions, every 6 h). Public data only; nothing about users exists here.

    python fetch.py                 # SEBI + RHP pre-fill + Basis of Allotment + bhavcopy listings + build
    python fetch.py --backfill 730  # also walk SEBI's Final Offer Documents of the last N days (slow)

Steps, each logged into public/status.json:
1. SEBI "RHP filed with RoC" list -> a record per IPO; its RHP is read once (registrar, lead managers, issue, objects,
   financials, contacts, reservation, strengths, risks, shareholder quota).
2. SEBI "Final Offer Documents" -> the Prospectus; its cover gives the official issue price.
3. Basis of Allotment documents (MUFG's public page, company websites): application counts, final subscription.
   BSE's issue pages are not read here: they refuse servers (403), each phone reads them for itself.
4. BSE bhavcopy: listing-day open / high / low for closed issues -> history.
5. Build public/ (ipos.json, history.json, status.json). Sections that fail checks.py stay hidden and are listed in
   data/review.json for the workflow to open "needs-review" issues.
If a site refuses us (401/403/429) we stop using it for this run and log it. No retries around bot protection.
Nobody watches this: every step has a time limit, a site that doesn't answer is given up for the run, and whatever was
read is published in any case (RUN_BUDGET_S, STEP_BUDGET_S; the job's own timeout only catches what these don't).
"""
import argparse
import json
import os
import re
import signal
import sys
import time
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from allotdata import analysts, bhav, boa, boahistory, checks, company, greyacc, greymarket, mufg, odds, preipo, quota, radar, rhp, rules, sebi, sourcehealth, weblist  # noqa: E402
from allotdata import store as store_mod  # noqa: E402
from allotdata.http import Blocked, GivenUp, PoliteClient, no_answer  # noqa: E402
from allotdata.normalize import nkey  # noqa: E402
from allotdata.store import Invalid, Store, validate_listing, validate_listing_day  # noqa: E402

PREFILL_FIELDS = ("registrar", "registrarCode", "leadManagers", "exchanges", "faceValue", "objects", "financials", "company",
                  "registrarContact", "reservation", "strengths", "risks", "closeDate", "openDate")
# No count limit on RHP reads: every pending RHP is read, newest first, until this time budget is spent; the
# rest (only after a large backlog) is first in line next run.
RHP_BUDGET_S = 60 * 60
MAX_DATES_PER_RUN = 30
RADAR_BUDGET_S = 20 * 60
PREFILL_VERSION = 8   # bump when an RHP parser is fixed: records read by an older version are read again
MAX_PROSPECTUS_PER_RUN = 10
MAX_BOA_PER_RUN = 12
BOA_SEARCH_DAYS = 30
BACKFILL_BUDGET_S = 100 * 60
RUN_BUDGET_S = 150 * 60        # no new request after this; the job's timeout is 200 min
STEP_BUDGET_S = 20 * 60        # Basis of Allotment, subscription history, analyst views, unofficial figures: each


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pages(pdf, n=None):
    import fitz  # PyMuPDF
    doc = fitz.open(stream=pdf, filetype="pdf")
    return [doc[i].get_text() for i in range(doc.page_count if n is None else min(n, doc.page_count))]



def pending_rhps(records, now):
    """Records whose RHP (or Prospectus) still needs a full read, in reading order: never read or read by an older
    parser first, then ones whose sections failed more than a day ago; newest RHP date first within each group."""
    def state(r):
        rv = r.get("review") or {}
        if not rv.get("prefilledAt") or rv.get("prefillVersion") != PREFILL_VERSION:
            return 0
        failing = rv.get("failedSince")
        if failing and (now - datetime.fromisoformat(failing.replace("Z", "+00:00"))).days >= 1:
            return 1
        return None
    out = [(state(r), r) for r in records if (r.get("rhpUrl") or r.get("prospectusUrl"))]
    out = [x for x in out if x[0] is not None]
    out.sort(key=lambda x: x[1].get("rhpDate") or "", reverse=True)
    out.sort(key=lambda x: x[0])
    return [r for _, r in out]

class Run:
    def __init__(self, store, client):
        self.store, self.client = store, client
        prev = store.read_status()
        self.mufg_ids = {}
        self.pending = dict(prev.get("pendingListings") or {})
        self.status = {"run": {"started": now_iso(), "finished": None, "ok": False}, "sources": {}, "log": []}
        self.backfill = None

    def log(self, msg):
        print(msg)
        self.status["log"] = (self.status["log"] + [msg])[-80:]

    def source(self, name, ok, note=None):
        self.status["sources"][name] = {"ok": ok, "at": now_iso(), "note": note}

    def investor_rules(self):
        """Limits, times and tax rates of the app's cards, read from the official documents (allotdata/rules.py), at most
        once a week each. Returns False when a rule could not be read from its document any more."""
        path = self.store.rules_path
        old = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
        st, notes, bad = rules.read(lambda u: self.client.get(u, ttl=7 * 86400, binary=True), _pages, old)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(st, f, ensure_ascii=False, indent=1, sort_keys=True)
        self.source("rules", not bad, f"{len(st['rules'])} of {len(rules.RULES)} rules read from their documents"
                    + "".join(f"; {x}" for x in bad + notes))
        return not bad

    # ---------- 1. SEBI RHP list + RHP pre-fill ----------
    def sebi_rhps(self):
        try:
            rows = sebi.parse_listing(self.client.get(sebi.LISTING_URL, ttl=3 * 3600))
        except Blocked as e:
            self.source("sebi", False, str(e))
            return
        new = 0
        for row in rows:
            if row["kind"] != "RHP":
                continue
            rec = self.store.find(row["company"])
            if rec is None:
                rec = {"name": row["company"], "status": "draft", "sources": {"sebi": row["url"]}}
                new += 1
            # The date SEBI lists the RHP: tells a fresh offer document from a stale one with no dates.
            rec["rhpDate"] = rec.get("rhpDate") or row["date"]
            if not rec.get("rhpUrl"):
                try:
                    pdf = sebi.parse_filing_pdf(self.client.get(row["url"], ttl=30 * 86400))
                except Blocked as e:
                    self.log(f"SEBI filing page refused: {e}")
                    break
                if pdf:
                    rec["rhpUrl"] = pdf
                    rec.setdefault("sources", {})["rhp"] = pdf
            self._save(rec)
        self.source("sebi", True, f"{len(rows)} filings read, {new} new IPOs")

    # ---------- Shareholder quota radar (F3): DRHPs on SEBI's list ----------
    def quota_radar(self, budget_s=RADAR_BUDGET_S, clock=time.monotonic):
        """Reads new DRHPs from the first page of SEBI's DRHP list (plus any backlog), keeps the ones with a
        shareholders' reservation in data/quota_radar.json, and publishes public/v1/quota_radar.json with each
        entry's stage from our RHP records. One DRHP is read once."""
        path = os.path.join(HERE, "data", "quota_radar.json")
        st = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {"seen": {}, "backlog": []}
        try:
            rows = radar.parse_drhp_listing(self.client.get(radar.DRHP_URL, ttl=3 * 3600))
        except Blocked as e:
            self.source("sebi_drhp", False, str(e))
            rows = []
        todo = [r for r in rows + st.get("backlog", []) if r["kind"] == "DRHP" and r["url"] not in st["seen"]]
        todo += [r for r in st["seen"].values() if radar.unread(r)]
        start, read = clock(), 0
        for row in todo:
            if clock() - start > budget_s:
                break
            try:
                pdf_url = sebi.parse_filing_pdf(self.client.get(row["url"], ttl=30 * 86400))
                hit = radar.parse(_pages(self.client.get(pdf_url, ttl=365 * 86400, binary=True))) if pdf_url else None
            except Blocked as e:
                self.log(f"DRHP refused: {e}")
                break
            except Exception as e:  # noqa: BLE001 - one bad PDF must not stop the run
                self.log(f"DRHP unreadable for {row['company']}: {type(e).__name__}: {e}")
                if isinstance(e, GivenUp):
                    break
                if no_answer(e):
                    continue             # not read: it stays in the backlog
                hit = None
            st["seen"][row["url"]] = {**row, "pdf": pdf_url, "quota": hit, "parser": radar.PARSER}
            read += 1
            if hit:
                self.log(f"Shareholder quota in DRHP: {row['company']} (parent {hit.get('parent')})")
        st["backlog"] = [r for r in todo if r["url"] not in st["seen"]]      # also kept when it leaves SEBI's first page
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
        n = radar.publish(st, self.store, os.path.join(HERE, "public", "v1", "quota_radar.json"))
        self.source("sebi_drhp", True, f"{read} DRHPs read, {len(todo) - read} left, {n} issues with a shareholder quota")

    # ---------- Past allotment odds (F5): Basis of Allotment archive ----------
    def odds(self):
        """Archives every closed IPO's final category subscription and official allotment ratios (never pruned) and
        publishes public/v1/odds.json."""
        rows = odds.archive(self.store.all(), self.store.listings(), os.path.join(HERE, "data", "odds_archive.json"))
        n = odds.publish(rows, os.path.join(HERE, "public", "v1", "odds.json"))
        self.source("odds", True, f"{n} past issues with official allotment data")

    def _save(self, rec):
        try:
            return self.store.save(rec)
        except Invalid as e:
            self.log(f"{rec.get('name')}: not saved ({e})")
            return None

    def _save_read(self, rec):
        """Saves a record just read from its offer document. A section with an impossible value is left out (and noted
        for review); it never costs the IPO its other sections (Ujin Pharma, 17 Dec 2026)."""
        refused = {}
        for _ in range(len(PREFILL_FIELDS)):
            try:
                saved = self.store.save(rec)
                break
            except Invalid as e:
                field = re.match(r"\w*", str(e)).group(0)
                if field not in PREFILL_FIELDS + ("shareholderQuota", "preIpo") or field in refused or rec.get(field) is None:
                    self.log(f"{rec.get('name')}: not saved ({e})")
                    return None
                refused[field], rec[field] = str(e), None
        else:
            return None
        if refused:
            self.log(f"{rec['name']}: left out, " + "; ".join(refused.values()))
        return saved

    def prefill(self, budget_s=RHP_BUDGET_S, clock=time.monotonic):
        """Reads every pending RHP (see pending_rhps), newest first, within [budget_s]; whatever is left after a
        large backlog is first in line next run."""
        done = 0
        todo = pending_rhps(self.store.all(), datetime.now(timezone.utc))
        start = clock()
        for k, rec in enumerate(todo):
            if clock() - start > budget_s:
                self.log(f"RHP budget spent: {len(todo) - k} left for the next run (newest first)")
                break
            src = rec.get("rhpUrl") or rec.get("prospectusUrl")    # the Prospectus has the same cover and sections
            try:
                pdf = self.client.get(src, ttl=365 * 86400, binary=True)
                got = rhp.extract_bytes(pdf)
                pages = _pages(pdf)
            except Blocked as e:
                self.log(f"RHP refused for {rec['name']}: {e}")
                break
            except Exception as e:  # noqa: BLE001 - a bad PDF must not stop the run
                self.log(f"RHP unreadable for {rec['name']}: {type(e).__name__}: {e}")
                if isinstance(e, GivenUp):
                    break                # SEBI doesn't answer, or no time left: unread, so first in line next run
                if no_answer(e):
                    continue
                rec.setdefault("review", {}).update(prefilledAt=now_iso(), prefillVersion=PREFILL_VERSION)
                self._save(rec)
                continue
            if got.get("mandateEnd"):
                rec.setdefault("issue", {})["mandateEnd"] = got["mandateEnd"]
            if got.get("closeIndividual"):
                rec.setdefault("issue", {}).update(closeInstitutional=got["closeInstitutional"], closeIndividual=got["closeIndividual"])
            for k in PREFILL_FIELDS:
                if got.get(k) not in (None, [], {}, {"periods": []}):
                    rec[k] = got[k]
            iss = rec.get("issue") or {}
            for k, v in (got.get("issue") or {}).items():
                if v is not None:
                    iss[k] = v
            rec["issue"] = iss
            rec["strengths"] = [checks.tidy_point(p) for p in rec.get("strengths") or []][:8]
            rec["risks"] = [checks.tidy_point(p) for p in rec.get("risks") or []][:8]
            q = quota.parse(pages)
            if q:
                rd = radar.parse(pages) or {}
                q["parent"] = q.get("parent") or rd.get("parent")
                for k in ("parentListing", "eligibility", "eligibilityPage"):
                    q[k] = rd.get(k)
                rec["shareholderQuota"] = q
            try:
                rec["preIpo"] = preipo.parse_pdf(pdf, rec.get("rhpDate"), pages)
            except Exception as e:  # noqa: BLE001 - optional section
                self.log(f"Pre-IPO deals unreadable for {rec['name']}: {type(e).__name__}: {e}")
            if (rec.get("preIpo") or {}).get("dropped") is not None:
                rec["preIpo"].pop("dropped")
            res = checks.run(rec)
            rv = rec.setdefault("review", {})
            rv["prefilled"], rv["prefilledAt"], rv["checks"] = ("rhp" if rec.get("rhpUrl") else "prospectus"), now_iso(), res
            rv["prefillVersion"] = PREFILL_VERSION
            rv["present"], rv["absent"] = rhp.sections_in(pages)
            bad = any(r and r != "none found" for r in res.values())
            rv["failedSince"] = (rv.get("failedSince") or now_iso()) if bad else None
            if self._save_read(rec):
                done += 1
                self.log(f"{'RHP' if rec.get('rhpUrl') else 'Prospectus'} read: {rec['name']}")

    def cover_dates(self, limit=MAX_DATES_PER_RUN):
        """Opening/closing date and UPI mandate end time from the first pages of each RHP still missing them. Cheap
        (cover pages only), so it runs for every record the full read hasn't reached yet."""
        n = 0
        for rec in sorted(self.store.all(), key=lambda r: r.get("rhpDate") or "", reverse=True):
            src = rec.get("rhpUrl")
            if n >= limit or not src or (rec.get("openDate") and rec.get("closeDate") and rec.get("exchanges")):
                continue
            try:
                pdf = self.client.get(src, ttl=365 * 86400, binary=True)
                cover = "\n".join(_pages(pdf, 4))
            except Blocked as e:
                self.log(f"RHP refused for {rec['name']}: {e}")
                break
            except Exception as e:  # noqa: BLE001 - a bad PDF must not stop the run
                self.log(f"RHP cover unreadable for {rec['name']}: {type(e).__name__}")
                continue
            n += 1
            got = {"openDate": rhp.parse_open_date(cover), "closeDate": rhp.parse_close_date(cover), "exchanges": rhp.parse_exchanges(cover) or None}
            for k, v in got.items():
                if v and not rec.get(k):
                    rec[k] = v
            me = rhp.parse_mandate_end(cover)
            if me:
                rec.setdefault("issue", {})["mandateEnd"] = me
            if self._save(rec) and (got["openDate"] or got["closeDate"]):
                self.log(f"Dates read from the RHP cover: {rec['name']} {got['openDate']} – {got['closeDate']}")

    # ---------- 2. SEBI final prospectus -> issue price ----------
    def prospectus_prices(self):
        try:
            rows = sebi.parse_listing(self.client.get(sebi.FINAL_URL, ttl=3 * 3600))
        except Blocked as e:
            self.source("sebiProspectus", False, str(e))
            return
        got = 0
        for row in rows:
            if got >= MAX_PROSPECTUS_PER_RUN or row["kind"] != "Prospectus":
                continue
            rec = self.store.find(row["company"])
            if rec is None or rec.get("issuePrice"):
                continue
            try:
                pdf_url = sebi.parse_filing_pdf(self.client.get(row["url"], ttl=30 * 86400))
                if not pdf_url:
                    continue
                pages = _pages(self.client.get(pdf_url, ttl=365 * 86400, binary=True), 5)
            except Blocked as e:
                self.log(f"SEBI prospectus refused: {e}")
                break
            price = sebi.parse_issue_price("\n".join(pages))
            if price:
                rec["issuePrice"], rec["prospectusUrl"] = price, pdf_url
                if self._save(rec):
                    got += 1
                    self.log(f"Issue price {rec['name']}: ₹{price:g}")
        self.source("sebiProspectus", True, f"{got} issue prices read")

    def _write_backfill(self):
        if self.backfill is None:
            return
        with open(os.path.join(self.store.root, "data", "backfill.json"), "w", encoding="utf-8") as f:
            json.dump(self.backfill, f, ensure_ascii=False, indent=1)
        self.status["backfill"] = {k: (len(v) if k == "skipped" else v) for k, v in self.backfill.items()}

    # ---------- 3b. Basis of Allotment -> official application counts ----------
    def mufg_page(self):
        """The IPOs on MUFG Intime's public page (number -> name): its "Basis Of Allotment" link is per number."""
        path = os.path.join(HERE, "data", "mufg_ids.json")
        try:
            found = mufg.options(mufg.read_page())
            self.mufg_ids = mufg.remember(path, found, now_iso()[:10])
            self.source("mufg", bool(found), f"{len(found)} IPOs on the page, {len(self.mufg_ids)} known")
        except Exception as e:  # noqa: BLE001 - the rest of the run goes on without the registrar's documents
            self.mufg_ids = mufg.load(path)
            self.source("mufg", False, f"page not read: {type(e).__name__}: {e}"[:200])

    def boa_history(self):
        """Final subscription of listed IPOs from their Basis of Allotment (allotdata/boahistory.py) -> odds archive."""
        arch_path, state_path = os.path.join(HERE, "data", "odds_archive.json"), os.path.join(HERE, "data", "boa_history.json")
        arch = boahistory.load(arch_path) or {"entries": {}}
        state, days = boahistory.load(state_path), self.store.listing_days()

        def website(day):
            rec = self.store.find(day["name"]) or {}
            site = (rec.get("company") or {}).get("website")
            if site:
                return site
            url = (day.get("sources") or {}).get("issuePrice")
            if not url:
                return None
            cover = "\n".join(_pages(self.client.get(url, ttl=365 * 86400, binary=True, cache=False), 4))
            return (rhp.parse_company_contact(cover) or {}).get("website") or rhp.website_of(cover, day["name"])

        added = boahistory.collect(self.client, days, arch["entries"], state, self.mufg_ids, now_iso()[:10], _pages, website, self.log)
        boahistory.save(arch_path, arch)
        boahistory.save(state_path, state)
        left = len(boahistory.missing(days, arch["entries"]))
        self.source("subscriptionHistory", True, f"{len(days) - left} of {len(days)} listed IPOs have a final subscription "
                    f"(+{added['MUFG']} from MUFG, +{added['company']} from company sites)")

    def basis_of_allotment(self):
        """Official application counts from the registrar's Basis of Allotment (SEBI ICDR advert): category-wise
        applications received (before rejections), clean valid counts and the minimum-bid ratio. Where it is found:
        the BSE issue page's link, else the company's own website as declared on its RHP/Prospectus (searched once a
        day, for up to BOA_SEARCH_DAYS days after pricing). Published only when the table adds up."""
        read = searched = 0
        for rec in self.store.all():
            if self.client.out_of_time():
                self.log("Basis of Allotment: time is up, the rest on the next run")
                break
            done = rec.get("applications") or {}
            if read >= MAX_BOA_PER_RUN or (done and (done.get("lot") or not str(done.get("source", "")).startswith("Basis"))):
                continue                     # read already (a BoA without "lot" is read again: older parser)
            rv = rec.setdefault("review", {})
            info = rec.get("bse") or {}
            cands = []
            if done.get("url"):                  # re-read the saved document (no new search)
                cands.append((done["url"], str(done.get("source", "")).split("), ", 1)[-1] or "the company's website"))
            if info.get("allotmentNoticeUrl") and info.get("boaTried") != info["allotmentNoticeUrl"]:
                cands.append((info["allotmentNoticeUrl"], "BSE notice"))
                info["boaTried"] = info["allotmentNoticeUrl"]
            domain = store_mod.company_host(rec)
            due = not rv.get("boaSearchedAt") or rv["boaSearchedAt"][:10] < now_iso()[:10]
            if due and rec.get("issuePrice") and (rv.get("boaSearches") or 0) < BOA_SEARCH_DAYS:
                docs = mufg.documents(self.mufg_ids, rec["name"])
                cands += [(u, "MUFG Intime") for u in docs]
                if docs and not domain:
                    rv["boaSearchedAt"], rv["boaSearches"] = now_iso(), (rv.get("boaSearches") or 0) + 1
            if domain and (rec.get("issuePrice") or rec.get("prospectusUrl")) and due \
                    and (rv.get("boaSearches") or 0) < BOA_SEARCH_DAYS:
                rv["boaSearchedAt"], rv["boaSearches"] = now_iso(), (rv.get("boaSearches") or 0) + 1
                searched += 1
                try:
                    cands += [(u, "the company's website") for u in company.find_boa(self.client, rec["company"]["website"], domain, self.log)]
                except Blocked as e:
                    self.log(f"{domain} refused us: {e}")
            if not cands:
                self._save(rec)
                continue
            read += 1
            for url, where in cands:
                try:
                    text = "\n".join(_pages(self.client.get(url, ttl=365 * 86400, binary=True)))
                except Blocked as e:
                    self.log(f"Basis of Allotment refused for {rec['name']}: {e}")
                    continue
                except Exception as e:  # noqa: BLE001
                    self.log(f"Basis of Allotment unreadable for {rec['name']}: {type(e).__name__}: {e}")
                    continue
                if not company.mentions(text, rec["name"]):
                    self.log(f"Basis of Allotment at {url} does not name {rec['name']}: ignored")
                    continue
                rows = boa.parse(text)
                if rows:
                    rec["applications"] = {"source": f"Basis of Allotment (registrar to the issue), {where}", "url": url,
                                           "asOf": now_iso()[:10], "rows": rows, "lot": boa.minimum_bid(text)}
                    sub = boa.subscription(text)
                    if sub:
                        rec["boaSubscription"] = sub
                    self.log(f"Application counts from the Basis of Allotment ({where}): {rec['name']}")
                    break
                self.log(f"Basis of Allotment had no table that adds up: {rec['name']} ({url})")
            self._save(rec)
        self.source("basisOfAllotment", True, f"{read} documents read, {searched} company sites searched")

    # ---------- 3b. views of SEBI-registered research analysts (name, number, verdict, date, link; no report text) ----------
    def analyst_views(self):
        today = now_iso()[:10]
        records = self.store.all()
        found, read, notes = analysts.collect(self.client, records, today, self.log, blocked=Blocked)
        n = 0
        for rec in records:
            if not analysts.wanted(rec, today):
                continue
            new = analysts.merge(rec.get("analysts"), found.get(nkey(rec["name"]), []), read)
            n += len(new)
            if new != (rec.get("analysts") or []):
                rec["analysts"] = new
                self._save(rec)
        self.source("analystViews", len(read) > 0 or not notes, "; ".join([f"{n} views for open and upcoming IPOs"] + notes))

    # ---------- 3c. unofficial figures (GMP, unlisted-share dealer quotes) -> their own file, nothing official reads it ----------
    def grey_market(self):
        out = os.path.join(HERE, "public", "v1", "gmp.json")
        with open(os.path.join(HERE, "rules", "rules.json"), encoding="utf-8") as f:
            on = store_mod.validate_rules({**json.load(f), "rules": {}})["features"]["greyMarket"]
        prev = None
        if os.path.exists(out):
            with open(out, encoding="utf-8") as f:
                prev = json.load(f)
        today = (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d")      # IST
        counts = {}
        if on:
            doc, notes, counts = greymarket.collect(self.client, prev, self.store.all(), today, self.log, blocked=Blocked)
            # Accuracy against the official listing-day open (owner, 23 Dec 2026): each source's day-by-day figures are
            # kept in data/grey_history.json, first filled from the git history of gmp.json.
            hist_path = os.path.join(HERE, "data", "grey_history.json")
            kept = (greyacc.load(hist_path) or {}).get("rows")
            if kept is None:
                kept = greyacc.seed_from_git(HERE)
                self.log(f"grey history started from git: {len(kept)} source rows")
            kept = greyacc.remember(kept, doc["ipos"], today)
            greyacc.save(hist_path, {"rows": kept})
            doc = greymarket.validate({**doc, "ipos": greyacc.restore(doc["ipos"], kept, today)})
            res = greyacc.results(kept, self.store.listing_days())
            greyacc.save(os.path.join(HERE, "data", "grey_accuracy.json"), {"results": res})
            doc["accuracy"] = greyacc.summary(res)
        else:
            doc, notes = greymarket.empty(), ["switched off in rules.json"]
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
        self._health({f"grey:{k}": v for k, v in counts.items()}, notes)
        names = sorted({r["name"] for r in doc["ipos"]})
        self.source("greyMarket", bool(doc["ipos"]) or not on,
                    "; ".join([f"{len(names)} IPOs with a grey market price ({', '.join(f'{k} {v}' for k, v in counts.items()) or 'none read'}), "
                               f"{len(doc['unlisted'])} with an unlisted price (unofficial)"] + notes))

    def _health(self, counts, notes=()):
        """Rows per third-party source now -> data/source_health.json; the watchdog opens an issue after two empty runs."""
        if not counts:
            return
        path = os.path.join(HERE, "data", "source_health.json")
        by = {}
        for n in notes or ():
            for k in counts:
                if n.startswith(k.split(":", 1)[1]):
                    by[k] = n
        health = sourcehealth.update(sourcehealth.load(path), counts, now_iso(), by)
        sourcehealth.save(path, health)
        for k, v in sourcehealth.failing(health).items():
            self.log(f"ERROR: source {k} gave nothing {v['zeroRuns']} runs in a row (last rows {v.get('lastGood') or 'never'})")

    # ---------- 3d. third-party IPO list: the app's fallback while an exchange's own list can't be read; daily coverage check ----------
    def web_list(self):
        out = os.path.join(HERE, "public", "v1", "fallback.json")
        prev = None
        if os.path.exists(out):
            with open(out, encoding="utf-8") as f:
                prev = json.load(f)
        today = (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d")      # IST
        doc, cov, notes, counts = weblist.collect(self.client, prev, self.store.all(), today, self.log, blocked=Blocked)
        self._health({f"list:{k}": v for k, v in counts.items()}, notes)
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
        with open(os.path.join(HERE, "data", "coverage.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(cov, f, ensure_ascii=False, indent=1)
        for r in cov["table"]:
            self.log(f"coverage: {r['name']} | {r['segment']} | {'+'.join(r['exchanges']) or '?'} | {r['openDate']} to {r['closeDate']} | "
                     f"{'in our records' if r['official'] else 'not in our records'} | {', '.join(r['sites'])}")
        self.source("ipoListFallback", bool(doc["ipos"]), "; ".join(
            [f"{len(doc['ipos'])} open or upcoming IPOs; missing here: {', '.join(cov['missing']) or 'none'}"] + notes))

    # ---------- 4a. history from the Basis of Allotment + BSE bhavcopy (no BSE pages needed) ----------
    def _boa_listing(self, name, price, close, sub, sources):
        """A history row: issue price (Prospectus), final subscription (Basis of Allotment), listing day (BSE
        bhavcopy, first trading day after the close on which the scrip appears). -> (row, None) or (None, reason)."""
        hit = bhav.find_listing(self.client, name, date.fromisoformat(close) + timedelta(days=1), days=12)
        if not hit:
            return None, "not in BSE's bhavcopy within 12 days of closing (NSE-only listing, or not listed yet)"
        try:
            return validate_listing({
                "name": name, "segment": "MAINBOARD", "listedOn": hit["date"], "issuePrice": price,
                "listingOpen": hit["listingOpen"], "dayHigh": hit["dayHigh"], "dayLow": hit["dayLow"],
                "overall": sub["overall"], "qib": sub.get("qib"), "nii": sub.get("nii"), "retail": sub.get("retail"),
                "sources": {"listing": hit["source"], **sources},
            }), None
        except Invalid as e:
            return None, f"listing rejected: {e}"

    def boa_listings(self):
        """Current records whose Basis of Allotment is read: add their listing day to history once listed."""
        have = self.store.listings()
        names = {nkey(r["name"]) for r in have}
        added = 0
        for rec in self.store.all():
            sub, price, close = rec.get("boaSubscription"), rec.get("issuePrice"), rec.get("closeDate")
            if not (sub and price and close) or nkey(rec["name"]) in names or close > (date.today() - timedelta(days=2)).isoformat():
                continue
            app = rec.get("applications") or {}
            row, why = self._boa_listing(rec["name"], price, close, sub, {
                "subscription": app.get("url"), "issuePrice": rec.get("prospectusUrl"), "site": store_mod.company_host(rec)})
            if row:
                have.append(row)
                names.add(nkey(row["name"]))
                added += 1
                self.log(f"History: {rec['name']} listed {row['listedOn']} at ₹{row['listingOpen']:g}")
            elif close < (date.today() - timedelta(days=14)).isoformat():
                self.log(f"History: {rec['name']}: {why}")
        self.store.save_listings(have)
        return added

    # ---------- 4b. 730-day backfill without BSE pages ----------
    def sebi_backfill(self, days, budget_s=BACKFILL_BUDGET_S):
        """History for the last [days]: SEBI's Final Offer Documents list (mainboard) -> Prospectus (issue price,
        close date, company website) -> the company's Basis of Allotment (final subscription; must add up) -> BSE
        bhavcopy (listing day). Nothing is estimated: an IPO missing any piece is skipped with its reason
        (data/backfill.json). Only history rows are written; old IPOs don't become records in ipos.json."""
        import time
        t0 = time.time()
        path = os.path.join(self.store.root, "data", "backfill.json")
        try:
            with open(path, encoding="utf-8") as f:
                prev = json.load(f)
        except (OSError, ValueError):
            prev = {}
        tried = {s["name"]: s for s in prev.get("skipped") or [] if isinstance(s, dict) and s.get("name")}
        try:
            rows = sebi.browse_final_listing(days, log=self.log)
        except Blocked as e:
            self.log(f"SEBI list refused the browser: {e}")
            self.backfill = {"days": days, "at": now_iso(), "visited": 0, "added": 0, "skipped": [], "complete": False, "error": str(e)}
            return
        have = self.store.listings()
        names = {nkey(r["name"]) for r in have}
        days_have = self.store.listing_days()
        day_names = {nkey(r["name"]) for r in days_have}
        skipped, visited, added, days_added, out_of_time = [], 0, 0, 0, False

        def skip(row, reason, final=True):
            n = (tried.get(row["company"]) or {}).get("tries", 0) + 1
            skipped.append({"name": row["company"], "prospectusDate": row["date"], "reason": reason, "final": final, "tries": n, "v": 2})

        for row in rows:
            k = nkey(row["company"])
            if row["kind"] != "Prospectus" or (k in names and k in day_names):
                continue
            old = tried.get(row["company"])
            # v0.9: a skip from before listing days were kept ("v" < 2) is visited once more for its listing day.
            if old and (old.get("final") or old.get("tries", 0) >= 3) and (k in day_names or old.get("v", 1) >= 2):
                skipped.append(old)
                continue
            if time.time() - t0 > budget_s:
                out_of_time = True
                skip(row, "time budget reached; the next backfill continues", final=False)
                continue
            visited += 1
            try:
                pdf_url = sebi.parse_filing_pdf(self.client.get(row["url"], ttl=365 * 86400))
                if not pdf_url:
                    skip(row, "no PDF on the SEBI filing page")
                    continue
                pages = _pages(self.client.get(pdf_url, ttl=365 * 86400, binary=True, cache=False), 8)
                cover = "\n".join(pages[:4])
                price, close = sebi.parse_issue_price(cover), rhp.parse_close_date(cover)
                site = (rhp.parse_company_contact(cover) or {}).get("website")
                if not price:
                    skip(row, "issue price not read from the Prospectus cover")
                    continue
                if not close:
                    skip(row, "close date not read from the Prospectus cover")
                    continue
                if close > (date.today() - timedelta(days=3)).isoformat():
                    skip(row, "closed less than 3 days ago", final=False)
                    continue
                if k not in day_names:
                    day = self._listing_day(row["company"], price, close, pdf_url)
                    if day:
                        days_have.append(day)
                        day_names.add(k)
                        days_added += 1
                if k in names:
                    continue
                domain = store_mod.company_host({"company": {"website": site}}) if site else None
                if not domain:
                    skip(row, "no company website on the Prospectus cover")
                    continue
                sub = boa_url = None
                found = company.find_boa(self.client, site, domain, self.log)
                if not found:
                    skip(row, f"no Basis of Allotment link on {domain}", final=False)
                    continue
                for url in found:
                    text = "\n".join(_pages(self.client.get(url, ttl=365 * 86400, binary=True)))
                    if company.mentions(text, row["company"]) and boa.subscription(text):
                        sub, boa_url = boa.subscription(text), url
                        break
                if not sub:
                    skip(row, f"Basis of Allotment on {domain} not read or doesn't add up", final=False)
                    continue
                listing, why = self._boa_listing(row["company"], price, close, sub,
                                                 {"subscription": boa_url, "issuePrice": pdf_url, "site": domain})
                if not listing:
                    skip(row, why, final=not why.startswith("not in BSE"))
                    continue
                have.append(listing)
                names.add(nkey(listing["name"]))
                added += 1
                self.log(f"Backfill: {row['company']} listed {listing['listedOn']}")
            except Blocked as e:
                if "bseindia" in str(e):
                    self.log(f"Backfill stopped: {e}")
                    skip(row, f"refused: {e}", final=False)
                    break
                skip(row, f"refused: {e}", final=False)
            except Exception as e:  # noqa: BLE001 - one bad document must not end the walk
                skip(row, f"{type(e).__name__}: {e}"[:200], final=False)
        self.store.save_listings(have)
        self.store.save_listing_days(days_have)
        self.backfill = {"days": days, "at": now_iso(), "source": "SEBI + company Basis of Allotment + BSE bhavcopy",
                         "prospectuses": sum(1 for r in rows if r["kind"] == "Prospectus"), "visited": visited,
                         "added": added, "listingDaysAdded": days_added, "listingDays": len(days_have),
                         "skipped": skipped, "complete": not out_of_time}
        self.log(f"Backfill: {added} IPOs added to history, {days_added} listing days, {len(skipped)} skipped")

    def _listing_day(self, name, price, close, prospectus_url, segment="MAINBOARD"):
        """Official listing day from BSE's bhavcopy (first day the scrip trades after the close) + the Prospectus
        issue price; None when it isn't in BSE's bhavcopy within 12 days (e.g. an NSE-only listing)."""
        try:
            hit = bhav.find_listing(self.client, name, date.fromisoformat(close) + timedelta(days=1), days=12)
        except Blocked:
            raise
        if not hit or not hit.get("dayClose"):
            return None
        self.last_hit = hit
        try:
            return validate_listing_day({
                "name": name, "segment": hit.get("segment") or segment, "listedOn": hit["date"], "closeDate": close,
                "issuePrice": price, "listingOpen": hit["listingOpen"], "dayHigh": hit["dayHigh"], "dayLow": hit["dayLow"],
                "dayClose": hit["dayClose"], "sources": {"listing": hit["source"], "issuePrice": prospectus_url},
            })
        except Invalid as e:
            self.log(f"listing day rejected for {name}: {e}")
            return None

    def current_listing_days(self):
        """Records closed 2+ days ago (issue price and close date from their RHP/Prospectus): their listing day."""
        days_have = self.store.listing_days()
        day_names = {nkey(r["name"]) for r in days_have}
        added = 0
        for rec in self.store.all():
            price, close = rec.get("issuePrice"), rec.get("closeDate")
            if not (price and close) or nkey(rec["name"]) in day_names:
                continue
            if close > (date.today() - timedelta(days=2)).isoformat() or close < (date.today() - timedelta(days=30)).isoformat():
                continue
            try:
                self.last_hit = None
                day = self._listing_day(rec["name"], price, close, rec.get("prospectusUrl") or rec.get("issuePriceUrl"),
                                        (rec.get("segment") or "MAINBOARD").upper())
            except Blocked as e:
                self.log(f"bhavcopy refused: {e}")
                break
            if day:
                days_have.append(day)
                day_names.add(nkey(day["name"]))
                added += 1
                self._remember_listing(rec, self.last_hit)
            elif close <= (date.today() - timedelta(days=5)).isoformat():
                self.log(f"listing day not found yet: {rec['name']} (closed {close}) in BSE's bhavcopy files")
        self.store.save_listing_days(days_have)
        return added

    def _remember_listing(self, rec, hit):
        """BSE's scrip code and symbol from the listing day's bhavcopy row: the app reads the scrip's quote page with it
        (an issue the phone never saw on BSE's lists). Nothing else of BSE's is kept."""
        if not hit or not hit.get("scrip"):
            return
        rec["listing"] = {"scripCode": str(hit["scrip"]), "symbol": hit.get("symbol"), "listedOn": hit.get("date"),
                          "source": hit.get("source")}
        self._save(rec)

    def listing_codes(self, days_back=45):
        """Listed in the last [days_back] days without a scrip code yet: the bhavcopy of the listing day (cached) gives it."""
        days = {nkey(d["name"]): d for d in self.store.listing_days()}
        since = (date.today() - timedelta(days=days_back)).isoformat()
        n = 0
        for rec in self.store.all():
            day = days.get(nkey(rec["name"]))
            if rec.get("listing") or not day or day["listedOn"] < since:
                continue
            try:
                hit = bhav.find_listing(self.client, rec["name"], date.fromisoformat(day["listedOn"]), days=1)
            except Blocked as e:
                self.log(f"bhavcopy refused: {e}")
                break
            if hit:
                self._remember_listing(rec, hit)
                n += 1
        return n

    def listing_closes(self, days_back=30):
        """Official daily closes from BSE's bhavcopy for IPOs listed in the last [days_back] days -> public/v1/closes.json
        (owner, 23 Dec 2026: the price chart's solid line after listing). Listing-day open from the listing day itself."""
        out_path = os.path.join(HERE, "public", "v1", "closes.json")
        now_ist = datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)
        # Today's file is out in the evening; before that, up to yesterday.
        until = now_ist.date() if now_ist.hour >= 19 else now_ist.date() - timedelta(days=1)
        since = (now_ist.date() - timedelta(days=days_back)).isoformat()
        recs = {nkey(r["name"]): r for r in self.store.all()}
        ipos = []
        for day in sorted(self.store.listing_days(), key=lambda d: d["listedOn"], reverse=True):
            if day["listedOn"] < since:
                continue
            rec = recs.get(nkey(day["name"])) or {}
            scrip = (rec.get("listing") or {}).get("scripCode")
            try:
                closes = bhav.closes(self.client, scrip, day["name"], date.fromisoformat(day["listedOn"]), until)
            except Blocked as e:
                self.log(f"bhavcopy refused: {e}")
                break
            if closes:
                ipos.append({"name": day["name"], "scripCode": scrip, "listedOn": day["listedOn"], "issuePrice": day["issuePrice"],
                             "listingOpen": day["listingOpen"], "closes": closes})
        doc = {"schema": 1, "generated": now_iso(), "source": "BSE bhavcopy", "ipos": ipos}
        with open(out_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
        return len(ipos)

    def boa_issue_prices(self, days_back=45):
        """Issue price of a closed issue whose final Prospectus SEBI hasn't listed yet (Oravel Stays, Atomberg, 22 Dec
        2026): from the registrar's own Basis of Allotment, MUFG's per-IPO document or the one already read. The document
        must name the company and print one issue price (anchor and employee prices never count)."""
        today, since = date.today().isoformat(), (date.today() - timedelta(days=days_back)).isoformat()
        n = 0
        for rec in self.store.all():
            close = rec.get("closeDate") or ""
            if rec.get("issuePrice") or not (since <= close < today):
                continue
            urls = [u for u in [((rec.get("applications") or {}).get("url"))] + mufg.documents(self.mufg_ids, rec["name"]) if u]
            for url in dict.fromkeys(urls):
                try:
                    text = "\n".join(_pages(self.client.get(url, ttl=365 * 86400, binary=True), 3))
                except Blocked as e:
                    self.log(f"Basis of Allotment refused for {rec['name']}: {e}")
                    continue
                except Exception as e:  # noqa: BLE001
                    self.log(f"Basis of Allotment unreadable for {rec['name']}: {type(e).__name__}")
                    continue
                if not company.mentions(text, rec["name"]):
                    continue
                price = boa.issue_price(text)
                if price and boa.price_matches(text, price):
                    rec["issuePrice"], rec["issuePriceUrl"] = price, url
                    if self._save(rec):
                        n += 1
                        self.log(f"Issue price {rec['name']}: {price:g} (Basis of Allotment)")
                    break
        return n

    # ---------- 4. bhavcopy -> history ----------
    def listings(self):
        added, have = 0, self.store.listings()
        ok = True
        for key, p in list(self.pending.items()):
            rec = self.store.find(p["name"]) or {}
            price = rec.get("issuePrice")
            if not price or p.get("overall") is None or not p.get("close"):
                continue
            try:
                hit = bhav.find_listing(self.client, p["name"], date.fromisoformat(p["close"]) + timedelta(days=1))
            except Blocked as e:
                ok = False
                self.log(f"bhavcopy refused: {e}")
                break
            if not hit:
                if date.fromisoformat(p["close"]) < date.today() - timedelta(days=20):
                    self.pending.pop(key)   # not listed on BSE (e.g. an NSE-only SME): stop looking
                continue
            try:
                have.append(validate_listing({
                    "name": p["name"], "segment": p["segment"], "listedOn": hit["date"], "issuePrice": price,
                    "listingOpen": hit["listingOpen"], "dayHigh": hit["dayHigh"], "dayLow": hit["dayLow"],
                    "overall": p["overall"], "qib": p.get("qib"), "nii": p.get("nii"), "retail": p.get("retail"),
                    "sources": {"listing": hit["source"], "subscription": p.get("subscriptionUrl"), "issuePrice": rec.get("prospectusUrl")},
                }))
                added += 1
                self.pending.pop(key)
            except Invalid as e:
                self.log(f"listing rejected for {p['name']}: {e}")
        self.store.save_listings(have)
        self.source("bhavcopy", ok, f"{added} listings added, {len(self.pending)} waiting")


def last_resort(seconds):
    """If one step hangs past the run's time (a huge scan, a stuck browser), it is interrupted there, and the run still
    ends with a build. Repeats every 5 min. (No such signal on Windows; the schedule runs on Linux.)"""
    if not hasattr(signal, "SIGALRM"):
        return

    def stop(*_):
        raise GivenUp("the run's time is up")
    signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, seconds, 5 * 60)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backfill", type=int, default=0)
    a = ap.parse_args()
    store = Store(HERE)
    run = Run(store, PoliteClient(os.path.join(HERE, ".cache")))
    run.client.deadline = time.monotonic() + RUN_BUDGET_S
    last_resort(RUN_BUDGET_S + 10 * 60)
    failed = False
    for step in (run.sebi_rhps, run.cover_dates, run.prefill, run.prospectus_prices, run.quota_radar):
        try:
            step()
        except Exception as e:  # noqa: BLE001 - log and carry on with the other steps
            failed = True
            run.log(f"{step.__name__} failed: {type(e).__name__}: {e}")
    # Remote switch (rules/rules.json): off = this service reads nothing from BSE and keeps none of its data.
    bse_on = store.feature("bseAutomation")
    if not bse_on:
        store.drop_bse()
        run.pending.clear()
        run.client.forget("www.bseindia.com")
        run.source("bhavcopy", True, "switched off in rules.json: no BSE data read or published")
    try:
        with run.client.limit(STEP_BUDGET_S):
            run.analyst_views()
    except Exception as e:  # noqa: BLE001 - never hold up the official data
        run.log(f"analyst_views failed: {type(e).__name__}: {e}")
    try:
        with run.client.limit(STEP_BUDGET_S):
            run.grey_market()
    except Exception as e:  # noqa: BLE001 - never hold up the official data
        run.log(f"grey_market failed: {type(e).__name__}: {e}")
    try:
        with run.client.limit(STEP_BUDGET_S):
            run.web_list()
    except Exception as e:  # noqa: BLE001 - never hold up the official data
        run.log(f"web_list failed: {type(e).__name__}: {e}")
    try:
        with run.client.limit(STEP_BUDGET_S):
            failed = not run.investor_rules() or failed
    except Exception as e:  # noqa: BLE001
        failed = True
        run.log(f"investor_rules failed: {type(e).__name__}: {e}")
    run.mufg_page()
    try:
        with run.client.limit(STEP_BUDGET_S):
            run.basis_of_allotment()
    except Exception as e:  # noqa: BLE001
        failed = True
        run.log(f"basis_of_allotment failed: {type(e).__name__}: {e}")
    try:
        n = run.boa_listings() if bse_on else 0
        run.source("history", True, f"{n} listings added from Basis of Allotment + BSE bhavcopy")
    except Exception as e:  # noqa: BLE001
        failed = True
        run.log(f"boa_listings failed: {type(e).__name__}: {e}")
    try:
        with run.client.limit(STEP_BUDGET_S):
            n = run.boa_issue_prices()
        run.source("issuePriceBoa", True, f"{n} issue prices read from Basis of Allotment documents")
    except Exception as e:  # noqa: BLE001
        failed = True
        run.log(f"boa_issue_prices failed: {type(e).__name__}: {e}")
    try:
        n = run.current_listing_days() if bse_on else 0
        c = run.listing_codes() if bse_on else 0
        run.source("listing days", True, f"{n} listing days added from BSE bhavcopy, {c} scrip codes")
    except Exception as e:  # noqa: BLE001
        failed = True
        run.log(f"current_listing_days failed: {type(e).__name__}: {e}")
    try:
        with run.client.limit(STEP_BUDGET_S):
            if bse_on:
                k = run.listing_closes()
            else:
                with open(os.path.join(HERE, "public", "v1", "closes.json"), "w", encoding="utf-8", newline="\n") as f:
                    json.dump({"schema": 1, "generated": now_iso(), "source": "BSE bhavcopy", "ipos": []}, f)
                k = 0
        run.source("closes", True, f"daily closes of {k} IPOs listed in the last 30 days (BSE bhavcopy)" if bse_on else "switched off in rules.json")
    except Exception as e:  # noqa: BLE001
        run.log(f"listing_closes failed: {type(e).__name__}: {e}")
    try:
        with run.client.limit(STEP_BUDGET_S):
            run.boa_history()
    except Exception as e:  # noqa: BLE001
        failed = True
        run.log(f"boa_history failed: {type(e).__name__}: {e}")
    if a.backfill and bse_on:
        try:
            run.sebi_backfill(a.backfill)
        except Exception as e:  # noqa: BLE001
            failed = True
            run.log(f"sebi_backfill failed: {type(e).__name__}: {e}")
        finally:
            run._write_backfill()
    try:
        run.odds()
    except Exception as e:  # noqa: BLE001
        failed = True
        run.log(f"odds failed: {type(e).__name__}: {e}")
    try:
        if bse_on:
            run.listings()
    except Exception as e:  # noqa: BLE001
        failed = True
        run.log(f"listings failed: {type(e).__name__}: {e}")
    if hasattr(signal, "SIGALRM"):
        signal.setitimer(signal.ITIMER_REAL, 0)          # the build below is never interrupted
    with open(os.path.join(HERE, "data", "review.json"), "w", encoding="utf-8") as f:
        json.dump(store.review_items(), f, ensure_ascii=False, indent=1)
    run.status["run"]["finished"] = now_iso()
    run.status["run"]["ok"] = not failed
    run.status["pendingListings"] = run.pending
    store.write_status(run.status)
    public = {k: v for k, v in run.status.items() if k != "pendingListings"}
    print(json.dumps(store.build(public)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
