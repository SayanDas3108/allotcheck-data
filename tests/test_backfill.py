"""fetch.Run._backfill with a fake browser: pager kept, bad rows skipped with a reason, Blocked stops, time budget."""
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

import fetch
from allotdata.http import Blocked
from allotdata.store import Store


class FakeLocator:
    def __init__(self, page, sel):
        self.page, self.sel = page, sel

    @property
    def first(self):
        return self

    def count(self):
        return 1

    def is_disabled(self):
        return self.page.pageno >= len(self.page.pages) - 1

    def click(self):
        if "next" in self.sel:
            self.page.pageno += 1
        else:
            self.page.pageno = 0


class FakePage:
    def __init__(self, pages):
        self.pages, self.pageno = pages, 0

    def fill(self, *_):
        pass

    def locator(self, sel):
        return FakeLocator(self, sel)

    def wait_for_timeout(self, *_):
        pass

    def content(self):
        return json.dumps(self.pages[self.pageno])


class FakeBrowser:
    min_interval = 0

    def __init__(self, pages):
        self._page = FakePage(pages)

    def get(self, url):
        return ""


class BackfillTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.dir, "data"))
        self.run = fetch.Run(Store(self.dir), client=None)
        rows = [[{"name": "Alpha Ltd"}, {"name": "Broken Ltd"}], [{"name": "Gamma Ltd"}, {"name": "Alpha Ltd"}]]
        self.b = FakeBrowser(rows)
        self.parse = mock.patch.object(fetch.bse, "parse_feed", lambda html, historical=False: json.loads(html) if html else [])
        self.parse.start()

    def tearDown(self):
        self.parse.stop()
        shutil.rmtree(self.dir)

    def test_rows_of_all_pages_visited_bad_ones_skipped(self):
        seen = []

        def issue(b, row):
            if row["name"].startswith("Broken"):
                raise ValueError("no detail table")
            seen.append(row["name"])
        self.run._bse_issue = issue
        self.run._backfill(self.b, 30)
        self.run._write_backfill()
        self.assertEqual(seen, ["Alpha Ltd", "Gamma Ltd"])          # Alpha once, page 2 reached
        bf = json.load(open(os.path.join(self.dir, "data", "backfill.json"), encoding="utf-8"))
        self.assertEqual(bf["visited"], 2)
        self.assertEqual([s["name"] for s in bf["skipped"]], ["Broken Ltd"])
        self.assertIn("no detail table", bf["skipped"][0]["reason"])
        self.assertTrue(bf["complete"])
        self.assertEqual(self.run.status["backfill"]["skipped"], 1)

    def test_blocked_stops_the_walk(self):
        def issue(b, row):
            raise Blocked("HTTP 403 from www.bseindia.com")
        self.run._bse_issue = issue
        with self.assertRaises(Blocked):
            self.run._backfill(self.b, 30)

    def test_time_budget_marks_rest_for_next_run(self):
        self.run._bse_issue = lambda b, row: None
        self.run._backfill(self.b, 30, budget_s=-1)
        self.assertFalse(self.run.backfill["complete"])
        self.assertEqual(self.run.backfill["visited"], 0)
        self.assertTrue(all("time budget" in s["reason"] for s in self.run.backfill["skipped"]))


if __name__ == "__main__":
    unittest.main()


