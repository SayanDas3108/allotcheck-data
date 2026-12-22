"""Lead managers and the company's contact block from RHP covers (owner, 22 Dec 2026: G2, G3)."""
import json
import os
import unittest

from allotdata import rhp

HERE = os.path.join(os.path.dirname(__file__), "fixtures")


def _read(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


class OravelCover(unittest.TestCase):
    """Oravel Stays' RHP of 5 Dec 2026, cover pages 1-4 as PyMuPDF reads them."""

    @classmethod
    def setUpClass(cls):
        cls.cover = _read("rhp_oravel_cover_2026-12-05.txt")

    def test_names_broken_over_two_lines_are_joined(self):
        self.assertEqual([
            "Axis Capital Limited",
            "Citigroup Global Markets India Private Limited",
            "Goldman Sachs (India) Securities Private Limited",
            "ICICI Securities Limited",
            "InCred Capital Financial Services Limited",
            "Intensive Fiscal Services Private Limited",
            "JM Financial Limited",
            "SBI Capital Markets Limited",
        ], rhp.parse_lead_managers(self.cover))

    def test_no_fragment_and_no_former_name(self):
        names = rhp.parse_lead_managers(self.cover)
        self.assertNotIn("Private Limited", names)
        self.assertFalse(any("formerly" in n or n.startswith("InCred Capital Financial Services Private") for n in names))

    def test_company_contact_is_oravels_own(self):
        """The registered office in Ahmedabad and investors@prismlife.com are Oravel Stays' own (page 3 of its RHP):
        PRISM is the company's brand, not another company."""
        c = rhp.parse_company_contact(self.cover)
        self.assertTrue(c["address"].startswith("Ground Floor-001, Mauryansh Elanza"))
        self.assertIn("Ahmedabad 380 015", c["address"])
        self.assertEqual("+91 79459 20571", c["phone"])
        self.assertEqual("investors@prismlife.com", c["email"])
        self.assertEqual("https://www.prismlife.com", c["website"])


class OtherCovers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blocks = json.loads(_read("rhp_lead_manager_blocks.json"))

    def parse(self, key):
        return rhp.parse_lead_managers("BOOK RUNNING LEAD MANAGERS" + self.blocks[key] + "REGISTRAR TO THE OFFER")

    def test_one_word_per_line(self):
        self.assertEqual(["Anand Rathi Advisors Limited", "Intensive Fiscal Services Private Limited"], self.parse("TMC TRANSFORMERS"))

    def test_three_lines(self):
        self.assertEqual(["JM Financial Limited", "Axis Capital Limited", "Kotak Mahindra Capital Company Limited"], self.parse("ENCUBE ETHICALS"))

    def test_former_name_is_not_a_second_lead_manager(self):
        self.assertEqual(["Equirus Capital Limited", "JM Financial Limited"], self.parse("FOODLINK"))

    def test_fragments_are_dropped(self):
        for frag in ("Private Limited", "Advisors Limited", "Securities Limited", "Company Limited", "Capital Company Limited",
                     "Brokers Private Limited"):
            self.assertIsNone(rhp._lm_name(frag), frag)
        self.assertEqual("Motilal Oswal Investment Advisors Limited", rhp._lm_name("Motilal Oswal Investment Advisors Limited"))


if __name__ == "__main__":
    unittest.main()
