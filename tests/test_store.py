"""Store validation/build (auto-publish by checks), the polite HTTP client (with a fake session)."""
import base64
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.request
from urllib.error import HTTPError

from allotdata.http import Blocked, PoliteClient
from allotdata.store import Invalid, Store, validate

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def record(**kw):
    rec = {
        "name": "Atomberg Technologies Limited", "status": "published", "segment": "MAINBOARD",
        "registrar": "MUFG Intime India Private Limited", "registrarCode": "MUFG",
        "leadManagers": ["ICICI Securities Limited"], "exchanges": ["BSE", "NSE"], "faceValue": "10",
        "issue": {"freshCr": 425, "ofsCr": None, "totalCr": None},
        "objects": [{"text": "Repayment of borrowings", "amountCr": 90}],
        "financials": {"periods": [{"label": "FY26", "revenue": "1,293.77", "pat": -148.88, "assets": 1194.64,
                                    "netWorth": 186.15, "borrowings": 257.53}]},
        "kpis": {"roe": None}, "promoter": {"pre": 40.1, "post": None},
        "rhpUrl": "https://www.sebi.gov.in/x.pdf", "notes": "checked p.94",
    }
    rec.update(kw)
    return rec


class ValidateTest(unittest.TestCase):
    def test_clean(self):
        out = validate(record())
        self.assertEqual(out["slug"], "atomberg-technologies")
        self.assertEqual(out["faceValue"], 10.0)
        self.assertEqual(out["financials"]["unit"], "INR_CR")
        self.assertEqual(out["financials"]["periods"][0]["revenue"], 1293.77)

    def test_refuses_personal_data_fields(self):
        for key in ("pan", "email", "phone", "user", "demat"):
            with self.assertRaises(Invalid):
                validate(record(**{key: "x"}))

    def test_refuses_bad_values(self):
        bad = [
            {"name": ""}, {"segment": "OTHER"}, {"registrarCode": "XYZ"}, {"rhpUrl": "http://insecure/x.pdf"},
            {"logo": "../etc/passwd"}, {"logo": "https://evil/x.png"}, {"promoter": {"pre": 120}},
            {"faceValue": "ten"}, {"slug": "Bad Slug"},
        ]
        for b in bad:
            with self.assertRaises(Invalid, msg=str(b)):
                validate(record(**b))

    def test_unknown_exchange_dropped(self):
        self.assertEqual(validate(record(exchanges=["BSE", "NYSE"]))["exchanges"], ["BSE"])


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_save_find_build(self):
        self.store.save(record(aliases=["ATOMBERG TECH"]))
        self.store.save(record(name="Draft Co Ltd", rhpUrl=None))
        self.assertIsNotNone(self.store.find("ATOMBERG TECHNOLOGIES LTD - IPO"))
        self.assertIsNotNone(self.store.find("Atomberg Tech"))
        path = self.store.save_logo("atomberg-technologies", ".png", PNG)
        rec = self.store.get("atomberg-technologies")
        rec["logo"] = path
        self.store.save(rec)
        counts = self.store.build()
        self.assertEqual(counts, {"published": 1, "drafts": 1, "listings": 0})
        with open(os.path.join(self.dir, "public", "v1", "ipos.json"), encoding="utf-8") as f:
            doc = json.load(f)
        self.assertEqual(doc["schema"], 1)
        item = doc["ipos"][0]
        self.assertEqual(item["nkey"], "ATOMBERGTECHNOLOGIES")
        for private in ("status", "review", "notes", "sources"):
            self.assertNotIn(private, item)
        self.assertTrue(os.path.exists(os.path.join(self.dir, "public", "logos", "atomberg-technologies.png")))

    def _built(self):
        self.store.build()
        with open(os.path.join(self.dir, "public", "v1", "ipos.json"), encoding="utf-8") as f:
            return json.load(f)["ipos"][0]

    def test_sections_publish_only_when_checks_pass(self):
        good = [{"title": "Strong brand in energy-saving fans", "detail": "Known for BLDC fans."},
                {"title": "Wide distribution network", "detail": "Sold through 20,000 outlets."}]
        rec = record(strengths=good, risks=[{"title": "Loss-making so far", "detail": None}],
                     company={"address": "Mumbai", "phone": "+91 22 1234 5678", "email": "investors@example.com", "website": "https://example.com"},
                     reservation={"qibPct": 75, "niiPct": 15, "retailPct": 10, "anchorOfQibPct": 60},
                     issue={"freshCr": 425, "anchorShares": 1000})
        self.store.save(rec)
        item = self._built()
        self.assertEqual(item["strengths"], good)                  # 2 short points: published automatically
        self.assertEqual(item["risks"], [])                        # 1 point only: hidden
        self.assertEqual(item["financials"]["periods"], [])        # 1 period only: hidden
        self.assertEqual(item["company"]["email"], "investors@example.com")
        self.assertEqual(item["reservation"]["qibPct"], 75)
        review = {(r["section"], r["reason"]) for r in self.store.review_items()}
        self.assertIn(("risks", "fewer than 2 points"), review)
        self.assertIn(("financials", "fewer than 2 periods"), review)

    def test_broken_financial_table_is_not_published(self):
        bad = {"periods": [
            {"label": "FY25", "end": "2025-03-31", "revenue": 1000, "pat": 50, "assets": 800, "netWorth": 900, "borrowings": 100},
            {"label": "FY26", "end": "2026-03-31", "revenue": 1200, "pat": 60, "assets": 900, "netWorth": 400, "borrowings": 100},
        ]}
        self.store.save(record(financials=bad))
        self.assertEqual(self._built()["financials"]["periods"], [])
        self.assertIn(("financials", "FY25: net worth above total assets"), {(r["section"], r["reason"]) for r in self.store.review_items()})
        ok = {"periods": [dict(bad["periods"][0], netWorth=400), bad["periods"][1]]}
        self.store.save(record(financials=ok))
        self.assertEqual(len(self._built()["financials"]["periods"]), 2)

    def test_no_gmp_can_reach_the_json(self):
        for key in ("gmp", "greyMarketPremium", "unlistedPrice", "expectedListing"):
            with self.assertRaises(Invalid):
                validate(record(**{key: 50}))
        self.store.save(record())
        self.store.build()
        for name in ("v1/ipos.json", "v1/history.json", "status.json"):
            with open(os.path.join(self.dir, "public", name), encoding="utf-8") as f:
                text = f.read().lower()
            for word in ("gmp", "grey market", "gray market", "kostak", "subject to sauda", "unlisted price"):
                self.assertNotIn(word, text, f"{word} in {name}")

    def test_draft_text_limits(self):
        with self.assertRaises(Invalid):
            validate(record(strengths=[{"title": "x" * 121}]))
        with self.assertRaises(Invalid):
            validate(record(risks=[{"title": "ok", "detail": "y" * 221}]))
        with self.assertRaises(Invalid):
            validate(record(strengths=[{"title": f"p{i}"} for i in range(9)]))
        with self.assertRaises(Invalid):
            validate(record(prospectusUrl="https://example.com/p.pdf"))
        with self.assertRaises(Invalid):
            validate(record(reservation={"qibPct": 50, "niiPct": 15, "retailPct": 30}))
        with self.assertRaises(Invalid):
            validate(record(company={"email": "not-an-email"}))
        with self.assertRaises(Invalid):
            validate(record(registrarContact={"website": "http://insecure.example"}))

    def test_logo_checks(self):
        with self.assertRaises(Invalid):
            self.store.save_logo("x", ".png", b"not an image")
        with self.assertRaises(Invalid):
            self.store.save_logo("x", ".gif", PNG)
        with self.assertRaises(Invalid):
            self.store.save_logo("x", ".png", PNG + b"\x00" * 300_001)
        with self.assertRaises(Invalid):
            self.store.save_logo("../x", ".png", PNG)


