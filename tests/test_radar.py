import os
import unittest

from allotdata import radar

HERE = os.path.dirname(__file__)


class RadarTest(unittest.TestCase):
    def pages(self):
        with open(os.path.join(HERE, "fixtures", "radar_nlcir_drhp_2026-11.txt"), encoding="utf-8") as f:
            return f.read().split("\f")

    def test_real_drhp(self):
        q = radar.parse(self.pages())
        self.assertEqual("NLC India Limited", q["parent"])
        self.assertEqual(["BSE", "NSE"], q["parentListing"])
        self.assertIsNone(q["sizeCr"])                       # "[●]" in a DRHP: not invented
        self.assertTrue(q["eligibility"].startswith("Eligible Shareholders: Individuals and HUFs who are public equity shareholders"))
        self.assertTrue(q["eligibility"].endswith("as on the date of the Red Herring Prospectus"))
        self.assertEqual(11, q["eligibilityPage"])

    def test_definition_over_a_page_break(self):
        """Real text of IL JIN's DRHP (Nov 2026), pages 13-14 and the promoter's listing sentence (page 563)."""
        with open(os.path.join(HERE, "fixtures", "radar_iljin_drhp_2026-11.txt"), encoding="utf-8") as f:
            q = radar.parse(f.read().split("\f"))
        self.assertEqual("Amber Enterprises India Limited", q["parent"])
        self.assertEqual(["BSE", "NSE"], q["parentListing"])
        self.assertEqual(1, q["eligibilityPage"])            # the page it starts on
        self.assertTrue(q["eligibility"].startswith("Eligible AEIL Shareholder(s): Individuals and HUFs"))
        self.assertRegex(q["eligibility"], r"Red Herring Prospectus$")
        self.assertNotIn("Term Description", q["eligibility"])

    def test_documents_without_a_parent_are_read_again_once(self):
        self.assertTrue(radar.unread({"quota": {"parent": None}}))
        self.assertFalse(radar.unread({"quota": {"parent": None}, "parser": radar.PARSER}))
        self.assertFalse(radar.unread({"quota": {"parent": "Coal India Limited"}}))
        self.assertFalse(radar.unread({"quota": None}))

    def test_no_reservation_no_entry(self):
        self.assertIsNone(radar.parse(["Retail Individual Investors Portion", "Employee Reservation Portion"]))

    def test_listing_titles(self):
        html = """<table id='sample_1'><tbody>
        <tr><td>Nov 25, 2026</td><td><a href='https://www.sebi.gov.in/x_1.html' title='NLC India Renewables Limited - DRHP'>x</a></td></tr>
        <tr><td>Nov 23, 2026</td><td><a href='https://www.sebi.gov.in/x_2.html' title='Pride Hotels Limited - Addendum to the DRHP'>x</a></td></tr>
        <tr><td>Nov 19, 2026</td><td><a href='https://www.sebi.gov.in/x_3.html' title='Chartered Speed Limited_Addendum to the DRHP'>x</a></td></tr>
        </tbody></table>"""
        rows = radar.parse_drhp_listing(html)
        self.assertEqual([("NLC India Renewables Limited", "DRHP"), ("Pride Hotels Limited", "Addendum"), ("Chartered Speed Limited", "Addendum")],
                         [(r["company"], r["kind"]) for r in rows])
        self.assertEqual("2026-11-25", rows[0]["date"])

    def test_stage_follows_our_records(self):
        self.assertEqual("DRHP filed", radar.stage({}, None)["stage"])
        self.assertEqual({"stage": "RHP filed", "rhpDate": "2026-12-01"}, radar.stage({}, {"rhpUrl": "u", "rhpDate": "2026-12-03", "shareholderQuota": {"recordDate": "2026-12-01"}}))
        self.assertIsNone(radar.stage({}, {"rhpUrl": "u", "rhpDate": "2026-12-03"})["rhpDate"])   # SEBI's listing day isn't the RHP date
        s = radar.stage({}, {"rhpUrl": "u", "rhpDate": "2026-12-01", "openDate": "2026-12-09", "closeDate": "2026-12-11"})
        self.assertEqual(("Dates announced", "2026-12-09", "2026-12-11"), (s["stage"], s["open"], s["close"]))

    def test_entries_merge_drhp_and_rhp_once(self):
        q = {"parent": "NLC India Limited", "parentListing": ["BSE", "NSE"], "sizeCr": None, "eligibility": "E", "eligibilityPage": 11}
        st = {"seen": {"u1": {"date": "2026-11-25", "company": "NLC India Renewables Limited", "kind": "DRHP", "url": "u1", "pdf": "p1", "quota": q},
                       "u2": {"date": "2026-11-20", "company": "No Quota Ltd", "kind": "DRHP", "url": "u2", "pdf": "p2", "quota": None}}}
        recs = [{"name": "NLC India Renewables Limited", "rhpUrl": "r", "rhpDate": "2026-12-20", "shareholderQuota": q},
                {"name": "Jio Platforms Limited", "rhpUrl": "j", "rhpDate": "2026-10-14", "openDate": "2026-10-20", "closeDate": "2026-10-22",
                 "shareholderQuota": dict(q, parent="Reliance Industries Limited")}]
        out = radar.entries(st, recs, today="2026-10-21")
        self.assertEqual(["NLC India Renewables Limited", "Jio Platforms Limited"], [e["company"] for e in out])
        self.assertEqual(("DRHP", "RHP filed", "p1"), (out[0]["document"], out[0]["stage"], out[0]["documentUrl"]))
        self.assertEqual(("RHP", "Dates announced"), (out[1]["document"], out[1]["stage"]))

    def test_closed_issues_drop_off(self):
        q = {"parent": "Reliance Industries Limited", "parentListing": ["BSE", "NSE"], "eligibility": "E"}
        recs = [{"name": "Jio Platforms Limited", "rhpUrl": "j", "rhpDate": "2026-10-14", "openDate": "2026-10-20", "closeDate": "2026-10-22",
                 "shareholderQuota": q}]
        self.assertEqual(1, len(radar.entries({"seen": {}}, recs, today="2026-10-22")))   # closing day: still shown
        self.assertEqual([], radar.entries({"seen": {}}, recs, today="2026-10-23"))

    def test_drhp_observation_lapses_after_12_months(self):
        q = {"parent": "Coal India Limited", "parentListing": ["BSE", "NSE"], "eligibility": "E"}
        st = {"seen": {"u": {"date": "2025-01-10", "company": "X Coalfields Limited", "kind": "DRHP", "url": "u", "pdf": "p", "quota": q,
                             "observationDate": "2025-02-28"}}}
        self.assertEqual(1, len(radar.entries(st, [], today="2026-02-28")))
        self.assertEqual([], radar.entries(st, [], today="2026-03-01"))
        del st["seen"]["u"]["observationDate"]   # SEBI's observation date not known: not hidden
        self.assertEqual(1, len(radar.entries(st, [], today="2027-06-01")))
        self.assertIn("Regulation 44(1)", radar.VALIDITY_SOURCE)


if __name__ == "__main__":
    unittest.main()
