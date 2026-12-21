"""The investor rules are read from the official documents, never typed (allotdata/rules.py)."""
import json
import os
import sys
import unittest
from datetime import date

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from allotdata import rules  # noqa: E402
from allotdata.store import Invalid, validate_rules  # noqa: E402

# Sentences as printed in the documents (read 21 Dec 2026), with their line breaks, hyphens and footnote marks.
FAQ = ["i. Retail individual Investor (RIIs): “Retail individual investor” means an investor who applies or bids for\nsecurities for a value of not more than Rs. 2,00,000. ii.",
       "“Cut‐off” option is available for only retail individual investors i.e.",
       "Only one application can be made from a bank account in a Public Issue. The limit for an IPO application made by individual investors through UPI is Rs. 5 Lakhs. However",
       "Applications made by retail investors using third party UPI id or by any category of investors using a third party bank account will not be considered valid for allotment",
       "Transaction will be declined in case the account has insufficient funds. The application shall be treated as invalid and not eligible. "
       "requests pending in your app can be acted upon before 05:00 pm on T working day i.e. closure of the issue day (T: Issue Closure Day)",
       "can be given to investors only in demat mode hence it is mandatory to have demat account."]
ICDR = ["94[(3A) (a) one third of the portion available to non-institutional investors shall be reserved for applicants with application size of more than two lakh rupees and up to ten lakh rupees;",
        "(2) The minimum application size shall be 489[two lots] per application490[:] 491[Provided that the minimum application size shall be above ₹2 lakhs.] (3)"]
GID = ["Bids bearing the same PAN may be treated as multiple Bids by a Bidder and may be rejected."]
BILL = ["BILL No. 3 OF 2026 THE FINANCE BILL, 2026 (AS INTRODUCED IN LOK SABHA)",
        "(viii) on income by way of short-term capital gains referred to in section 196 of the said Act 20%; (x) on income by way of long-term capital gains\n"
        "referred to in section 198 of the said Act exceeding ₹ 125000 12.5%; called the “Health and Education Cess on income-tax”, calculated at the rate of four per cent. of",
        "called the “Health and Education Cess on income-tax”, calculated at the rate of 4% of such"]
MEMO = ["For all listed securities, the holding period is proposed to be 12 months and for all other assets, it shall be 24 months."]
PAGES = {rules.DOCS[k]["url"]: v for k, v in (("faq", FAQ), ("icdr", ICDR), ("gid", GID), ("bill", BILL), ("memo", MEMO))}
DAY = date(2026, 12, 21)


def read(pages=PAGES, old=None, today=DAY):
    def get(u):
        if u not in pages:
            raise OSError("no answer")
        return pages[u]
    return rules.read(get, lambda p: p, old, today)


class Rules(unittest.TestCase):
    def test_every_value_comes_from_its_sentence(self):
        st, notes, bad = read()
        r = st["rules"]
        self.assertEqual(([], []), (notes, bad))
        self.assertEqual(set(rules.RULES), set(r))
        self.assertEqual({"retailMaxInr": 200000, "smeMinLots": 2, "upiMaxInr": 500000, "niiSplitInr": 1000000, "stcgRatePct": 20,
                          "ltcgRatePct": 12.5, "ltcgExemptInr": 125000, "ltcgHoldMonths": 12, "cessPct": 4},
                         {k: x["value"] for k, x in r.items() if x["value"] is not None})
        self.assertIn("before 5:00 pm on", r["mandateBy"]["text"])
        self.assertIn("at least 2 lots, and above ₹2,00,000", r["smeMinLots"]["text"])
        self.assertEqual((2, "Finance Bill, 2026 (Union Budget, Government of India)"), (r["cessPct"]["page"], r["cessPct"]["source"]))
        self.assertEqual("2026-12-21", validate_rules({"schema": 1, "rules": r})["verified"])

    def test_no_number_is_typed_in_the_wording(self):
        for k, (_, _, _, wording, _) in rules.RULES.items():
            self.assertNotRegex(wording, r"\d", k)

    def test_the_document_decides(self):
        """A new limit in the document is the new value; two different ones, or none, are no value."""
        faq = rules.DOCS["faq"]["url"]
        old = read()[0]
        new = {**PAGES, faq: [p.replace("Rs. 5 Lakhs", "Rs. 10 Lakhs") for p in FAQ]}
        st, notes, bad = read(new, old)
        self.assertEqual(1000000, st["rules"]["upiMaxInr"]["value"])
        self.assertEqual((["upiMaxInr: 500000 -> 1000000"], []), (notes, bad))
        for pages in (FAQ + [FAQ[2].replace("Rs. 5 Lakhs", "Rs. 6 Lakhs")], [p.replace("through UPI is", "is") for p in FAQ]):
            st, _, bad = read({**PAGES, faq: pages}, old)
            self.assertNotIn("upiMaxInr", st["rules"])
            self.assertEqual(1, len(bad))

    def test_an_unread_document_keeps_its_values_for_a_while(self):
        old = read()[0]
        less = {u: p for u, p in PAGES.items() if "indiabudget" not in u}
        st, notes, bad = read(less, old, date(2027, 1, 10))
        self.assertEqual((20, "2026-12-21"), (st["rules"]["stcgRatePct"]["value"], st["rules"]["stcgRatePct"]["read"]))
        self.assertEqual((2, []), (len(notes), bad))
        self.assertTrue(read(less, old, date(2027, 3, 1))[2])            # too long: somebody must look
        self.assertTrue(read(less, None)[2])                              # never read: nothing shown
        self.assertNotIn("stcgRatePct", read(less, None)[0]["rules"])

    def test_a_new_budget_counts_from_april(self):
        bill = rules.DOCS["bill"]["url"]
        new = {**PAGES, bill: [p.replace("2026", "2027").replace("196 of the said Act 20%", "196 of the said Act 25%") for p in BILL]}
        old = read()[0]
        self.assertEqual(20, read(new, old, date(2027, 2, 2))[0]["rules"]["stcgRatePct"]["value"])
        self.assertEqual(25, read(new, old, date(2027, 4, 1))[0]["rules"]["stcgRatePct"]["value"])

    def test_a_typed_rule_is_refused(self):
        r = read()[0]["rules"]["upiMaxInr"]
        for miss in ("page", "quote", "read"):
            with self.assertRaises(Invalid):
                validate_rules({"schema": 1, "rules": {"upiMaxInr": {k: v for k, v in r.items() if k != miss}}})
        with open(os.path.join(HERE, "rules", "rules.json"), encoding="utf-8") as f:
            self.assertEqual({"schema", "note", "features"}, set(json.load(f)))      # switches only


if __name__ == "__main__":
    unittest.main()