class CoverAndCompanySiteTest(unittest.TestCase):
    """Prospectus covers (Dec 2026) and the company-site Basis of Allotment search."""

    def test_issue_price_cover_variants(self):
        from allotdata import sebi
        guj = ("FOR CASH AT A PRICE OF ₹ 152 PER EQUITY SHARE (INCLUDING A SHARE PREMIUM OF ₹ 142 PER EQUITY SHARE) "
               "(“OFFER PRICE”) ... face value of ₹ 100 each ... face value of ₹10 each ... OFFER PRICE IS 15.20 TIMES THE FACE VALUE")
        self.assertEqual(sebi.parse_issue_price(guj), 152.0)                 # another instrument's ₹100 face value
        mono = "FOR CASH AT A PRICE OF ₹ 65/- PER EQUITY SHARE (INCLUDING A SHARE PREMIUM OF ₹ 55/- PER EQUITY SHARE), AGGREGATING TO ₹ 17,550 LAKHS (“THE ISSUE”)"
        self.assertEqual(sebi.parse_issue_price(mono), 65.0)
        swara = ("allocated to Eligible Employees Bidding in the Employee Reservation Portion at a price of ₹101 per Equity Share "
                 "(including a securities premium of ₹99 per Equity Share) after considering a discount of ₹10 per Equity Share on the Offer Price. "
                 "AT A PRICE OF ₹111^ PER EQUITY SHARE (INCLUDING A SHARE PREMIUM OF ₹109^ PER EQUITY SHARE) ( “OFFER PRICE”) "
                 "face value of ₹ 2 each OFFER PRICE IS 55.50 TIMES THE FACE VALUE")
        self.assertEqual(sebi.parse_issue_price(swara), 111.0)               # not the employee price

    def test_close_date_rhp_and_prospectus(self):
        from allotdata.rhp import parse_close_date
        self.assertEqual(parse_close_date("BID/ OFFER \nCLOSES ON(1) \nMONDAY, \nDECEMBER 07, \n2026"), "2026-12-07")
        self.assertEqual(parse_close_date("BID/OFFER CLOSED ON^ Tuesday, December 8, 2026 ^ The UPI"), "2026-12-08")
        self.assertEqual(parse_close_date("BID / OFFER CLOSED ON# Thursday, October 29, 2026"), "2026-10-29")
        self.assertIsNone(parse_close_date("BID/OFFER CLOSES ON [●]"))

    def test_integris_basis_of_allotment(self):
        from allotdata import boa
        with open(os.path.join(os.path.dirname(__file__), "fixtures", "boa_integris_2026-12.txt"), encoding="utf-8") as f:
            t = f.read()
        rows = {r["category"]: r for r in boa.parse(t)}
        self.assertEqual(rows["Retail"], {"category": "Retail", "applied": 1_23_572, "valid": 1_20_348, "ratio": "273 : 433", "reserved": 23_52_225})
        self.assertEqual(rows["Total"]["applied"], 1_34_366)
        self.assertEqual(boa.subscription(t)["overall"], 1.5901)

    def test_find_boa_follows_a_page_to_its_pdf_and_stays_on_the_site(self):
        from allotdata import company
        pages = {
            "https://acme.com": '<a href="/investor-relations/">Investors</a><a href="https://other.com/boa.pdf">Basis of Allotment</a>',
            "https://acme.com/investor-relations/": '<a href="/ir/boa-ad-acme/">Basis of Allotment</a>',
            "https://acme.com/ir/boa-ad-acme/": '<a href="/wp-content/uploads/Acme_BOA-Ad.pdf">Download</a>',
        }

        class Client:
            def get(self, url, ttl=0, binary=False):
                return pages[url]
        self.assertEqual(company.find_boa(Client(), "https://acme.com", "acme.com"),
                         ["https://acme.com/wp-content/uploads/Acme_BOA-Ad.pdf"])


class CoverDatesTest(unittest.TestCase):
    """Cover text as printed on real RHPs (Dec 2026)."""
    TMC = ("ANCHOR INVESTOR BID/ ISSUE PERIOD Thursday, December 3, 2026 BID/ISSUE OPENS ON Friday, December 4, 2026 "
           "BID/ISSUE CLOSES ON Tuesday, December 8, 2026^ ^ UPI mandate end time and date shall be at 5:00 pm on the "
           "Bid/ Issue Closing Date.")
    TRAVELSTACK = ("INVESTOR BIDDING DATE* Thursday, December 3, 2026 BID/OFFER OPENS ON Friday, December 4, 2026 "
                   "BID/OFFER CLOSES ON** Tuesday, December 8, 2026*** *Our Company, in consultation with the BRLMs")
    ATOMBERG = ("ANCHOR INVESTOR BID/OFFER PERIOD THURSDAY, DECEMBER 10, 2026 BID/ OFFER OPENS ON FRIDAY, DECEMBER 11, "
                "2026 BID/ OFFER CLOSES ON TUESDAY DECEMBER 15, 2026*")

    def test_open_and_close(self):
        from allotdata.rhp import parse_close_date, parse_open_date
        for text, o, c in ((self.TMC, "2026-12-04", "2026-12-08"), (self.TRAVELSTACK, "2026-12-04", "2026-12-08"),
                           (self.ATOMBERG, "2026-12-11", "2026-12-15")):
            self.assertEqual(parse_open_date(text), o)
            self.assertEqual(parse_close_date(text), c)

    def test_anchor_date_is_never_the_opening_date(self):
        from allotdata.rhp import parse_open_date
        self.assertIsNone(parse_open_date("ANCHOR INVESTOR BID/OFFER PERIOD THURSDAY, DECEMBER 10, 2026"))
        self.assertIsNone(parse_open_date("BID/OFFER OPENS ON [●]"))

    def test_mandate_end(self):
        from allotdata.rhp import parse_mandate_end
        self.assertEqual(parse_mandate_end(self.TMC), "17:00")
        self.assertEqual(parse_mandate_end("UPI mandate end time and date shall be at 4.30 p.m. on the closing date"), "16:30")
        self.assertIsNone(parse_mandate_end(self.ATOMBERG))

    def test_filing_page_with_upper_case_pdf(self):
        from allotdata import sebi
        html = "<iframe src='../../../web/?file=https://www.sebi.gov.in/sebi_data/attachdocs/dec-2026/1796628228140.PDF' width='100%'>"
        self.assertEqual(sebi.parse_filing_pdf(html), "https://www.sebi.gov.in/sebi_data/attachdocs/dec-2026/1796628228140.PDF")


