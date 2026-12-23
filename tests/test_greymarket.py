"""Unofficial figures (GMP, unlisted-share dealer quotes): real pages cut down, their own file, label + source + time."""
import json
import os
import tempfile
import unittest
from unittest import mock

from allotdata import greymarket as g
from allotdata.store import Invalid, Store, validate_rules

HERE = os.path.dirname(os.path.abspath(__file__))
TODAY = "2026-12-16"


def fx(name):
    with open(os.path.join(HERE, "fixtures", name), encoding="utf-8") as f:
        return f.read()


class FakeClient:
    def __init__(self, pages, refuse=()):
        self.pages, self.refuse, self.asked = pages, refuse, []

    def get(self, url, ttl=0):
        self.asked.append(url)
        if any(r in url for r in self.refuse):
            raise PermissionError("HTTP 403")
        if url not in self.pages:
            raise ValueError("404 " + url)
        return self.pages[url]


GW = "https://www.gmpwatch.in/{}-ipo-gmp-today-grey-market-premium/"
IG = "https://ipogyani.com/ipo/{}-ipo/gmp"
PAGES = {
    g.SOURCES["gmpwatch"]["list"]: fx("gm_gmpwatch_list_2026-12-16.html"),
    GW.format("lalbaba-engineering"): fx("gm_gmpwatch_lalbaba_2026-12-16.html"),
    GW.format("oravel-stays-oyo"): fx("gm_gmpwatch_oravel_2026-12-16.html"),
    g.SOURCES["ipogyani"]["list"]: fx("gm_ipogyani_list_2026-12-16.html"),
    IG.format("lalbaba-engineering"): fx("gm_ipogyani_lalbaba_2026-12-16.html"),
    g.SOURCES["planify"]["list"]: fx("gm_planify_list_2026-12-16.html"),
    "https://www.planify.in/research-report/oyo-share-price/": fx("gm_planify_oyo_2026-12-16.html"),
}


def run(client, prev=None, records=(), today=TODAY, full=False):
    out = g.collect(client, prev, list(records), today, lambda m: None, blocked=PermissionError, sleep=lambda s: None)
    return out if full else out[:2]


class Parsers(unittest.TestCase):
    def test_gmpwatch_list_skips_listed_issues(self):
        names = [r["name"] for r in g.parse_gmpwatch_list(PAGES[g.SOURCES["gmpwatch"]["list"]], TODAY)]
        self.assertEqual({"Lalbaba Engineering", "Oravel Stays", "Dasra Healthcare"}, set(names))   # BLS Polymers is listed

    def test_gmpwatch_days_have_the_sites_own_time(self):
        h = g.parse_gmpwatch(PAGES[GW.format("lalbaba-engineering")])
        self.assertEqual(11, len(h))
        self.assertEqual({"date": "2026-12-16", "gmp": 99.0, "at": "2026-12-16T11:02+05:30"}, h[-1])
        self.assertEqual(("2026-12-15", 97.0), (h[-2]["date"], h[-2]["gmp"]))
        self.assertEqual(sorted(p["date"] for p in h), [p["date"] for p in h])

    def test_gmpwatch_exact_figure_behind_a_rounded_one(self):
        self.assertEqual(0.05, g.parse_gmpwatch(PAGES[GW.format("oravel-stays-oyo")])[-1]["gmp"])   # the page shows ₹0

    def test_ipogyani(self):
        h = g.parse_ipogyani(PAGES[IG.format("lalbaba-engineering")])
        self.assertEqual({"date": "2026-12-16", "gmp": 100.5, "at": "2026-12-16T11:31+05:30"}, h[-1])
        self.assertEqual({"date": "2026-12-15", "gmp": 91.0, "at": None}, h[-2])                    # no time given: none claimed

    def test_ipogyani_observations_table_since_23_dec(self):
        """The rebuilt page (23 Dec 2026): "Recorded GMP observations", each with its own time; the day's newest is kept."""
        h = g.parse_ipogyani(fx("gm_ipogyani_sagar_2026-12-23.html"))
        self.assertEqual({"date": "2026-12-22", "gmp": 3.75, "at": "2026-12-22T12:00+05:30"}, h[-1])
        self.assertEqual({"date": "2026-12-20", "gmp": 4.5, "at": "2026-12-20T12:01+05:30"}, h[-3])   # 10:13 am (₹4.6) and 12:01 pm: the later one
        self.assertEqual(len({p["date"] for p in h}), len(h))
        self.assertEqual(sorted(p["date"] for p in h), [p["date"] for p in h])

    def test_a_sites_crawl_delay_is_kept(self):
        from allotdata.http import PoliteClient
        import tempfile
        c = PoliteClient(tempfile.mkdtemp())

        class Robots:
            status_code = 200
            text = "User-Agent: *\nAllow: /\nDisallow: /api/\nCrawl-delay: 10\n"
        with mock.patch.object(c, "_request", lambda url: Robots()):
            self.assertTrue(c._allowed("https://ipogyani.com/ipo/x-ipo/gmp"))
        self.assertEqual(10.0, c.interval("ipogyani.com"))
        self.assertEqual(c.min_interval, c.interval("www.gmpwatch.in"))

    def test_brand_behind_the_name_when_only_the_second_source_answers(self):
        """GitHub, 17 Dec 2026: GMPWatch gave no list, IPOGyani writes "Oravel Stays Oyo": still our IPO, and the dealer's OYO."""
        rows = [{"name": "Oravel Stays Oyo", "url": IG.format("oravel-stays-oyo"), "brand": None}]
        pages = {**PAGES, g.SOURCES["gmpwatch"]["list"]: "<title>Just a page</title>", IG.format("oravel-stays-oyo"): PAGES[IG.format("lalbaba-engineering")]}
        with mock.patch.object(g, "parse_ipogyani_list", lambda page: rows):
            d, notes = run(FakeClient(pages), records=[{"name": "Oravel Stays Limited", "closeDate": "2026-12-16"}])
        self.assertEqual((["Oravel Stays Limited"], ["Oravel Stays Limited"]), ([r["name"] for r in d["ipos"]], [r["name"] for r in d["unlisted"]]))
        self.assertTrue(any("gmpwatch: no list" in n and "Just a page" in n for n in notes), notes)

    def test_planify_uses_the_charts_dates_not_the_as_of_line(self):
        pts = g.parse_planify(PAGES["https://www.planify.in/research-report/oyo-share-price/"])
        self.assertEqual({"date": "2026-12-15", "price": 15.4}, pts[-1])
        thin = g.thin(pts)
        self.assertLess(len(thin), len(pts))
        self.assertEqual((pts[-1], pts[0]["date"]), (thin[-1], min(p["date"] for p in pts)))

    def test_amounts(self):
        for s, v in (("₹295", 295), ("<b>+</b>Rs <!-- -->100.5", 100.5), ("-₹4", -4), ("₹-4", -4), ("₹1,234", 1234), ("—", None), ("₹ --", None), ("", None)):
            self.assertEqual(v, g._amount(s), s)


