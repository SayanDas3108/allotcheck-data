"""The remote switch `bseAutomation` (rules/rules.json), both states."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import fetch  # noqa: E402
from allotdata.http import PoliteClient  # noqa: E402
from allotdata.store import Store, validate_rules  # noqa: E402
from tests.test_store import record  # noqa: E402

BHAV = "https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_20261208_F_0000.CSV"
DAY = {"name": "Matangi Rubber Limited", "segment": "MAINBOARD", "listedOn": "2026-12-08", "closeDate": "2026-12-03", "issuePrice": 172,
       "listingOpen": 173, "dayHigh": 181.6, "dayLow": 164.35, "dayClose": 176.4, "sources": {"listing": BHAV}}
LISTING = {"name": "Matangi Rubber Limited", "segment": "MAINBOARD", "listedOn": "2026-12-08", "issuePrice": 172, "listingOpen": 173,
           "dayHigh": 181.6, "dayLow": 164.35, "overall": 216.06, "sources": {"listing": BHAV}}
STEPS = ("sebi_rhps", "cover_dates", "prefill", "prospectus_prices", "quota_radar", "analyst_views", "grey_market",
         "investor_rules", "mufg_page", "basis_of_allotment", "boa_history", "odds")
BSE_STEPS = ("boa_listings", "current_listing_days", "listings")


def rules(d, on):
    os.makedirs(os.path.join(d, "rules"), exist_ok=True)
    with open(os.path.join(d, "rules", "rules.json"), "w", encoding="utf-8") as f:
        json.dump({"schema": 1, "verified": "2026-12-16", "rules": {}, "features": {} if on is None else {"bseAutomation": on}}, f)


class BseSwitch(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = t.name
        os.makedirs(os.path.join(self.d, "data"))
        self.store = Store(self.d)
        self.store.save(record(bse={"ipoNo": "8120", "preAnchorShares": 1000, "close": "2026-12-03"}))
        self.store.save_listing_days([DAY])
        self.store.save_listings([LISTING])

    def published(self):
        out = {}
        for f in ("ipos", "history"):
            with open(os.path.join(self.d, "public", "v1", f + ".json"), encoding="utf-8") as h:
                out[f] = json.load(h)
        return out

    def test_missing_counts_as_on_and_grey_stays_off(self):
        f = validate_rules({"schema": 1, "verified": "2026-12-16", "rules": {}})["features"]
        self.assertEqual({"greyMarket": False, "bseAutomation": True, "nseAutomation": True}, f)

    def test_on_publishes_listing_days(self):
        for on in (None, True):
            rules(self.d, on)
            self.store.build()
            p = self.published()
            self.assertEqual(176.4, p["ipos"]["listingDays"][0]["dayClose"])
            self.assertEqual(1, len(p["history"]["listings"]))

    def test_off_publishes_nothing_of_bse(self):
        rules(self.d, False)
        self.store.build()
        p = self.published()
        self.assertEqual([[], [], [], []], [p[f][k] for f in ("ipos", "history") for k in ("listings", "listingDays")])
        self.assertIsNone(p["ipos"]["ipos"][0]["bse"])
        self.assertIsNone(p["ipos"]["ipos"][0]["issue"].get("totalShares"))
        self.assertNotIn("bseindia.com", json.dumps(p))

    def _run(self, on):
        rules(self.d, on)
        called = []
        patches = [mock.patch.object(fetch.Run, n, lambda self, *a, _n=n: called.append(_n) or 0) for n in STEPS + BSE_STEPS]
        patches += [mock.patch.object(fetch, "HERE", self.d), mock.patch.object(sys, "argv", ["fetch.py"])]
        with contextlib.ExitStack() as st, contextlib.redirect_stdout(io.StringIO()):
            for p in patches:
                st.enter_context(p)
            with contextlib.suppress(SystemExit):
                fetch.main()
        return called

    def test_a_run_reads_bse_only_while_on(self):
        self.assertTrue(set(BSE_STEPS) <= set(self._run(True)))
        self.assertEqual(1, len(self.store.listing_days()))
        off = self._run(False)
        self.assertFalse(set(BSE_STEPS) & set(off))
        self.assertTrue(set(STEPS) <= set(off), "the rest of the run is untouched")

    def test_off_clears_stored_bse_figures(self):
        self._run(False)
        self.assertEqual(([], []), (self.store.listing_days(), self.store.listings()))
        self.assertTrue(all(not r.get("bse") for r in self.store.all()))

    def test_forget_removes_only_that_hosts_copies(self):
        c = PoliteClient(os.path.join(self.d, "cache"))
        for u in (BHAV, "https://www.sebi.gov.in/x.pdf"):
            p = c._cache_path(u)
            with open(p, "w") as f:
                f.write("x")
            with open(p + ".json", "w") as f:
                json.dump({"t": 1, "url": u}, f)
        self.assertEqual(1, c.forget("www.bseindia.com"))
        self.assertEqual(2, len(os.listdir(c.cache_dir)))


if __name__ == "__main__":
    unittest.main()