class StoreDatesTest(unittest.TestCase):
    def test_dates_and_mandate_validated_and_published(self):
        from allotdata.store import Invalid, validate
        r = validate({"name": "X Limited", "openDate": "2026-12-04", "closeDate": "2026-12-08", "rhpDate": "2026-11-30",
                      "issue": {"mandateEnd": "17:00"}})
        self.assertEqual((r["openDate"], r["closeDate"], r["rhpDate"], r["issue"]["mandateEnd"]),
                         ("2026-12-04", "2026-12-08", "2026-11-30", "17:00"))
        with self.assertRaises(Invalid):
            validate({"name": "X Limited", "openDate": "2026-12-09", "closeDate": "2026-12-08"})
        with self.assertRaises(Invalid):
            validate({"name": "X Limited", "issue": {"mandateEnd": "5 pm"}})


class PendingRhpsTest(unittest.TestCase):
    """Every RHP gets read: no count cap, newest first, unread before re-reads."""

    def test_order_and_selection(self):
        import fetch
        now = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)
        v = fetch.PREFILL_VERSION
        recs = [
            {"name": "Old unread", "rhpUrl": "u1", "rhpDate": "2026-11-01"},
            {"name": "New unread", "rhpUrl": "u2", "rhpDate": "2026-12-10"},
            {"name": "Done", "rhpUrl": "u3", "rhpDate": "2026-12-11", "review": {"prefilledAt": "2026-12-11T00:00:00Z", "prefillVersion": v}},
            {"name": "Old parser", "rhpUrl": "u4", "rhpDate": "2026-12-05", "review": {"prefilledAt": "2026-12-01T00:00:00Z", "prefillVersion": -1}},
            {"name": "Failing 2 days", "rhpUrl": "u5", "rhpDate": "2026-12-12",
             "review": {"prefilledAt": "2026-12-10T00:00:00Z", "prefillVersion": v, "failedSince": "2026-12-10T00:00:00Z"}},
            {"name": "Failing today", "rhpUrl": "u6", "rhpDate": "2026-12-12",
             "review": {"prefilledAt": "2026-12-12T06:00:00Z", "prefillVersion": v, "failedSince": "2026-12-12T06:00:00Z"}},
            {"name": "No document", "rhpDate": "2026-12-12"},
            {"name": "Prospectus only", "prospectusUrl": "p7", "rhpDate": "2026-12-01"},
        ]
        got = [r["name"] for r in fetch.pending_rhps(recs, now)]
        self.assertEqual(["New unread", "Old parser", "Prospectus only", "Old unread", "Failing 2 days"], got)

    def test_forty_new_rhps_are_all_pending(self):
        import fetch
        recs = [{"name": f"IPO {k}", "rhpUrl": f"u{k}", "rhpDate": f"2026-12-{k % 28 + 1:02d}"} for k in range(40)]
        self.assertEqual(40, len(fetch.pending_rhps(recs, datetime(2026, 12, 12, tzinfo=timezone.utc))))


class ObjectsTableTest(unittest.TestCase):
    """Bombay Coated's RHP (SEBI, Oct 2026), 'Utilisation of Net Proceeds': footnote markers and the header
    repeated on the next page must not become objects or negative amounts."""

    def test_bombay_coated_layout(self):
        from allotdata import rhp
        p1 = ("UTILISATION OF NET PROCEEDS\n"
              "The Net Proceeds are proposed to be utilised in accordance with the details provided in the following table: \n"
              "(₹ in million) \nSr. \nNo. \nParticulars \nEstimated Amount \n1. \n"
              "Repayment/pre-payment, in full or in part, of certain borrowings availed by our Company \n1,250.00 \n2. \n"
              "Financing the cost towards acquisition of capital equipment under existing lease \n"
              "arrangements with Siemens Financial Services Private Limited \n157.70  \n3. \n"
              "General corporate purposes (1)(2) \n [●]\n")
        p2 = ("Sr. No. Particulars Estimated Amount \nTotal \n[●] \n(1) \n"
              "To be finalised upon determination of the Issue Price and updated in the Prospectus prior to filing with the RoC. \n"
              "(2) \nThe amount utilised for general corporate purposes shall not exceed 25% of the Gross Proceeds.\n")
        got = rhp.parse_objects([p1, p2])
        self.assertEqual([
            {"text": "Repayment/pre-payment, in full or in part, of certain borrowings availed by our Company", "amountCr": 125.0},
            {"text": "Financing the cost towards acquisition of capital equipment under existing lease arrangements with Siemens Financial Services Private Limited", "amountCr": 15.77},
            {"text": "General corporate purposes", "amountCr": None},
        ], got)