class Collect(unittest.TestCase):
    def test_both_sources_per_ipo_with_link_and_dates(self):
        """Owner, 23 Dec 2026: both allowed sources are kept for every IPO (one row each, never mixed)."""
        d, notes = run(FakeClient(PAGES), records=[{"name": "Oravel Stays Limited", "closeDate": "2026-12-15"}])
        by = {(g.key(r["name"]), r["source"]): r for r in d["ipos"]}
        lal = g.key("Lalbaba Engineering")
        self.assertEqual(GW.format("lalbaba-engineering"), by[(lal, "gmpwatch")]["url"])
        self.assertEqual(IG.format("lalbaba-engineering"), by[(lal, "ipogyani")]["url"])
        self.assertEqual(100.5, by[(lal, "ipogyani")]["history"][-1]["gmp"])
        self.assertEqual(("Oravel Stays Limited", "planify"), (d["unlisted"][0]["name"], d["unlisted"][0]["source"]))   # dealer calls it OYO
        for r in d["ipos"] + d["unlisted"]:
            self.assertIn(r["source"], d["sources"])
            self.assertTrue(r["url"].startswith("https://" + g.SOURCES[r["source"]]["host"] + "/"))
            self.assertTrue(all(p["date"] for p in r.get("history") or r["points"]))
        self.assertIn("SEBI", d["notice"])

    def test_refusal_stops_that_source_and_keeps_its_last_rows(self):
        prev = run(FakeClient(PAGES))[0]
        c = FakeClient(PAGES, refuse=("gmpwatch",))
        d, notes, counts = run(c, prev, full=True)
        self.assertEqual(1, sum("gmpwatch" in u for u in c.asked))            # asked once, never retried after a refusal
        self.assertIn("gmpwatch refused", notes)
        self.assertEqual({"gmpwatch": 0, "ipogyani": 1}, counts)
        # Its last good rows stay, with their own (older) times; the other source's rows are fresh.
        old = [r for r in prev["ipos"] if r["source"] == "gmpwatch"]
        self.assertEqual(old, [r for r in d["ipos"] if r["source"] == "gmpwatch"])

    def test_a_list_that_gives_nothing_is_tried_once_more(self):
        """GitHub, 23 Dec 2026 04:43 IST: GMPWatch answered "One moment, please..." (a bot check)."""
        class Flaky(FakeClient):
            n = 0

            def get(self, url, ttl=0):
                if url == g.SOURCES["gmpwatch"]["list"]:
                    self.n += 1
                    if self.n == 1:
                        return "<title>One moment, please...</title>"
                return super().get(url, ttl)
        waits = []
        c = Flaky(PAGES)
        d, notes, counts = g.collect(c, None, [], TODAY, lambda m: None, blocked=PermissionError, sleep=waits.append)
        self.assertEqual((2, [g.RETRY_WAIT_S]), (c.n, waits))
        self.assertEqual(2, counts["gmpwatch"])          # Lalbaba and Oravel (the fixtures have no Dasra page)
        # A bot check twice: no third try, no other way round it; noted with the page's title.
        c2 = FakeClient({**PAGES, g.SOURCES["gmpwatch"]["list"]: "<title>One moment, please...</title>"})
        d, notes, counts = g.collect(c2, None, [], TODAY, lambda m: None, blocked=PermissionError, sleep=lambda s: None)
        self.assertEqual(2, c2.asked.count(g.SOURCES["gmpwatch"]["list"]))
        self.assertEqual(0, counts["gmpwatch"])
        self.assertTrue(any("One moment" in n for n in notes), notes)

    def test_history_is_kept_but_never_mixed_between_sources(self):
        old = {"ipos": [{"name": "Lalbaba Engineering", "source": "gmpwatch", "url": GW.format("lalbaba-engineering"),
                         "history": [{"date": "2026-11-30", "gmp": 5.0, "at": None}]}]}
        d = run(FakeClient(PAGES), old)[0]
        lal = [r for r in d["ipos"] if "Lalb" in r["name"]]
        self.assertEqual("2026-11-30", next(r for r in lal if r["source"] == "gmpwatch")["history"][0]["date"])
        self.assertNotIn("2026-11-30", [p["date"] for p in next(r for r in lal if r["source"] == "ipogyani")["history"]])

    def test_everything_down_keeps_figures_with_their_old_time_for_45_days(self):
        prev = run(FakeClient(PAGES))[0]
        self.assertEqual(len(prev["ipos"]), len(run(FakeClient({}), prev)[0]["ipos"]))
        self.assertEqual(len(prev["ipos"]), len(run(FakeClient({}), prev, today="2027-01-25")[0]["ipos"]))
        self.assertEqual([], run(FakeClient({}), prev, today="2027-02-05")[0]["ipos"])

    def test_validate_drops_figures_without_a_known_source_or_own_link(self):
        p = [{"date": TODAY, "gmp": 5.0, "at": None}]
        d = g.validate({"ipos": [{"name": "A", "source": "other", "url": "https://x.in/", "history": p},
                                 {"name": "B", "source": "gmpwatch", "url": "https://evil.example/", "history": p},
                                 {"name": "C", "source": "gmpwatch", "url": "https://www.gmpwatch.in/c/", "history": p}], "unlisted": []})
        self.assertEqual(["C"], [r["name"] for r in d["ipos"]])


