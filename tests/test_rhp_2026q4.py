"""RHP layouts that the parser could not read before 13 Dec 2026 (each opened a needs-review issue).
Fixture: selected page texts of public SEBI RHPs/Prospectuses (Oct-Dec 2026); the other pages are blank."""
import json
import os
import unittest

from allotdata import checks, rhp

HERE = os.path.dirname(__file__)


def pages(slug):
    with open(os.path.join(HERE, "fixtures", "rhp_2026_q4_pages.json"), encoding="utf-8") as f:
        d = json.load(f)[slug]
    out = [""] * d["n"]
    for k, t in d["pages"].items():
        out[int(k)] = t
    return out


class Financials(unittest.TestCase):
    def fin(self, slug):
        r = rhp.extract_pages(pages(slug))
        self.assertIsNone(checks.check_financials(r["financials"]), slug)
        return {p["label"]: p for p in r["financials"]["periods"]}

    def test_numeric_dates_and_ampersand_heading(self):
        # "RESTATED CONSOLIDATED STATEMENT OF PROFIT & LOSS", columns "30-06-2026", "31-03-2026", ₹ lakhs
        p = self.fin("matangi-rubber")
        self.assertEqual(list(p)[:2], ["Q1 FY27", "FY26"])
        self.assertEqual(p["FY26"]["revenue"], 129.76)
        self.assertEqual(p["Q1 FY27"]["pat"], 6.42)

    def test_label_split_over_three_lines(self):
        # "Revenue | from | operations"; "SUMMARY RESTATED STATEMENT OF PROFIT AND LOSS"
        p = self.fin("mahanadi-coalfields")
        self.assertEqual(p["FY26"]["revenue"], 30549.59)

    def test_income_in_heading_does_not_cut_the_header(self):
        # "... statements of profit and loss (including other comprehensive income)" above the dates
        p = self.fin("paras-healthcare")
        self.assertEqual(list(p), ["Q1 FY27", "Q1 FY26", "FY26", "FY25", "FY24"])
        self.assertEqual(p["FY26"]["revenue"], 1605.95)

    def test_bare_fiscal_years_after_dates(self):
        # "Three months periods ended | Fiscal | June 30, 2026 | June 30, 2025 | 2026 | 2025 | 2024"
        p = self.fin("jio-platforms")
        self.assertEqual(list(p), ["Q1 FY27", "Q1 FY26", "FY26", "FY25", "FY24"])
        self.assertEqual(p["FY26"]["revenue"], 146885.3)


class Objects(unittest.TestCase):
    def test_schedule_heading_and_numbered_rows(self):
        o = rhp.parse_objects(pages("gujarat-victory-forgings"))
        self.assertEqual([x["amountCr"] for x in o], [32.92, 40.0, 15.27])

    def test_nil_cells_total_row_and_sub_rows(self):
        o = rhp.parse_objects(pages("paras-healthcare"))
        self.assertEqual(o[0]["amountCr"], 320.9)
        self.assertTrue(all(not x["text"].startswith("Nil") for x in o))
        self.assertFalse(any("Net Proceeds" == x["text"] for x in o))
        i = rhp.parse_objects(pages("integris-medtech"))
        self.assertEqual([x["amountCr"] for x in i], [509.85, 26.91])   # a./b. split row 1: not counted twice

    def test_pure_offer_for_sale_has_no_objects(self):
        present, absent = rhp.sections_in(pages("encube-ethicals"))
        self.assertIn("objects", absent)
        self.assertNotIn("objects", present)


class Issue(unittest.TestCase):
    def test_details_table(self):
        self.assertEqual(rhp.parse_issue("\n".join(pages("encube-ethicals")[:4])), {"freshCr": 0.0, "ofsCr": 2830.0, "totalCr": 2830.0})
        self.assertEqual(rhp.parse_issue("\n".join(pages("mahanadi-coalfields")[:4]))["ofsCr"], 8981.12)
        self.assertEqual(rhp.parse_issue("\n".join(pages("jio-platforms")[:4])), {"freshCr": 30187.6, "ofsCr": 0.0, "totalCr": 30187.6})

    def test_unreadable_total_cell_falls_back_to_the_sum(self):
        self.assertEqual(rhp.parse_issue("\n".join(pages("paras-healthcare")[:4])), {"freshCr": 500.0, "ofsCr": 950.0, "totalCr": 1450.0})

    def test_offer_for_sale_with_parenthetical(self):
        i = rhp.parse_issue("\n".join(pages("integris-medtech")[:4]))
        self.assertEqual((i["freshCr"], i["ofsCr"]), (600.0, 512.6))


if __name__ == "__main__":
    unittest.main()


class ObjectsTables(unittest.TestCase):
    def obj(self, slug):
        return [(o["text"], o["amountCr"]) for o in rhp.parse_objects(pages(slug))]

    def test_header_words_left_out_of_the_first_row(self):
        # "Proceeds (in ₹ million) (%)" wraps above the first row
        o = self.obj("oravel-stays")
        self.assertTrue(o[0][0].startswith("Investment in our Subsidiary"), o[0])
        self.assertEqual(o[0][1], 2512.5)

    def test_placeholder_with_footnote_mark_is_not_text(self):
        # "General corporate purposes^ | [●]*"
        o = self.obj("social-worth-technologies")
        self.assertEqual(o[-1], ("General corporate purposes", None))
        self.assertFalse(any("[" in t for t, _ in o))

    def test_schedule_table_below_is_not_read_as_rows(self):
        # One object at [●], then "Proposed schedule of implementation and deployment of Net Proceeds"
        o = self.obj("veritas-finance")
        self.assertEqual(len(o), 1)
        self.assertTrue(o[0][0].startswith("Augmenting our capital base"))
        self.assertIsNone(o[0][1])

    def test_eight_column_header_starts_at_row_one(self):
        # Total cost / deployed / internal accruals / from Net Proceeds: amounts hidden, objects kept
        o = self.obj("sillverton-industries")
        self.assertEqual(len(o), 3)
        self.assertTrue(o[0][0].startswith("Funding capital expenditure"))
        self.assertEqual(o[-1][0], "General corporate purposes")
        self.assertTrue(all(a is None for _, a in o))
