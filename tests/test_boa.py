"""Basis of Allotment -> official application counts (real IKS BoA text, Dec 2024)."""
import os
import unittest

from allotdata import boa
from allotdata.store import _applications

HERE = os.path.dirname(os.path.abspath(__file__))


def fixture():
    with open(os.path.join(HERE, "fixtures", "boa_iks_2024-12.txt"), encoding="utf-8") as f:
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
