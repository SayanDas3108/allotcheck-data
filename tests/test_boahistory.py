"""Final subscription of listed IPOs from their Basis of Allotment: MUFG's page, the company site, what is accepted."""
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from allotdata import boa, boahistory, company, mufg  # noqa: E402
from allotdata.http import Blocked  # noqa: E402

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
MATANGI = open(os.path.join(FIX, "boa_matangi_2026-12.txt"), encoding="utf-8").read()
ENCUBE = open(os.path.join(FIX, "boa_encube_2026-12.txt"), encoding="utf-8").read()
DAY = {"name": "Matangi Rubber Limited", "segment": "MAINBOARD", "listedOn": "2026-12-08", "closeDate": "2026-12-03", "issuePrice": 172}
ENC = {"name": "Encube Ethicals Limited", "segment": "MAINBOARD", "listedOn": "2026-12-10", "closeDate": "2026-12-07", "issuePrice": 657}
PAGE = ('<option value="99999">Other menu - IPO</option><select name="c" id="ddlCompany"><option value="0">----Select Company----</option>'
        '<option value="11977">Encube Ethicals Limited - IPO</option><option value="11981">Shreyas Fabtech Limited - SME IPO</option>'
        '<option value="11990">Some Bank Limited - NCD</option></select><option value="88888">X - IPO</option>')


class Client:
    def __init__(self, docs):
        self.docs, self.asked = docs, []

    def get(self, url, ttl=0, binary=False, cache=True):
        self.asked.append(url)
        v = self.docs.get(url)
        if isinstance(v, Exception):
            raise v
        if v is None:
            e = RuntimeError("404")
            e.response = SimpleNamespace(status_code=404)
            raise e
        return v


def run(docs, days, entries=None, state=None, ids=None, today="2026-12-16", site=None, found=(), **kw):
    entries, state, c = {} if entries is None else entries, {} if state is None else state, Client(docs)
    with mock.patch.object(company, "find_boa", side_effect=found if isinstance(found, Exception) else lambda *a, **k: list(found)) as f:
        added = boahistory.collect(c, days, entries, state, ids or {}, today, lambda pdf: [pdf], lambda d: site, lambda m: None,
                                   ocr=kw.pop("ocr", lambda pdf: None), **kw)
    return added, entries, state, c, f


class Mufg(unittest.TestCase):
    def test_only_ipos_of_the_pages_own_list(self):
        self.assertEqual({"11977": "Encube Ethicals Limited", "11981": "Shreyas Fabtech Limited"}, mufg.options(PAGE))
        self.assertEqual({}, mufg.options("<html>Access denied</html>"))

    def test_ids_stay_after_they_leave_the_page(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "ids.json")
            mufg.remember(p, mufg.options(PAGE), "2026-12-16")
            ids = mufg.remember(p, {"12001": "New Limited"}, "2026-12-20")
            self.assertEqual({"name": "Encube Ethicals Limited", "first": "2026-12-16"}, ids["11977"])
            self.assertEqual(ids, json.load(open(p, encoding="utf-8")))
            self.assertEqual(["https://in.mpms.mufg.com/Initial_Offer/PDF/11977/BasisOfAllotment.pdf"], mufg.documents(ids, "ENCUBE ETHICALS LTD"))
            self.assertEqual([], mufg.documents(ids, "Encube"), "no near match: another company's document must not be taken")