class FakeResp:
    def __init__(self, code, body=b"", text=""):
        self.status_code, self._body, self.text = code, body, text

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_content(self, n):
        yield self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(str(self.status_code))


class FakeSession:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, headers=None, timeout=None, stream=False):
        self.calls.append((url, dict(headers or {})))
        return self.routes(url)


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def client(self, routes):
        s = FakeSession(routes)
        return PoliteClient(self.dir, min_interval=0, session=s), s

    def test_caches_and_sends_honest_agent(self):
        def routes(url):
            if url.endswith("/robots.txt"):
                return FakeResp(200, text="User-agent: *\nAllow: /\n")
            return FakeResp(200, b"hello")
        c, s = self.client(routes)
        self.assertEqual(c.get("https://example.org/a"), "hello")
        self.assertEqual(c.get("https://example.org/a"), "hello")
        page_calls = [u for u, _ in s.calls if u.endswith("/a")]
        self.assertEqual(len(page_calls), 1)  # second read came from the cache
        ua = s.calls[-1][1]["User-Agent"]
        self.assertIn("AllotCheckData", ua)
        self.assertNotIn("Mozilla", ua)
        self.assertEqual(set(s.calls[-1][1]), {"User-Agent"})  # no other headers

    def test_robots_disallow(self):
        c, s = self.client(lambda u: FakeResp(200, text="User-agent: *\nDisallow: /\n") if u.endswith("robots.txt")
                           else FakeResp(200, b"x"))
        with self.assertRaises(Blocked):
            c.get("https://example.org/private")
        self.assertFalse(any(u.endswith("/private") for u, _ in s.calls))

    def test_403_is_not_retried(self):
        c, s = self.client(lambda u: FakeResp(404) if u.endswith("robots.txt") else FakeResp(403))
        with self.assertRaises(Blocked):
            c.get("https://example.org/a")
        self.assertEqual(len([u for u, _ in s.calls if u.endswith("/a")]), 1)

    def test_interval(self):
        c = PoliteClient(self.dir, min_interval=0.3,
                         session=FakeSession(lambda u: FakeResp(404) if u.endswith("robots.txt") else FakeResp(200, b"x")))
        t = time.time()
        c.get("https://example.org/1")
        c.get("https://example.org/2")
        self.assertGreaterEqual(time.time() - t, 0.6)  # robots + 2 pages, 0.3 s apart


    def test_a_silent_site_is_given_up_for_the_run(self):
        """17 Dec 2026: one registrar that didn't answer held a run for 3 h 25 min."""
        import requests
        from allotdata.http import HOST_STRIKES, GivenUp, no_answer

        def routes(u):
            if u.endswith("robots.txt"):
                return FakeResp(404)
            raise requests.ReadTimeout("Read timed out")
        c, s = self.client(routes)
        c._download = lambda url, _d=c._download: _d(url, max_resumes=0)
        errors = []
        for k in range(HOST_STRIKES + 3):
            with self.assertRaises(requests.RequestException) as e:
                c.get(f"https://slow.example/{k}")
            errors.append(e.exception)
        self.assertTrue(all(no_answer(e) for e in errors))
        self.assertIsInstance(errors[-1], GivenUp)
        self.assertEqual(HOST_STRIKES, len([u for u, _ in s.calls if not u.endswith("robots.txt")]))
        s.routes = lambda u: FakeResp(404) if u.endswith("robots.txt") else FakeResp(200, b"ok")
        self.assertEqual("ok", c.get("https://other.example/a"))            # other sites are still read

    def test_time_limit_of_a_step(self):
        from allotdata.http import GivenUp
        c, s = self.client(lambda u: FakeResp(404) if u.endswith("robots.txt") else FakeResp(200, b"x"))
        c.get("https://example.org/cached")
        with c.limit(-1):
            self.assertTrue(c.out_of_time())
            self.assertEqual("x", c.get("https://example.org/cached"))
            with self.assertRaises(GivenUp):
                c.get("https://example.org/new")
        self.assertFalse(c.out_of_time())
        self.assertEqual("x", c.get("https://example.org/new"))