class Switch(unittest.TestCase):
    def rules(self, **kw):
        return {"schema": 1, "verified": "2026-12-12", "rules": {}, **kw}

    def test_missing_or_false_is_off(self):
        self.assertFalse(validate_rules(self.rules())["features"]["greyMarket"])
        self.assertFalse(validate_rules(self.rules(features={"greyMarket": False}))["features"]["greyMarket"])
        self.assertTrue(validate_rules(self.rules(features={"greyMarket": True}))["features"]["greyMarket"])
        for bad in ({"greyMarket": "yes"}, {"somethingElse": True}):
            with self.assertRaises(Invalid):
                validate_rules(self.rules(features=bad))

    def test_off_publishes_no_figure(self):
        d = g.empty()
        self.assertEqual(([], [], {}), (d["ipos"], d["unlisted"], d["sources"]))

    def test_official_files_never_carry_the_unofficial_figures(self):
        with tempfile.TemporaryDirectory() as root:
            for d in ("data", "rules"):
                os.makedirs(os.path.join(root, d))
            s = Store(root)
            s.save({"name": "Lalbaba Engineering Limited", "rhpUrl": "https://www.sebi.gov.in/x.pdf"})
            s.build({})
            for base, _, files in os.walk(os.path.join(root, "public")):
                for f in files:
                    if f.endswith(".json"):
                        with open(os.path.join(base, f), encoding="utf-8") as fh:
                            self.assertNotRegex(json.dumps(json.load(fh)).lower(), r"gmp|grey.?market|unlisted price")


if __name__ == "__main__":
    unittest.main()
