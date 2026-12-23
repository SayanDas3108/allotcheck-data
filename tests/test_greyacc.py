"""Accuracy of each grey-market source against the official listing-day open (owner, 23 Dec 2026), source health and the
watchdog's issue for a source that gives nothing, and the official daily closes after listing."""
import os
import sys
import unittest

from allotdata import bhav, greyacc, sourcehealth

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import watchdog  # noqa: E402


def row(name, source, *pts):
    return {"name": name, "source": source, "url": f"https://x/{name}", "history": [dict(date=d, gmp=v, at=at) for d, v, at in pts]}


DAY = {"name": "Lalbaba Engineering Limited", "listedOn": "2026-12-15", "issuePrice": 422.0, "listingOpen": 500.0}


class Call(unittest.TestCase):
    def test_last_figure_before_trading_began(self):
        h = row("Lalbaba Engineering", "gmpwatch", ("2026-12-12", 60.0, None), ("2026-12-14", 80.0, "2026-12-14T18:00+05:30"),
                ("2026-12-15", 90.0, "2026-12-15T09:30+05:30"), ("2026-12-16", 70.0, None))["history"]
        self.assertEqual(90.0, greyacc.call(h, "2026-12-15")["gmp"])          # 9:30 AM on listing day still counts
        late = [p for p in h if p["date"] != "2026-12-15"] + [{"date": "2026-12-15", "gmp": 99.0, "at": "2026-12-15T10:05+05:30"}]
        self.assertEqual(80.0, greyacc.call(sorted(late, key=lambda p: p["date"]), "2026-12-15")["gmp"])   # after the open: not a call
        self.assertIsNone(greyacc.call([{"date": "2026-12-05", "gmp": 10.0, "at": None}], "2026-12-15"))     # too old to count

    def test_error_direction_and_one_result_per_source(self):
        rows = [row("Lalbaba Engineering", "gmpwatch", ("2026-12-14", 80.0, None)),      # 502 vs open 500: 0.4% off, right
                row("Lalbaba Engineering", "ipogyani", ("2026-12-14", -10.0, None)),     # 412: below issue, wrong way
                row("Other Co", "gmpwatch", ("2026-12-14", 5.0, None))]
        res = {r["source"]: r for r in greyacc.results(rows, [DAY])}
        self.assertEqual((502.0, 0.4, True), (res["gmpwatch"]["predicted"], res["gmpwatch"]["errorPct"], res["gmpwatch"]["right"]))
        self.assertEqual((412.0, 17.6, False), (res["ipogyani"]["predicted"], res["ipogyani"]["errorPct"], res["ipogyani"]["right"]))
        self.assertEqual(2, len(greyacc.results(rows, [DAY, dict(DAY)])))
        # At the issue price exactly: "direction right" only when the open is at the issue price too.
        flat = greyacc.results([row("Lalbaba Engineering", "gmpwatch", ("2026-12-14", 0.0, None))], [dict(DAY, listingOpen=422.0)])
        self.assertTrue(flat[0]["right"])

    def test_summary_over_the_last_20(self):
        res = [{"source": "gmpwatch", "errorPct": float(e), "right": e < 10} for e in range(25)]
        s = greyacc.summary(res)
        self.assertEqual({"gmpwatch": {"ipos": 20, "medianError": 9.5, "right": 10}}, s)
        self.assertEqual({}, greyacc.summary([]))

    def test_remember_merges_by_source_and_keeps_names(self):
        a = greyacc.remember([], [row("Lalbaba Engineering", "gmpwatch", ("2026-12-12", 60.0, None))], "2026-12-16")
        b = greyacc.remember(a, [row("Lalbaba Engineering", "gmpwatch", ("2026-12-13", 70.0, None)),
                                 row("Lalbaba Engineering", "ipogyani", ("2026-12-13", 71.0, None)),
                                 row("Unlisted Thing", "planify", ("2026-12-13", 1.0, None))], "2026-12-16")
        self.assertEqual([("gmpwatch", 2), ("ipogyani", 1)], [(r["source"], len(r["history"])) for r in b])
        self.assertEqual([], greyacc.remember(b, [], "2028-12-16"))

    def test_restore_brings_back_what_a_site_dropped_after_listing(self):
        kept = greyacc.remember([], [row("Oravel Stays", "gmpwatch", ("2026-12-17", 0.5, None)),
                                     row("Old Co", "gmpwatch", ("2026-10-01", 5.0, None)),
                                     row("Lalbaba Engineering", "gmpwatch", ("2026-12-12", 60.0, None))], "2026-12-23")
        now = [row("Lalbaba Engineering", "gmpwatch", ("2026-12-22", 61.0, None))]
        out = greyacc.restore(now, kept, "2026-12-23")
        self.assertEqual(["Lalbaba Engineering", "Oravel Stays"], [r["name"] for r in out])
        self.assertEqual("2026-12-22", out[0]["history"][-1]["date"])      # the site's current row wins