class HealthTest(unittest.TestCase):
    def test_old_or_failed_status_fails(self):
        import sys
        from datetime import datetime, timezone
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
        import health
        now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(health.problems({"generated": "2026-12-11T06:00:00Z", "run": {"ok": True}}, now), [])
        self.assertTrue(health.problems({"generated": "2026-12-10T23:00:00Z", "run": {"ok": True}}, now))
        self.assertTrue(health.problems({"generated": "2026-12-11T11:00:00Z", "run": {"ok": False}}, now))


class ReviewNoiseTest(unittest.TestCase):
    """needs-review: only real parse failures of core sections, never "not in the document"."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir)

    def items(self, review):
        self.store.save({"name": "Acme Widgets Limited", "status": "draft", "rhpUrl": "https://www.sebi.gov.in/a.pdf", "review": review})
        return {(i["section"], i["reason"]) for i in self.store.review_items()}

    def test_not_read_yet_or_absent_sections_open_nothing(self):
        self.assertEqual(self.items({}), set())
        got = self.items({"prefilledAt": "2026-12-11T00:00:00Z", "present": ["financials"], "absent": ["objects", "issue"]})
        self.assertIn(("financials", "heading found in the document, content not read"), got)
        self.assertFalse({s for s, _ in got} & {"objects", "issue", "strengths", "risks", "reservation"})

    def test_ipo_closed_more_than_three_days_ago_opens_nothing(self):
        review = {"prefilledAt": "2026-12-11T00:00:00Z", "present": ["financials"], "absent": []}
        self.store.save({"name": "Acme Widgets Limited", "status": "draft", "rhpUrl": "https://www.sebi.gov.in/a.pdf",
                         "openDate": "2026-12-01", "closeDate": "2026-12-03", "review": review})
        self.assertTrue(self.store.review_items(today="2026-12-06"))     # 3 days after close: still reviewed
        self.assertEqual(self.store.review_items(today="2026-12-07"), [])  # 4 days: no longer matters, issue closes


class RulesTest(unittest.TestCase):
    def test_shipped_rules_validate_and_link_only_official_pages(self):
        import json as _json
        from allotdata.store import validate_rules
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(here, "rules", "rules.json"), encoding="utf-8") as f:
            doc = validate_rules(_json.load(f))
        r = doc["rules"]
        self.assertEqual(r["retailMaxInr"]["value"], 200000)
        self.assertEqual(r["upiMaxInr"]["value"], 500000)
        official = ("https://www.sebi.gov.in/", "https://www.incometaxindia.gov.in/")
        self.assertTrue(all(x["url"] is None or x["url"].startswith(official) for x in r.values()))
        # Tax estimate inputs (F4 holdings): Income Tax Department pages, transfers on or after 23 July 2024.
        self.assertEqual([r[k]["value"] for k in ("stcgRatePct", "ltcgRatePct", "ltcgExemptInr", "ltcgHoldMonths", "cessPct")], [20, 12.5, 125000, 12, 4])
        self.assertTrue(r["ltcgRatePct"]["url"].startswith("https://www.incometaxindia.gov.in/"))

    def test_rule_without_source_or_with_unofficial_link_is_refused(self):
        from allotdata.store import Invalid, validate_rules
        base = {"schema": 1, "verified": "2026-12-12"}
        with self.assertRaises(Invalid):
            validate_rules({**base, "rules": {"x": {"text": "t"}}})
        with self.assertRaises(Invalid):
            validate_rules({**base, "rules": {"x": {"text": "t", "source": "s", "url": "https://example.com/a"}}})
        with self.assertRaises(Invalid):
            validate_rules({**base, "rules": {"x": {"text": "t", "source": "s", "value": -1}}})
