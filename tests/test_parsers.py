"""Parser tests on real public pages: SEBI's RHP list and filing page, and text from a real RHP (Atomberg)."""
import os
import unittest

from allotdata import rhp, sebi
from allotdata.normalize import nkey, slug

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


class NormalizeTest(unittest.TestCase):
    def test_nkey_matches_app(self):
        self.assertEqual(nkey("Travelstack Tech Limited - IPO"), "TRAVELSTACKTECH")
        self.assertEqual(nkey("TRAVELSTACK TECH LTD"), "TRAVELSTACKTECH")
        self.assertEqual(nkey("Encube Ethicals SME IPO"), "ENCUBEETHICALS")

    def test_slug(self):
        self.assertEqual(slug("Atomberg Technologies Limited"), "atomberg-technologies")
        self.assertEqual(slug("!!!"), "ipo")


class SebiTest(unittest.TestCase):
    def test_listing(self):
        rows = sebi.parse_listing(fixture("sebi_rhp_list_2026-12-10.html"))
        self.assertGreater(len(rows), 10)
        for r in rows:
            self.assertRegex(r["date"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertTrue(r["url"].startswith("https://www.sebi.gov.in/"))
            self.assertNotIn("RHP", r["company"][-5:])
        atom = [r for r in rows if r["company"].startswith("Atomberg")]
        self.assertTrue(atom)
        self.assertEqual(atom[0]["kind"], "RHP")

    def test_filing_pdf(self):
        pdf = sebi.parse_filing_pdf(fixture("sebi_detail_atomberg_2026-12-10.html"))
        self.assertTrue(pdf.startswith("https://www.sebi.gov.in/") and pdf.endswith(".pdf"))
        self.assertIsNone(sebi.parse_filing_pdf("<html></html>"))

    def test_empty(self):
        self.assertEqual(sebi.parse_listing("<html><body>nothing</body></html>"), [])


class NumberTest(unittest.TestCase):
    def test_to_number(self):
        self.assertEqual(rhp.to_number("9,636.10"), 9636.10)
        self.assertEqual(rhp.to_number("(699.72)"), -699.72)
        self.assertEqual(rhp.to_number("2433.03"), 2433.03)
        self.assertEqual(rhp.to_number("₹ 10"), 10)
        self.assertIsNone(rhp.to_number("[●]"))
        self.assertIsNone(rhp.to_number("Revenue"))
        self.assertIsNone(rhp.to_number("-"))

    def test_unit_factor(self):
        self.assertEqual(rhp.unit_factor("(₹ in million, unless otherwise stated)"), 0.1)
        self.assertEqual(rhp.unit_factor("(₹ in lakhs)"), 0.01)
        self.assertEqual(rhp.unit_factor("(in ₹ crore)"), 1.0)
        self.assertIsNone(rhp.unit_factor("no unit here"))

    def test_period_labels(self):
        lines = ["Particulars", "September 30, 2026", "September 30, 2025", "March 31, 2026", "March 31, 2025",
                 "December 31, 2024", "June 30, 2024", "Revenue from operations"]
        self.assertEqual(rhp._period_labels(lines), ["H1 FY27", "H1 FY26", "FY26", "FY25", "9M FY25", "Q1 FY25"])
        self.assertEqual(rhp._period_labels(["Particulars", "Fiscal 2026", "Fiscal 2025", "Revenue"]), ["FY26", "FY25"])


class SummaryTableTest(unittest.TestCase):
    """A short one-page summary table, as many RHPs have."""
    TEXT = """SUMMARY OF FINANCIAL INFORMATION
(₹ in lakhs)
Particulars
Fiscal 2026
Fiscal 2025
Fiscal 2024
Revenue from operations
12,000.00
10,000.00
8,000.00
Restated profit after tax for the year
1,500.00
(200.00)
-
Net worth
6,000.00
4,500.00
4,700.00
Total borrowings
900.00
1,100.00
1,000.00
"""

    def test_found_and_parsed(self):
        self.assertEqual(rhp.find_summary_pages(["cover", self.TEXT]), [1])
        tab = rhp.parse_financial_table(self.TEXT)
        self.assertEqual(tab["unitFactor"], 0.01)
        p = {x["label"]: x for x in tab["periods"]}
        self.assertEqual(p["FY26"]["revenue"], 120.0)
        self.assertEqual(p["FY25"]["pat"], -2.0)
        self.assertIsNone(p["FY24"]["pat"])  # '-' is nil, not zero
        self.assertEqual(p["FY24"]["netWorth"], 47.0)
        self.assertEqual(p["FY26"]["borrowings"], 9.0)

    def test_no_table(self):
        self.assertIsNone(rhp.parse_financial_table("Particulars\nnothing useful"))


class AtombergRhpTest(unittest.TestCase):
    """Text of selected pages from Atomberg Technologies' RHP (filed with SEBI, Dec 2026). Other pages are blank."""

    @classmethod
    def setUpClass(cls):
        cls.pages = fixture("rhp_atomberg_pages.txt").split("\f")
        cls.result = rhp.extract_pages(cls.pages)

    def test_registrar(self):
        self.assertEqual(self.result["registrar"], "MUFG Intime India Private Limited")
        self.assertEqual(self.result["registrarCode"], "MUFG")

    def test_cover(self):
        self.assertEqual(self.result["faceValue"], 10.0)
        self.assertEqual(self.result["issue"]["freshCr"], 425.0)
        self.assertIsNone(self.result["issue"]["ofsCr"])  # OFS amount is [●] until pricing: never guessed
        self.assertIn("ICICI Securities Limited", self.result["leadManagers"])
        self.assertEqual(len(self.result["leadManagers"]), 3)

    def test_restated_financials(self):
        p = {x["label"]: x for x in self.result["financials"]["periods"]}
        self.assertEqual(list(p), ["H1 FY27", "H1 FY26", "FY26", "FY25", "FY24"])
        # ₹ million -> ₹ crore
        self.assertEqual(p["FY26"]["revenue"], 1293.77)
        self.assertEqual(p["FY26"]["pat"], -148.88)
        self.assertEqual(p["FY26"]["assets"], 1194.64)
        self.assertEqual(p["FY26"]["netWorth"], 186.15)
        self.assertEqual(p["FY26"]["borrowings"], 257.53)  # non-current 142.25 + current 2,433.03
        self.assertEqual(p["H1 FY27"]["pat"], 15.9)
        self.assertEqual(p["FY24"]["revenue"], 796.98)
        self.assertEqual(self.result["financialsPage"], 94)

    def test_objects(self):
        objs = self.result["objects"]
        self.assertEqual([o["amountCr"] for o in objs], [90.0, 130.0, 100.0, None])
        self.assertTrue(objs[0]["text"].startswith("Repayment / prepayment"))
        self.assertEqual(objs[3]["text"], "General corporate purposes")

    def test_always_warns_to_review(self):
        self.assertTrue(any("check every value" in w for w in self.result["warnings"]))

    def test_blank_document(self):
        r = rhp.extract_pages(["", "", ""])
        self.assertEqual(r["financials"]["periods"], [])
        self.assertEqual(r["objects"], [])
        self.assertIsNone(r["registrar"])


if __name__ == "__main__":
    unittest.main()


class RhpDraftsTest(unittest.TestCase):
    """Contacts, reservation, strengths and risks from the real Atomberg RHP (cover, Offer Structure,
    Our Strengths and Risk Factors pages with their bold/italic styles)."""

    @classmethod
    def setUpClass(cls):
        import json
        cls.fx = json.loads(fixture("rhp_atomberg_rich.json"))
        cls.cover = "\n".join(cls.fx["cover"])

    def test_company_contact(self):
        c = rhp.parse_company_contact(self.cover)
        self.assertTrue(c["address"].startswith("3rd Floor, Tower B, 247 Embassy Park"))
        self.assertTrue(c["address"].endswith("Maharashtra, India"))
        self.assertEqual(c["phone"], "+91 022 6590 7575")
        self.assertEqual(c["email"], "investors@atomberg.com")
        self.assertEqual(c["website"], "https://www.atomberg.com")

    def test_registrar_contact(self):
        c = rhp.parse_registrar_contact(self.cover, "MUFG Intime India Private Limited")
        self.assertEqual(c, {"phone": "+91 810 811 4949", "email": "atomberg.ipo@in.mpms.mufg.com", "website": "https://in.mpms.mufg.com"})
        self.assertIsNone(rhp.parse_registrar_contact(self.cover, None))

    def test_reservation(self):
        r = rhp.parse_reservation(self.fx["offer_structure_pages"])
        self.assertEqual(r, {"qibPct": 75.0, "niiPct": 15.0, "retailPct": 10.0, "anchorOfQibPct": 60.0, "employeeCr": 4.0})
        self.assertIsNone(rhp.parse_reservation(["no such section"]))

    def test_strengths(self):
        s = rhp.parse_strengths([self.fx["qualitative_page"]], self.fx["strength_lines"])
        self.assertEqual(len(s), 6)
        self.assertEqual(s[0]["title"], "R&D-led, platform-driven approach driving innovation and multi-category scalability")
        self.assertTrue(s[5]["title"].startswith("We are a founder-led company"))
        self.assertTrue(s[5]["detail"].startswith("We are a founder-led company, founded in 2012"))
        details = [x["detail"] for x in s if x["detail"]]
        self.assertEqual(len(details), len(set(details)), "a detail is used once")
        self.assertTrue(all(len(x["title"]) <= 120 and len(x["detail"] or "") <= 220 for x in s))

    def test_strengths_without_qualitative_list(self):
        s = rhp.parse_strengths([], self.fx["strength_lines"])
        self.assertEqual(s[2]["title"], "Premium consumer brand with strong pricing power")

    def test_risks(self):
        r = rhp.parse_risks(self.fx["risk_lines"])
        self.assertEqual(len(r), 6)
        self.assertEqual(r[0]["title"], "Our revenue is substantially dependent on sales of appliances in our Home Appliances segment")
        self.assertTrue(r[1]["detail"].startswith("We have incurred a loss in each Financial Year since our incorporation in 2012"))
        self.assertTrue(all(len(x["title"]) <= 120 and len(x["detail"] or "") <= 220 for x in r))
        self.assertEqual(rhp.parse_risks(self.fx["risk_lines"], max_n=2), r[:2])


class BhavcopyTest(unittest.TestCase):
    def setUp(self):
        import os
        from allotdata import bhav
        self.bhav = bhav
        p = os.path.join(os.path.dirname(__file__), "fixtures", "bse_bhavcopy_20261210_trimmed.csv")
        self.rows = bhav.parse(open(p, encoding="utf-8").read())

    def test_listing_day_row_has_no_previous_close(self):
        hit = self.bhav.listing_row(self.rows, "Encube Ethicals Limited")
        self.assertEqual(hit["listingOpen"], 950.0)
        self.assertEqual((hit["dayHigh"], hit["dayLow"]), (1027.15, 907.3))
        self.assertEqual(hit["date"], "2026-12-10")
        self.assertEqual(hit["segment"], "MAINBOARD")

    def test_not_a_listing_day_when_it_traded_before(self):
        # Monomark and Swara traded on 10 Dec but listed earlier (previous close present).
        self.assertIsNone(self.bhav.listing_row(self.rows, "Monomark Engineering (India) Limited"))
        self.assertIsNone(self.bhav.listing_row(self.rows, "Swara Baby Products Limited"))

    def test_truncated_names_match_by_prefix_only(self):
        self.assertTrue(self.bhav._matches("Monomark Engineering (India) L", "Monomark Engineering (India) Limited"))
        self.assertFalse(self.bhav._matches("Swaraj Engines Ltd.", "Swara Baby Products Limited"))

    def test_url_format(self):
        from datetime import date
        self.assertTrue(self.bhav.url(date(2026, 12, 10)).endswith("BhavCopy_BSE_CM_0_0_0_20261210_F_0000.CSV"))


class ListingsAndApplicationsTest(unittest.TestCase):
    def test_listing_needs_official_numbers(self):
        from allotdata.store import Invalid, validate_listing
        ok = validate_listing({"name": "Encube Ethicals Limited", "listedOn": "2026-12-10", "issuePrice": 657, "listingOpen": 950, "overall": 50.1,
                               "sources": {"listing": "https://www.bseindia.com/download/BhavCopy/Equity/x.CSV"}})
        self.assertEqual(ok["listingOpen"], 950)
        with self.assertRaises(Invalid):
            validate_listing({"name": "X", "issuePrice": 100, "overall": 2})            # no listing price
        with self.assertRaises(Invalid):
            validate_listing({"name": "X", "issuePrice": 100, "listingOpen": 120, "overall": 2, "sources": {"listing": "https://example.com/a"}})

    def test_application_counts_need_a_named_official_source(self):
        from allotdata.store import Invalid, _applications
        a = _applications({"source": "Basis of Allotment (MUFG Intime), BSE notice", "url": "https://www.bseindia.com/downloads/UploadDocs/Notices/1/1.pdf",
                           "rows": [{"category": "Retail", "applied": "1234567", "valid": 1200000, "ratio": "1 : 5"}, {"category": "sNII"}]})
        self.assertEqual(a["rows"], [{"category": "Retail", "applied": 1234567, "valid": 1200000, "uniquePans": None, "ratio": "1 : 5", "reserved": None}])
        with self.assertRaises(Invalid):
            _applications({"rows": [{"category": "Retail", "applied": 5}]})                       # no source
        with self.assertRaises(Invalid):
            _applications({"source": "x", "url": "https://chittorgarh.com/a", "rows": [{"category": "Retail", "applied": 5}]})
        with self.assertRaises(Invalid):
            _applications({"source": "x", "rows": [{"category": "Retail", "applied": 5.5}]})


class SebiPriceAndChecksTest(unittest.TestCase):
    def test_offer_price_with_markers(self):
        from allotdata import sebi
        t = ("PRE-IPO PLACEMENT AT A PRICE OF ₹ 272.07 PER EQUITY SHARE\n"
             "OFFER OF 1,000 EQUITY SHARES AT A PRICE OF ₹ 272.00^ PER EQUITY SHARE INCLUDING A SECURITIES "
             "PREMIUM OF ₹ 271.00 PER EQUITY SHARE (THE “OFFER PRICE”)\nTHE OFFER PRICE IS 272 TIMES THE FACE VALUE")
        self.assertEqual(sebi.parse_issue_price(t), 272.0)

    def test_encube_cover(self):
        from allotdata import sebi
        with open(os.path.join(FIX, "sebi_prospectus_encube_cover_2026-12-07.txt"), encoding="utf-8") as f:
            self.assertEqual(sebi.parse_issue_price(f.read()), 657.0)

    def test_tidy_point_keeps_two_sentences_and_drops_sources(self):
        from allotdata import checks
        p = checks.tidy_point({"title": "STRONG BRAND IN FANS", "detail":
            "We sell through 20,000 outlets (Source: CRISIL Report). Mr. Rao leads R&D. Our in- house team designs motors. Fourth sentence."})
        self.assertEqual(p["title"], "Strong brand in fans")
        self.assertNotIn("Source", p["detail"])
        self.assertIn("Mr. Rao", p["detail"])
        self.assertNotIn("in-house", p["detail"])       # third sentence dropped
        self.assertLessEqual(len(p["detail"]), 220)

    def test_period_order_by_label(self):
        from allotdata import checks
        self.assertLess(checks.period_key({"label": "FY24"}), checks.period_key({"label": "FY25"}))
        self.assertLess(checks.period_key({"label": "FY25"}), checks.period_key({"label": "H1 FY26"}))

    def test_financials_none_found_and_broken(self):
        from allotdata import checks
        self.assertEqual(checks.check_financials({"periods": []}), "none found")
        bad = {"periods": [{"label": "FY25", "end": "2025-03-31", "assets": 800, "netWorth": 900, "revenue": 10, "pat": 1},
                           {"label": "FY26", "end": "2026-03-31", "assets": 900, "netWorth": 400, "revenue": 12, "pat": 1}]}
        self.assertIn("net worth above total assets", checks.check_financials(bad))

    def test_quota_record_date(self):
        from allotdata import quota
        q = quota.parse(["SHAREHOLDERS’ RESERVATION PORTION ... eligible shareholders of Parent Industries Limited "
                         "as on the date of the Red Herring Prospectus ... Dated: January 5, 2027"])
        self.assertEqual(q and q.get("recordDate"), "2027-01-05")


class RegistrarCoverTest(unittest.TestCase):
    """Real cover blocks (Dec 2026 RHPs) where header cells pushed the name down: must not fall back to a lead manager."""
    ENCUBE = ("E-mail: encube.ipo@kotak.com \nREGISTRAR TO THE OFFER \nNAME AND LOGO OF THE \nREGISTRAR \nCONTACT PERSON \n"
              "TELEPHONE AND E-MAIL \nMUFG Intime India Private \nLimited (Formerly Link Intime \nIndia Private Limited) \n"
              "Shanti Gopalkrishnan \n \nTelephone: +91 810 811 4949 \nBID/ OFFER PROGRAMME \n")
    FOODLINK = ("il: foodlink.ipo@jmfl.com \nREGISTRAR TO THE OFFER \nLogo of the Registrar \nName of Registrar \nContact Person \n"
                "Email and Telephone \nMUFG Intime India Private Limited \n(Formerly Link Intime India Private \nLimited) \n"
                "Shanti Gopalkrishanan \nBID/ OFFER PROGRAMME \n")

    def test_known_registrar_after_header_cells(self):
        from allotdata.rhp import parse_registrar
        self.assertEqual(parse_registrar(self.ENCUBE, ["JM Financial Limited", "Kotak Mahindra Capital Company Limited"]),
                         ("MUFG Intime India Private Limited", "MUFG"))
        self.assertEqual(parse_registrar(self.FOODLINK, ["Equirus Capital Private Limited"]), ("MUFG Intime India Private Limited", "MUFG"))

    def test_a_lead_manager_is_never_the_registrar(self):
        from allotdata.rhp import parse_registrar
        txt = "REGISTRAR TO THE OFFER \nEquirus Capital Private Limited \nBID/ OFFER PROGRAMME"
        self.assertEqual(parse_registrar(txt, ["Equirus Capital Private Limited"]), (None, None))
        self.assertEqual(parse_registrar("REGISTRAR TO THE ISSUE\nAcme Registry Services Private Limited\nBID/ ISSUE"),
                         ("Acme Registry Services Private Limited", "OTHER"))