class Health(unittest.TestCase):
    def test_two_empty_runs_in_a_row_open_an_issue_and_rows_close_it(self):
        h = sourcehealth.update({}, {"grey:gmpwatch": 0, "grey:ipogyani": 9}, "t1", {"grey:gmpwatch": "gmpwatch: no list (title \"One moment, please...\")"})
        self.assertEqual({}, sourcehealth.failing(h))
        self.assertEqual({}, watchdog.sources_failing(h))
        h = sourcehealth.update(h, {"grey:gmpwatch": 0, "grey:ipogyani": 8}, "t2")
        self.assertEqual(["grey:gmpwatch"], list(sourcehealth.failing(h)))
        issues = watchdog.wanted({}, {}, None, None, h)
        self.assertEqual(["Source gives nothing: gmpwatch (grey-market prices)"], list(issues))
        self.assertIn("2 fetch runs in a row", next(iter(issues.values())))
        h = sourcehealth.update(h, {"grey:gmpwatch": 3}, "t3")
        self.assertEqual(({}, "t3"), (watchdog.sources_failing(h), h["grey:gmpwatch"]["lastGood"]))


class Closes(unittest.TestCase):
    ROWS = [{"FinInstrmId": "544123", "FinInstrmNm": "LALBABA ENGINEERING LIMITED", "ClsPric": "512.35", "TradDt": "2026-12-16"},
            {"FinInstrmId": "544999", "FinInstrmNm": "OTHER CO LTD", "ClsPric": "10.00", "TradDt": "2026-12-16"}]

    def test_by_scrip_code_or_name(self):
        self.assertEqual(512.35, bhav.close_row(self.ROWS, "544123")["close"])
        self.assertEqual(512.35, bhav.close_row(self.ROWS, None, "Lalbaba Engineering Limited")["close"])
        self.assertIsNone(bhav.close_row(self.ROWS, "1"))

    def test_one_file_per_weekday(self):
        from datetime import date
        asked = []

        class C:
            def get(self, url, ttl=0, cache=True):
                asked.append(url.split("_0_0_0_")[1][:8])
                return "FinInstrmTp,FinInstrmId,FinInstrmNm,ClsPric,TradDt\nSTK,544123,LALBABA ENGINEERING LIMITED,500.5,x\n"
        out = bhav.closes(C(), "544123", "Lalbaba", date(2026, 12, 11), date(2026, 12, 21))
        self.assertEqual(7, len(out))                                           # 11 Dec (Fri) .. 21 Dec (Mon), no weekends
        self.assertEqual({"date": "2026-12-11", "close": 500.5}, out[0])
        self.assertEqual(7, len(asked))

    def test_an_empty_kept_file_is_read_once_more(self):
        """A copy saved before BSE put the day's file out (no share rows) must not hide a listing for good."""
        from datetime import date
        calls = []

        class C:
            def get(self, url, ttl=0, cache=True):
                calls.append(ttl)
                return "<html>not yet</html>" if len(calls) == 1 else "FinInstrmTp,FinInstrmId,FinInstrmNm,ClsPric,TradDt\nSTK,1,A,2,x\n"
        self.assertEqual(1, len(bhav.day_rows(C(), date(2026, 1, 5))))
        self.assertEqual(0, calls[-1])


if __name__ == "__main__":
    unittest.main()
