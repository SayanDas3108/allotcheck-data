"""Prospectus covers, company-site search, pending RHPs, dates."""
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

    PROGRAMME = ("On the Bid/Offer Closing Date, the Bids shall be uploaded until: (i) 4.00 p.m. IST in case of Bids by QIBs and "
                 "Non-Institutional Bidders, and (ii) until 5.00 p.m. IST or such extended time as permitted by the Stock Exchanges, "
                 "in case of Bids by Retail Individual Bidders.")

    def test_closing_times(self):
        from allotdata.rhp import extract_pages, parse_close_times
        self.assertEqual(parse_close_times(self.PROGRAMME), ("16:00", "17:00"))
        self.assertIsNone(parse_close_times("Bids shall be uploaded until 5.00 p.m. IST."))
        cut = self.PROGRAMME.index("(ii)")
        got = extract_pages(["cover", self.PROGRAMME[:cut], self.PROGRAMME[cut:]])       # over a page break
        self.assertEqual((got["closeInstitutional"], got["closeIndividual"], got["closeTimesPage"]), ("16:00", "17:00", 2))

    def test_filing_page_with_upper_case_pdf(self):
        from allotdata import sebi
        html = "<iframe src='../../../web/?file=https://www.sebi.gov.in/sebi_data/attachdocs/dec-2026/1796628228140.PDF' width='100%'>"
        self.assertEqual(sebi.parse_filing_pdf(html), "https://www.sebi.gov.in/sebi_data/attachdocs/dec-2026/1796628228140.PDF")


class RefusedSectionTest(unittest.TestCase):
    """Ujin Pharma, 17 Dec 2026: one impossible amount kept the whole IPO from being saved."""
    def test_only_the_bad_section_is_left_out(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "data"))
            run = fetch.Run(Store(d), client=None)
            rec = {"name": "Ujin Pharma Limited", "closeDate": "2026-12-21", "openDate": "2026-12-17", "faceValue": 10,
                   "objects": [{"text": "each aggregating up to ₹[●] million", "amountCr": 2708310.0}], "leadManagers": ["A Limited"]}
            with mock.patch("builtins.print"):
                saved = run._save_read(rec)
            self.assertEqual(([], 10, ["A Limited"], "2026-12-21"), (saved["objects"], saved["faceValue"], saved["leadManagers"], saved["closeDate"]))
            self.assertIn("objects[0].amountCr", run.status["log"][-1])

    def test_cut_company_name(self):
        from allotdata.sebi import company_name
        self.assertEqual("Sagar Defence Engineering Limited", company_name("Sagar Defence Engineering Limite "))
        self.assertEqual("Encube Ethicals Limited", company_name("Encube Ethicals Limited"))


class StoreDatesTest(unittest.TestCase):
    def test_dates_and_mandate_validated_and_published(self):
        from allotdata.store import Invalid, validate
        r = validate({"name": "X Limited", "openDate": "2026-12-04", "closeDate": "2026-12-08", "rhpDate": "2026-11-30",
                      "issue": {"mandateEnd": "17:00", "closeInstitutional": "16:00", "closeIndividual": "17:00"}})
        self.assertEqual((r["issue"]["closeInstitutional"], r["issue"]["closeIndividual"]), ("16:00", "17:00"))
        self.assertEqual((r["openDate"], r["closeDate"], r["rhpDate"], r["issue"]["mandateEnd"]),
                         ("2026-12-04", "2026-12-08", "2026-11-30", "17:00"))
        with self.assertRaises(Invalid):
            validate({"name": "X Limited", "openDate": "2026-12-09", "closeDate": "2026-12-08"})
        with self.assertRaises(Invalid):
            validate({"name": "X Limited", "issue": {"mandateEnd": "5 pm"}})
        with self.assertRaises(Invalid):
            validate({"name": "X Limited", "issue": {"closeIndividual": "5 pm"}})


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
