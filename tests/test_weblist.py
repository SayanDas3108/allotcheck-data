"""Third-party IPO list (fallback) and the daily coverage check: real pages cut down."""
import json
import os
import tempfile
import unittest

from allotdata import weblist as w
from allotdata.greymarket import SOURCES
from allotdata.store import Store
from tests.test_greymarket import FakeClient, fx

TODAY = "2026-12-17"
ALPS = "https://www.gmpwatch.in/alps-digital-devices-ipo-gmp-today-grey-market-premium/"


def pages():
    return {SOURCES["gmpwatch"]["list"]: fx("gmpwatch_list_2026-12-17.html"),
            SOURCES["ipogyani"]["list"]: fx("ipogyani_list_2026-12-17.html"), ALPS: fx("gmpwatch_alps_2026-12-17.html")}


def run(client, records=(), prev=None, full=False):
    out = w.collect(client, prev, list(records), TODAY, lambda m: None, blocked=PermissionError, sleep=lambda s: None)
    return out if full else out[:3]


class WebListTest(unittest.TestCase):
    def test_list_fields_exchange_and_source(self):
        doc, _, _ = run(FakeClient(pages()))
        by = {r["name"]: r for r in doc["ipos"]}
        a = by["Alps Digital Devices"]
        self.assertEqual(("SME", ["NSE"], "2026-12-15", "2026-12-17", 112.0, 118.0, 1200, "GMPWatch"),
                         tuple(a[k] for k in ("segment", "exchanges", "openDate", "closeDate", "priceLow", "priceHigh", "lotSize", "source")))
        self.assertRegex(a["asOf"], r"^\d{4}-\d{2}-\d{2}T[\d:]+Z$")
        k = by["Krishna Buildspace"]                    # only IPOGyani has it; its "lot 1" means not announced
        self.assertEqual(("IPOGyani", None, None), (k["source"], k["lotSize"], k["priceHigh"]))

    def test_closed_issues_and_trusts_are_left_out(self):
        names = [r["name"] for r in run(FakeClient(pages()))[0]["ipos"]]
        self.assertNotIn("Lalbaba Engineering", names)
        self.assertFalse([n for n in names if "InvIT" in n])

    def test_only_list_fields_are_published(self):
        doc, _, _ = run(FakeClient(pages()))
        want = {"name", "segment", "exchanges", "openDate", "closeDate", "priceLow", "priceHigh", "lotSize", "source", "asOf"}
        for r in doc["ipos"]:
            self.assertEqual(want, set(r))

    def test_a_refusal_is_not_retried_and_the_other_site_fills_in(self):
        c = FakeClient(pages(), refuse=("gmpwatch",))
        doc, _, notes = run(c)
        self.assertEqual(1, sum("gmpwatch" in u for u in c.asked))
        self.assertEqual({"IPOGyani"}, {r["source"] for r in doc["ipos"]})
        self.assertIn("gmpwatch refused", notes)

    def test_nothing_readable_keeps_the_last_list_with_its_own_time(self):
        first, _, _ = run(FakeClient(pages()))
        old = [dict(r, asOf="2026-12-17T01:00:00Z") for r in first["ipos"]] + [dict(first["ipos"][0], name="Old", closeDate="2026-12-16")]
        doc, cov, _ = run(FakeClient({}), prev={"ipos": old})
        self.assertEqual(len(first["ipos"]), len(doc["ipos"]))
        self.assertEqual({"2026-12-17T01:00:00Z"}, {r["asOf"] for r in doc["ipos"]})

    def test_coverage_names_only_open_mainboard_issues_we_lack(self):
        _, cov, _ = run(FakeClient(pages()), records=[{"name": "Krishna Buildspace Limited"}])
        by = {r["name"]: r for r in cov["table"]}
        self.assertTrue(by["Krishna Buildspace"]["official"])
        self.assertFalse(by["Alps Digital Devices"]["official"])
        self.assertEqual(["Ujin Pharma"], cov["missing"])        # SME issues have no SEBI document: listed, not "missing"
        _, cov, _ = run(FakeClient(pages()), records=[{"name": "UJIN PHARMA LIMITED"}])
        self.assertEqual([], cov["missing"])

    def test_missing_opens_one_review_item_for_the_day(self):
        with tempfile.TemporaryDirectory() as d:
            s = Store(d)
            os.makedirs(os.path.join(d, "data"), exist_ok=True)
            with open(os.path.join(d, "data", "coverage.json"), "w", encoding="utf-8") as f:
                json.dump({"date": TODAY, "missing": ["Ujin Pharma"]}, f)
            self.assertEqual([("Ujin Pharma", "coverage")], [(i["name"], i["section"]) for i in s.review_items(TODAY)])
            self.assertEqual([], s.review_items("2026-12-18"))

    def test_closed_in_the_last_45_days_come_from_the_list_pages_alone(self):
        c = FakeClient(pages())
        doc, _, _ = run(c)
        closed = doc["closed"]
        self.assertTrue(closed)
        by = {r["name"]: r for r in closed}
        self.assertIn("Lalbaba Engineering", by)                 # closed before TODAY: here, not in "ipos"
        self.assertNotIn("Lalbaba Engineering", [r["name"] for r in doc["ipos"]])
        first = "2026-11-02"                                    # TODAY - 45 days
        for r in closed:
            self.assertTrue(first <= r["closeDate"] < TODAY, r)
            self.assertNotRegex(r["name"], r"(?i)\b(invit|reit)\b")
            self.assertEqual({"name", "segment", "exchanges", "openDate", "closeDate", "priceLow", "priceHigh", "lotSize", "source", "asOf"}, set(r))
        self.assertEqual(sorted((r["closeDate"] for r in closed), reverse=True), [r["closeDate"] for r in closed])
        # no detail page is opened for a closed issue: only the list pages and the open issues' own pages
        self.assertFalse([u for u in c.asked if "lalbaba" in u.lower()])

    def test_closed_rows_survive_a_day_with_no_site(self):
        first, _, _ = run(FakeClient(pages()))
        doc, _, _ = run(FakeClient({}), prev=first)
        self.assertEqual(len(first["closed"]), len(doc["closed"]))

    def test_one_site_giving_nothing_keeps_its_own_last_rows(self):
        """GitHub, 23 Dec 2026 04:43 IST: GMPWatch showed a bot check; the closed list fell from 45 to IPOGyani's 9."""
        first, _, _ = run(FakeClient(pages()))
        p = dict(pages())
        p[SOURCES["gmpwatch"]["list"]] = "<title>One moment, please...</title>"
        c = FakeClient(p)
        doc, _, notes, counts = run(c, prev=first, full=True)
        self.assertEqual(2, c.asked.count(SOURCES["gmpwatch"]["list"]))         # tried once more, the same way
        self.assertEqual(0, counts["gmpwatch"])
        self.assertTrue(counts["ipogyani"] > 0)
        gw = {r["name"] for r in first["closed"] if r["source"] == "GMPWatch"}
        self.assertTrue(gw and gw <= {r["name"] for r in doc["closed"]})
        self.assertEqual({r["name"] for r in first["closed"]}, {r["name"] for r in doc["closed"]})

    def test_sites_that_forbid_it_are_not_sources(self):
        for s in SOURCES.values():
            self.assertNotRegex(s["host"], "groww|chittorgarh|nseindia|bseindia")


if __name__ == "__main__":
    unittest.main()