class History(unittest.TestCase):
    DOC = mufg.document("11977")
    IDS = {"11977": {"name": "Encube Ethicals Limited", "first": "2026-12-10"}}

    def test_registrars_document(self):
        added, entries, state, c, f = run({self.DOC: ENCUBE}, [ENC], ids=self.IDS, site="https://www.encubeethicals.com")
        self.assertEqual({"MUFG": 1, "company": 0}, added)
        e = entries["ENCUBEETHICALS"]
        self.assertEqual((237.84, 8.58, 44.38, 77.94), tuple(e["times"][k] for k in ("qib", "retail", "snii", "bnii")))
        self.assertEqual(("2026-12-10", "2026-12-07", self.DOC), (e["listedOn"], e["closeDate"], e["url"]))
        self.assertFalse(f.called, "the company site isn't searched when the registrar had it")
        self.assertEqual([], boahistory.missing([ENC], entries))

    def test_not_there_yet_is_asked_once_a_day_then_dropped(self):
        day = dict(ENC, listedOn="2026-11-20")
        _, _, state, c, _ = run({}, [day], ids=self.IDS)
        self.assertEqual([self.DOC], c.asked)
        self.assertEqual("2026-12-16", state["ENCUBEETHICALS"]["mufgOn"])
        for today, n in (("2026-12-16", 0), ("2026-12-17", 1), ("2027-02-01", 0)):
            self.assertEqual(n, len(run({}, [day], state=state, ids=self.IDS, today=today)[3].asked), today)

    def test_a_refusal_stops_the_registrar_for_the_run(self):
        ids = {**self.IDS, "11970": {"name": "Matangi Rubber Limited", "first": "2026-12-01"}}
        added, _, _, c, _ = run({self.DOC: Blocked("HTTP 403"), mufg.document("11970"): MATANGI}, [ENC, DAY], ids=ids)
        self.assertEqual([self.DOC], c.asked)
        self.assertEqual({"MUFG": 0, "company": 0}, added)

    def test_company_site(self):
        u = "https://matangirubber.com/boa.pdf"
        added, entries, state, _, _ = run({u: MATANGI}, [DAY], site="https://matangirubber.com", found=[u])
        self.assertEqual({"MUFG": 0, "company": 1}, added)
        self.assertEqual(165.53, entries["MATANGIRUBBER"]["times"]["qib"])
        self.assertTrue(entries["MATANGIRUBBER"]["ratios"])
        self.assertIsNone(state["MATANGIRUBBER"]["why"])

    def test_another_issues_document_is_refused(self):
        u = "https://matangirubber.com/boa.pdf"
        for doc, day, why in ((ENCUBE, DAY, "does not name"), (MATANGI, dict(DAY, issuePrice=283), "price"),
                              (MATANGI.replace("116.26", "161.26"), DAY, "add up"), ("", DAY, "scan")):
            added, entries, state, _, _ = run({u: doc}, [day], site="https://matangirubber.com", found=[u])
            self.assertEqual(({"MUFG": 0, "company": 0}, {}), (added, entries))
            self.assertIn(why, state["MATANGIRUBBER"]["why"])

    def test_sites_are_searched_a_few_times_only(self):
        state = {}
        for today, n in (("2026-12-16", 1), ("2026-12-17", 0), ("2027-01-15", 1), ("2027-02-14", 1), ("2027-06-01", 0)):
            self.assertEqual(n, run({}, [DAY], state=state, today=today, site="https://matangirubber.com")[4].call_count, today)
        self.assertEqual(1, run({}, [DAY, ENC], site="https://x.com", max_sites=1)[4].call_count)

    def test_a_refusing_site_is_noted(self):
        _, entries, state, _, _ = run({}, [DAY], site="https://matangirubber.com", found=Blocked("HTTP 403 from matangirubber.com"))
        self.assertIn("refused", state["MATANGIRUBBER"]["why"])
        self.assertEqual({}, entries)

    def test_the_document_a_company_links_on_its_cdn(self):
        cdn = "https://abc.cloudfront.net/uploads/BasisOfAllotment.pdf"
        off = ["https://nsearchives.nseindia.com/boa.pdf", "https://www.bseindia.com/boa.pdf", "https://abc.cloudfront.net/boa", cdn, cdn]
        self.assertEqual([cdn], boahistory.linked(off))

        def find(client, site, domain, log, elsewhere=None, render=None):
            elsewhere += off
            return []
        c, entries, state = Client({cdn: MATANGI}), {}, {}
        with mock.patch.object(company, "find_boa", side_effect=find):
            added = boahistory.collect(c, [DAY], entries, state, {}, "2026-12-16", lambda p: [p], lambda d: "https://matangirubber.com",
                                       lambda m: None, ocr=lambda p: None)
        self.assertEqual(([cdn], 1), (c.asked, added["company"]))
        self.assertEqual("Basis of Allotment (registrar to the issue), linked from the company's website", entries["MATANGIRUBBER"]["source"])

    def test_a_document_that_came_another_way(self):
        entries = {}
        self.assertIsNone(boahistory.add(entries, DAY, MATANGI, lambda p: [p], "BSE announcement"))
        self.assertEqual(165.53, entries["MATANGIRUBBER"]["times"]["qib"])
        self.assertGreater(entries["MATANGIRUBBER"]["applications"]["Retail"], 0)
        self.assertIn("price", boahistory.add({}, dict(DAY, issuePrice=283), MATANGI, lambda p: [p], "x"))

    def test_domain(self):
        self.assertEqual("example.co.in", company.domain_of("https://www.Example.co.in/ipo"))
        self.assertEqual("example.com", company.domain_of("www.example.com"))


class Checks(unittest.TestCase):
    def test_price(self):
        self.assertTrue(boa.price_matches(ENCUBE, 657))
        self.assertFalse(boa.price_matches(ENCUBE, 57))
        self.assertTrue(boa.price_matches("at a price of 2419 per Equity Share", 419, scanned=True))
        self.assertFalse(boa.price_matches("at a price of 2419 per Equity Share", 419))

    def test_three_applications_or_a_footnote(self):
        """BMW Ventures' advert: "Qualified Institutional Bidders 3 7,07,133 2,34,000 3.02"; others print "Bidders 1 (...)"."""
        head = "details of the applications received in the Issue (before technical rejections) are:\n"
        tail = "\nTotal\n15\n9,00,000\n4,00,000\n2.25\n"
        for first, want in (("3 \n7,07,133 \n2,34,000 \n3.02", (3, 707133, 234000)), ("1 \n12\n7,07,133 \n2,34,000 \n3.02", (12, 707133, 234000))):
            row = boa.parse_received(head + "A. Qualified Institutional Bidders \n" + first + tail)[0]
            self.assertEqual(want, (row["applied"], row["sharesApplied"], row["reserved"]))

    def test_headline_must_fit_the_table(self):
        self.assertIsNotNone(boa.subscription(MATANGI))
        self.assertIsNone(boa.subscription(MATANGI.replace("216.06", "2160.6")))


if __name__ == "__main__":
    unittest.main()
