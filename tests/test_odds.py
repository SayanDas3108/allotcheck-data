import json
import os
import tempfile
import unittest

from allotdata import odds

REC = {"name": "Matangi Rubber Limited", "segment": "MAINBOARD", "closeDate": "2026-12-03", "issuePrice": 172.0,
       "boaSubscription": {"overall": 216.06, "qib": 165.53, "nii": 529.67, "snii": 389.68, "bnii": 599.67, "retail": 116.26, "employee": None},
       "applications": {"source": "Basis of Allotment", "url": "https://matangirubber.com/boa.pdf", "lot": 87,
                        "rows": [{"category": "Retail", "applied": 1, "ratio": "3 : 284"}, {"category": "sNII", "ratio": None},
                                 {"category": "Total", "reserved": 7276800}]}}


class OddsTest(unittest.TestCase):
    def test_entry_keeps_official_ratios_and_times(self):
        e = odds.entry(REC)
        self.assertEqual(e["ratios"], {"Retail": "3 : 284"})
        self.assertEqual(e["times"]["snii"], 389.68)
        self.assertEqual(e["applications"], {"Retail": 1})
        self.assertNotIn("employee", e["times"])
        self.assertEqual((e["sizeCr"], e["sizeFrom"]), (125.16, "boa"))       # Total reserved × issue price
        self.assertIsNone(odds.entry({"name": "X Ltd"}))
        self.assertIsNone(odds.entry({"name": "X Ltd", "applications": {"rows": [{"category": "Retail", "ratio": "about 1 in 3"}]}}))

    def test_archive_is_never_pruned_and_merges(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.json")
            listing = {"name": "Matangi Rubber Limited", "listedOn": "2026-12-08", "retail": 116.26, "overall": 216.06, "issuePrice": 172.0}
            rows = odds.archive([], [listing], path)
            self.assertEqual(rows[0]["ratios"], {})
            rows = odds.archive([REC], [], path)
            self.assertEqual(rows[0]["ratios"], {"Retail": "3 : 284"})
            self.assertEqual(rows[0]["listedOn"], "2026-12-08")                 # kept from the earlier row
            rows = odds.archive([], [], path)                                      # record gone: archive keeps it
            self.assertEqual(len(rows), 1)
            out = os.path.join(d, "odds.json")
            odds.publish(rows, out)
            doc = json.load(open(out, encoding="utf-8"))
            self.assertEqual(doc["schema"], 1)
            self.assertEqual({"Basis of Allotment (company filing)"}, {e["source"] for e in doc["entries"]})
            self.assertNotIn("http", json.dumps(doc))                                 # numbers only: no link to a copy
            self.assertIn("not a prediction", doc["notice"])


if __name__ == "__main__":
    unittest.main()
