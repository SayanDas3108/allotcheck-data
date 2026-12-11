"""Basis of Allotment -> official application counts (real IKS BoA text, Dec 2024)."""
import os
import unittest

from allotdata import boa
from allotdata.store import _applications

HERE = os.path.dirname(os.path.abspath(__file__))


def fixture(name="boa_iks_2024-12.txt"):
    with open(os.path.join(HERE, "fixtures", name), encoding="utf-8") as f:
        return f.read()


class BoaTest(unittest.TestCase):
    def test_received_per_category_before_rejections(self):
        rows = {r["category"]: r for r in boa.parse(fixture())}
        self.assertEqual(rows["Retail"]["applied"], 21_36_888)
        self.assertEqual(rows["sNII"]["applied"], 1_17_358)
        self.assertEqual(rows["bNII"]["applied"], 58_961)
        self.assertEqual(rows["Employee"]["applied"], 5_948)
        self.assertEqual(rows["QIB"]["applied"], 184)
        self.assertEqual(rows["Total"]["applied"], 23_19_339)

    def test_valid_only_where_the_table_is_clean(self):
        rows = {r["category"]: r for r in boa.parse(fixture())}
        self.assertEqual(rows["Retail"]["valid"], 20_74_983)
        self.assertEqual(rows["sNII"]["valid"], 1_15_367)
        self.assertNotIn("valid", rows["bNII"])       # its TOTAL sits after the bid-price table: not trusted

    def test_minimum_application_ratio_from_complete_tables(self):
        rows = {r["category"]: r for r in boa.parse(fixture())}
        self.assertEqual(rows["Retail"]["ratio"], "6 : 73")
        self.assertEqual(rows["sNII"]["ratio"], "17 : 322")

    def test_matangi_layout_technical_rejections_anchor_row_title_case_total(self):
        rows = {r["category"]: r for r in boa.parse(fixture("boa_matangi_2026-12.txt"))}
        self.assertEqual(rows["Retail"], {"category": "Retail", "applied": 28_62_967, "valid": 27_71_156, "ratio": "3 : 284", "reserved": 25_46_946})
        self.assertEqual(rows["sNII"]["applied"], 1_12_619)
        self.assertEqual(rows["bNII"]["applied"], 74_044)            # "More than `10 lakhs" is not a count
        self.assertEqual(rows["QIB"]["applied"], 108)
        self.assertEqual(rows["Total"]["applied"], 30_49_743)        # includes the 5 anchor applications
        self.assertNotIn("Anchor", rows)
        self.assertNotIn("ratio", rows["sNII"])                       # "on sample basis" table, no total row

    def test_rows_pass_the_store_validation(self):
        out = _applications({"source": "Basis of Allotment (registrar to the issue), BSE notice",
                             "url": "https://www.bseindia.com/xml-data/corpfiling/AttachLive/x.pdf", "rows": boa.parse(fixture())})
        self.assertEqual(len(out["rows"]), 6)

    def test_a_table_that_does_not_add_up_publishes_nothing(self):
        broken = fixture().replace("21,36,888", "21,36,889", 1)
        self.assertIsNone(boa.parse(broken))

    def test_no_table_no_counts(self):
        self.assertIsNone(boa.parse("BASIS OF ALLOTMENT\\nThe issue was subscribed 3 times."))


if __name__ == "__main__":
    unittest.main()


class BoaLotAndReservedTest(unittest.TestCase):
    def test_minimum_bid_and_reserved_shares(self):
        for name, lot, retail in (("boa_iks_2024-12.txt", 11, 18_73_050), ("boa_matangi_2026-12.txt", 87, 25_46_946),
                                  ("boa_integris_2026-12.txt", 31, 23_52_225)):
            t = fixture(name)
            self.assertEqual(boa.minimum_bid(t), lot, name)
            self.assertEqual({r["category"]: r for r in boa.parse(t)}["Retail"]["reserved"], retail, name)

    def test_matangi_winners_match_the_published_successful_applicants(self):
        # 25,46,946 retail shares ÷ 87-share minimum bid = 29,275 = "to 29275 successful applicants" in the same notice
        t = fixture("boa_matangi_2026-12.txt")
        retail = {r["category"]: r for r in boa.parse(t)}["Retail"]
        self.assertEqual(retail["reserved"] // boa.minimum_bid(t), 29275)
        self.assertIn("29275 successful applicants", " ".join(t.split()))
