"""fetch.Run._backfill with a fake browser: pager kept, bad rows skipped with a reason, Blocked stops, time budget."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import fetch
from allotdata.http import Blocked
from allotdata.store import Store


class FakeLocator:
    def __init__(self, page, sel):
        self.page, self.sel = page, sel

    @property
    def first(self):
        return self

    def count(self):
        return 1

    def is_disabled(self):
        return self.page.pageno >= len(self.page.pages) - 1

    def click(self):
        if "next" in self.sel:
            self.page.pageno += 1
        else:
            self.page.pageno = 0


class FakePage:
    def __init__(self, pages):
        self.pages, self.pageno = pages, 0

    def fill(self, *_):
        pass

    def locator(self, sel):
        return FakeLocator(self, sel)

    def wait_for_timeout(self, *_):
        pass

    def content(self):
        return json.dumps(self.pages[self.pageno])


class FakeBrowser:
    min_interval = 0

    def __init__(self, pages):
        self._page = FakePage(pages)

    def get(self, url):
        return ""


class BackfillTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.dir, "data"))
        self.run = fetch.Run(Store(self.dir), client=None)
        rows = [[{"name": "Alpha Ltd"}, {"name": "Broken Ltd"}], [{"name": "Gamma Ltd"}, {"name": "Alpha Ltd"}]]
        self.b = FakeBrowser(rows)
        self.parse = mock.patch.object(fetch.bse, "parse_feed", lambda html, historical=False: json.loads(html) if html else [])
        self.parse.start()

    def tearDown(self):
        self.parse.stop()
        shutil.rmtree(self.dir)

    def test_rows_of_all_pages_visited_bad_ones_skipped(self):
        seen = []

        def issue(b, row):
            if row["name"].startswith("Broken"):
                raise ValueError("no detail table")
            seen.append(row["name"])
        self.run._bse_issue = issue
        self.run._backfill(self.b, 30)
        self.run._write_backfill()
        self.assertEqual(seen, ["Alpha Ltd", "Gamma Ltd"])          # Alpha once, page 2 reached
        bf = json.load(open(os.path.join(self.dir, "data", "backfill.json"), encoding="utf-8"))
        self.assertEqual(bf["visited"], 2)
        self.assertEqual([s["name"] for s in bf["skipped"]], ["Broken Ltd"])
        self.assertIn("no detail table", bf["skipped"][0]["reason"])
        self.assertTrue(bf["complete"])
        self.assertEqual(self.run.status["backfill"]["skipped"], 1)

    def test_blocked_stops_the_walk(self):
        def issue(b, row):
            raise Blocked("HTTP 403 from www.bseindia.com")
        self.run._bse_issue = issue
        with self.assertRaises(Blocked):
            self.run._backfill(self.b, 30)

    def test_time_budget_marks_rest_for_next_run(self):
        self.run._bse_issue = lambda b, row: None
        self.run._backfill(self.b, 30, budget_s=-1)
        self.assertFalse(self.run.backfill["complete"])
        self.assertEqual(self.run.backfill["visited"], 0)
        self.assertTrue(all("time budget" in s["reason"] for s in self.run.backfill["skipped"]))


if __name__ == "__main__":
    unittest.main()
