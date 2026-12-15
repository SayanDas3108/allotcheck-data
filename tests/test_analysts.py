"""Analyst views: SEBI-registered sources only, real pages (cut down), no report text."""
import os
import unittest

from allotdata import analysts
from allotdata.store import Invalid, _analysts

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def fx(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


class FakeClient:
    """Serves the saved pages; anything else doesn't exist."""

    def __init__(self, pages, refuse=()):
        self.pages, self.refuse, self.asked = pages, refuse, []

    def get(self, url, ttl=0):
        self.asked.append(url)
        if any(r in url for r in self.refuse):
            raise PermissionError("HTTP 403")
        if url not in self.pages:
            raise ValueError("404 " + url)
        return self.pages[url]

    def find(self, url, ttl=0):
        self.asked.append(url)
        return self.pages.get(url)


KC = "https://kcsecurities.com/ipo-report/"
SU = "https://www.sushilfinance.com/blogs/IPO-Note/"
PAGES = {
    analysts.SOURCES["canara"]["list"]: fx("analyst_canara_2026-12-15.html"),
    analysts.SOURCES["kc"]["list"]: fx("analyst_kc_sitemap_2026-12-15.xml"),
    KC + "atomberg-technologies-ipo/": fx("analyst_kc_atomberg_2026-12-15.html"),
    KC + "lalbaba-engineering-ipo/": fx("analyst_kc_lalbaba_2026-12-15.html"),
    SU + "Atomberg-Technologies-Limited-IPO": fx("analyst_sushil_atomberg_2026-12-15.html"),
    SU + "Lalbaba-Engineering-Limited-IPO": fx("analyst_sushil_lalbaba_2026-12-15.html"),
}
RECORDS = [
    {"name": "Atomberg Technologies Limited", "openDate": "2026-12-11", "closeDate": "2026-12-15"},
    {"name": "ORAVEL STAYS LIMITED", "openDate": "2026-12-11", "closeDate": "2026-12-15"},
    {"name": "Lalbaba Engineering Limited", "openDate": "2026-12-10", "closeDate": "2026-12-14"},
    {"name": "No Dates Yet Limited"},
]


class Verdicts(unittest.TestCase):
    def test_words(self):
        for words, want in {
            "SUBSCRIBE": "SUBSCRIBE", "Subscribe for Long-Term Investors": "LONG_TERM", "Subscribe with Long Term Horizon": "LONG_TERM",
            "SUBSCRIBE FOR MEDIUM TO LONG TERM": "LONG_TERM", "CAUTIOUS": "NEUTRAL", "Neutral": "NEUTRAL", "Avoid": "AVOID",
            "Do not subscribe": "AVOID", "Subscribe for listing gains": "SUBSCRIBE", "Not Rated": None, "": None, "Good company": None,
        }.items():
            self.assertEqual(want, analysts.verdict(words), words)


class Sources(unittest.TestCase):
    def test_canara_table(self):
        rows = analysts.parse_canara(fx("analyst_canara_2026-12-15.html"))
        self.assertGreaterEqual(len(rows), 9)
        name, v = rows[0]
        self.assertEqual("ATOMBERG TECHNOLOGIES LTD", name)
        self.assertEqual({"source": "canara", "name": "Canara Bank Securities", "raNo": "INH000001253", "verdict": "SUBSCRIBE",
                          "original": "SUBSCRIBE", "date": "2026-12-11", "url": "https://www.canmoney.in/Reports/RR1112202655d7e.pdf"}, v)

    def test_kc_page(self):
        name, v = analysts.parse_kc(fx("analyst_kc_lalbaba_2026-12-15.html"), KC + "lalbaba-engineering-ipo/")
        self.assertEqual("Lalbaba Engineering Limited", name)
        self.assertEqual(("LONG_TERM", "Subscribe with Long Term Horizon", "2026-12-09"), (v["verdict"], v["original"], v["date"]))

    def test_sushil_page(self):
        name, v = analysts.parse_sushil(fx("analyst_sushil_atomberg_2026-12-15.html"), SU + "x")
        self.assertEqual("Atomberg Technologies Limited", name)
        self.assertEqual(("NEUTRAL", "CAUTIOUS", "2026-12-10"), (v["verdict"], v["original"], v["date"]))
        self.assertEqual(SU + "Oravel-Stays-Limited-IPO", analysts.sushil_url("ORAVEL STAYS LIMITED"))

    def test_page_without_the_registered_number_is_ignored(self):
        self.assertEqual([], analysts.parse_canara(fx("analyst_canara_2026-12-15.html").replace("INH000001253", "INH000009999")))
        self.assertIsNone(analysts.parse_kc(fx("analyst_kc_atomberg_2026-12-15.html").replace("INH000001428", ""), KC))
        self.assertIsNone(analysts.parse_sushil(fx("analyst_sushil_atomberg_2026-12-15.html").replace("INH000000867", ""), SU))


class Collect(unittest.TestCase):
    def run_it(self, today="2026-12-15", refuse=()):
        logs = []
        c = FakeClient(PAGES, refuse)
        return (*analysts.collect(c, RECORDS, today, logs.append, blocked=PermissionError), c, logs)

    def test_open_issues_only(self):
        found, read, notes, _, _ = self.run_it()
        self.assertEqual({"canara", "kc", "sushil"}, read)
        self.assertEqual({"ATOMBERGTECHNOLOGIES", "ORAVELSTAYS"}, set(found))   # Lalbaba closed on the 14th
        self.assertEqual(["SUBSCRIBE", "LONG_TERM", "NEUTRAL"], [v["verdict"] for v in found["ATOMBERGTECHNOLOGIES"]])
        self.assertEqual([], notes)

    def test_a_refusal_stops_that_source_only_and_keeps_what_it_had(self):
        found, read, notes, c, logs = self.run_it(refuse=("canmoney",))
        self.assertEqual({"kc", "sushil"}, read)
        self.assertEqual(1, sum("canmoney" in u for u in c.asked), "asked once, never retried")
        self.assertEqual(["canara refused"], notes)
        old = [{"source": "canara", "name": "Canara Bank Securities", "date": "2026-12-11"}, {"source": "kc", "name": "old", "date": "2026-12-01"}]
        merged = analysts.merge(old, found["ATOMBERGTECHNOLOGIES"], read)
        self.assertEqual(["canara", "kc", "sushil"], sorted(v["source"] for v in merged))
        self.assertNotIn("old", [v["name"] for v in merged])

    def test_old_note_about_another_issue_is_left_out(self):
        rec = {"openDate": "2026-12-11"}
        self.assertFalse(analysts.fits(rec, {"date": "2026-10-01"}, "2026-12-15"))
        self.assertFalse(analysts.fits(rec, {"date": "2026-12-16"}, "2026-12-15"))
        self.assertTrue(analysts.fits(rec, {"date": "2026-12-08"}, "2026-12-15"))


class Stored(unittest.TestCase):
    def good(self, **kw):
        return {**analysts.parse_canara(fx("analyst_canara_2026-12-15.html"))[0][1], **kw}

    def test_only_verified_sources(self):
        self.assertEqual([self.good()], _analysts([self.good()]))
        for bad in ({"source": "blog"}, {"raNo": "INH000000001"}, {"name": "Someone"}, {"verdict": "BUY"}, {"date": "soon"},
                    {"url": "https://example.com/a.pdf"}, {"url": "https://canmoney.in.example.com/a.pdf"}, {"original": "x" * 61}, {"original": ""}):
            with self.assertRaises(Invalid, msg=str(bad)):
                _analysts([self.good(**bad)])


if __name__ == "__main__":
    unittest.main()
