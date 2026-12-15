"""Pre-IPO deals on real RHPs (tables extracted with PyMuPDF on 15 Dec 2026, names blanked): seven issues of Oct-Dec 2026."""
import json
import os
import unittest

from allotdata import preipo
from allotdata.store import Invalid, validate

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "fixtures", "rhp_preipo_2026q4.json"), encoding="utf-8") as f:
    RHP = json.load(f)


def read(slug):
    r = RHP[slug]
    return preipo.build(r["tables"], r["changed"], r["rhpDate"], r["summary"])


def deals(slug, kind=None):
    return [(d["date"], d["price"], d["page"]) for d in read(slug)["deals"] if kind in (None, d["type"])]


class RealRhps(unittest.TestCase):
    def test_social_worth_last_five_secondary(self):
        r = read("social-worth-technologies")
        self.assertEqual(deals("social-worth-technologies"), [
            ("2026-09-21", 230.0, 183), ("2026-09-23", 230.0, 183), ("2026-09-29", 230.0, 183), ("2026-11-26", 230.0, 183)])
        self.assertTrue(all(d["type"] == "secondary" for d in r["deals"]))
        self.assertEqual((r["waca"], r["wacaPage"]), ({"secondary": 230.0}, 184))

    def test_svatantra_rights_issue_and_transfer(self):
        r = read("svatantra-microfin")
        self.assertEqual([(d["date"], d["price"], d["type"], d["nature"]) for d in r["deals"]], [
            ("2026-03-31", 52.5, "primary", "Rights issue"), ("2026-08-12", 68.6, "secondary", None)])
        self.assertEqual(r["waca"], {"primary": 52.5, "secondary": 68.6})

    def test_crystal_placement_conversion_and_promoter_cost(self):
        self.assertEqual(deals("crystal-crop-protection", "primary"), [
            ("2026-10-22", 240.99, 200), ("2026-10-26", 272.07, 200), ("2026-10-27", 272.07, 202)])
        # the RHP states the promoters' average cost as on its own date
        self.assertEqual(deals("crystal-crop-protection", "promoter"), [("2026-11-12", 23.51, 153), ("2026-11-12", 55.26, 153)])

    def test_price_worked_out_from_total_cost_only_when_it_equals_the_stated_waca(self):
        self.assertEqual(deals("appl-containers"), [("2025-07-24", 431.4, 162)])
        r = dict(RHP["appl-containers"], tables=[t for t in RHP["appl-containers"]["tables"] if not preipo.read_waca(t[1])])
        self.assertIsNone(preipo.build(r["tables"], r["changed"], r["rhpDate"]))

    def test_prices_before_a_bonus_issue_are_left_out(self):
        # Matangi: private placements at 475-500, then bonus issues up to 8 May 2026: not comparable with the price band.
        r = read("matangi-rubber")
        self.assertEqual((r["deals"], r["dropped"], r["waca"]), ([], 4, {"primary": 288.79}))
        # Bombay Coated: the bonus (July-Aug 2025) came before the placement, so the placement is comparable.
        self.assertEqual(deals("bombay-coated-and-special-steels"), [("2025-10-28", 88.0, 143)])
        # Foodlink: placements after the last share change only.
        self.assertTrue(all(d > "2025-04-17" and p == 363.0 for d, p, _ in deals("foodlink-f-b-holdings-india")))


class Rules(unittest.TestCase):
    HEAD = ["Date of allotment", "Number of Equity Shares", "Issue price per Equity Share (₹)", "Nature of allotment", "Total consideration (₹ in lakhs)"]

    def test_a_row_must_prove_its_price(self):
        good = ["May 2, 2026", "1,00,000", "150", "Private Placement", "150.00"]
        bad = ["May 3, 2026", "1,00,000", "150", "Private Placement", "99.00"]
        r = preipo.build([(9, [self.HEAD, good, bad])])
        self.assertEqual(([d["date"] for d in r["deals"]], r["dropped"]), (["2026-05-02"], 1))

    def test_bonus_gifts_and_nil_prices_are_not_deals(self):
        rows = [self.HEAD, ["May 2, 2026", "1,00,000", "Nil", "Bonus Issue", "Nil"], ["May 3, 2026", "10", "-", "Gift", "NA"]]
        self.assertIsNone(preipo.build([(9, rows)]))

    def test_dates(self):
        for raw, iso in (("July 24, 2025", "2025-07-24"), ("Februar y 24, 2026", "2026-02-24"), ("02.07.2025", "2025-07-02"),
                         ("February 27, 2026*", "2026-02-27"), ("Total", None), ("2,273,747", None)):
            self.assertEqual(preipo.parse_date(raw), iso)

    def test_last_share_change_ignores_certificate_dates(self):
        pages = ["CAPITAL STRUCTURE\nMay 26, 2025 Bonus issue in the ratio of 6 equity shares for every one held",
                 "certificate dated November 19, 2026 (UDIN: 1). ^ pursuant to issue of bonus shares", "OBJECTS OF THE OFFER\n"]
        self.assertEqual(preipo.last_share_change(pages), "2025-05-26")

    def test_store_keeps_only_clean_deals(self):
        rec = {"name": "Acme Ltd", "preIpo": {"deals": [{"date": "2026-05-02", "price": 150, "type": "primary", "nature": "Private Placement", "page": 9}],
                                               "waca": {"primary": 150}, "wacaPage": 9}}
        self.assertEqual(validate(rec)["preIpo"]["deals"][0]["price"], 150)
        self.assertIsNone(validate({"name": "Acme Ltd", "preIpo": {"deals": [], "waca": None}})["preIpo"])
        rec["preIpo"]["deals"][0]["type"] = "grey market"
        with self.assertRaises(Invalid):
            validate(rec)


if __name__ == "__main__":
    unittest.main()
