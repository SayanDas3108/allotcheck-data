"""Recently listed IPOs (owner, 22 Dec 2026, G1): exchanges from the RHP cover, the issue price from the registrar's Basis
of Allotment while SEBI hasn't listed the final Prospectus, and BSE's scrip code from the listing day's bhavcopy."""
import os
import unittest

from allotdata import boa, rhp
from allotdata.store import Invalid, validate

HERE = os.path.join(os.path.dirname(__file__), "fixtures")


def _read(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


class Exchanges(unittest.TestCase):
    def test_oravel_cover(self):
        self.assertEqual(["BSE", "NSE"], rhp.parse_exchanges(_read("rhp_oravel_cover_2026-12-05.txt")))

    def test_sme_platforms(self):
        self.assertEqual(["NSE"], rhp.parse_exchanges("The Equity Shares are proposed to be listed on the EMERGE Platform of National Stock Exchange of India Limited. "))
        self.assertEqual(["BSE"], rhp.parse_exchanges("The Equity Shares offered are proposed to be listed on the SME Platform of BSE Limited (\u201cBSE SME\u201d). "))

    def test_definition_after_the_sentence(self):
        cover = ("proposed to be listed on the Stock Exchanges. Stock Exchanges means BSE Limited and National Stock Exchange of India "
                 "Limited. ")
        self.assertEqual(["BSE", "NSE"], rhp.parse_exchanges(cover))

    def test_nothing_said(self):
        self.assertEqual([], rhp.parse_exchanges("RED HERRING PROSPECTUS Dated December 5, 2026"))


class IssuePriceFromBasisOfAllotment(unittest.TestCase):
    def test_oravel(self):
        text = _read("boa_oravel_2026-12-17_page1.txt")
        self.assertEqual(13.0, boa.issue_price(text))
        self.assertTrue(boa.price_matches(text, 13.0))

    def test_anchor_and_employee_prices_are_not_the_issue_price(self):
        self.assertIsNone(boa.issue_price("ANCHOR INVESTOR ISSUE PRICE: \u20b9500 PER EQUITY SHARE"))
        self.assertEqual(525.0, boa.issue_price("ANCHOR INVESTOR ISSUE PRICE: \u20b9525 PER EQUITY SHARE ISSUE PRICE: \u20b9525 PER EQUITY SHARE"))

    def test_two_different_prices_is_unsure(self):
        self.assertIsNone(boa.issue_price("ISSUE PRICE: \u20b9100 PER EQUITY SHARE ... OFFER PRICE: \u20b9120 PER EQUITY SHARE"))

    def test_for_cash_at_a_price(self):
        self.assertEqual(72.0, boa.issue_price("FOR CASH AT A PRICE OF \u20b972* PER EQUITY SHARE (INCLUDING A SHARE PREMIUM)"))


class ScripCode(unittest.TestCase):
    base = {"name": "Oravel Stays Limited", "rhpUrl": "https://www.sebi.gov.in/x.pdf"}

    def test_published_with_its_bhavcopy_source(self):
        rec = validate({**self.base, "issuePrice": 13, "issuePriceUrl": "https://in.mpms.mufg.com/Initial_Offer/PDF/11985/BasisOfAllotment.pdf",
                        "listing": {"scripCode": "544700", "symbol": "PRISMOYO", "listedOn": "2026-12-18",
                                    "source": "https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_20261218_F_0000.CSV"}})
        self.assertEqual("544700", rec["listing"]["scripCode"])
        self.assertEqual(13, rec["issuePrice"])

    def test_bad_codes_and_sources_are_refused(self):
        with self.assertRaises(Invalid):
            validate({**self.base, "listing": {"scripCode": "PRISM", "source": "https://www.bseindia.com/x.csv"}})
        with self.assertRaises(Invalid):
            validate({**self.base, "listing": {"scripCode": "544700", "source": "https://example.com/x.csv"}})
        with self.assertRaises(Invalid):
            validate({**self.base, "issuePrice": 13, "issuePriceUrl": "https://example.com/boa.pdf"})


if __name__ == "__main__":
    unittest.main()
