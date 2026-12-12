import unittest

from tools import adapter_health as h


class AdapterHealthTest(unittest.TestCase):
    def test_first_page_only(self):
        sky = {"company": "select#company", "companyNavigates": True, "pan": "input#pan", "submit": "button"}
        self.assertEqual({"company": "select#company"}, h.first_page_selectors(sky))
        cameo = {"company": "select#drpCompany", "panSelect": "select#ddlUserTypes", "pan": "input#txtfolio", "captcha": "input#c"}
        self.assertEqual(["company", "panSelect", "pan", "captcha"], list(h.first_page_selectors(cameo)))

    def test_verdicts(self):
        spec = {"company": "select#company", "pan": "input#pan"}
        self.assertEqual("ok", h.verdict(200, None, {"company": True, "pan": True}, 12, spec)["state"])
        self.assertEqual("unreachable", h.verdict(403, None, {}, 0, spec)["state"])
        self.assertEqual("unreachable", h.verdict(None, "TimeoutError: x", {}, 0, spec)["state"])
        bad = h.verdict(200, None, {"company": True, "pan": False}, 3, spec)
        self.assertEqual("broken", bad["state"])
        self.assertIn("pan = input#pan", bad["reason"])
        self.assertEqual("the IPO list is empty", h.verdict(200, None, {"company": True, "pan": True}, 0, spec)["reason"])
        self.assertEqual("broken", h.verdict(500, None, {}, 0, spec)["state"])
        self.assertEqual("unreachable", h.verdict(200, None, {"company": False, "pan": False}, 0, spec, text_len=0)["state"])
        self.assertEqual("ok", h.verdict(200, None, {"company": True}, 0, {"company": ".x", "listIsWidget": True})["state"])

    def test_issue_plan_never_touches_ipo_issues_and_keeps_unreachable_ones(self):
        res = {"CAMEO": {"state": "broken", "reason": "selector not found", "url": "u"},
               "SKYLINE": {"state": "ok", "reason": "", "url": "u"},
               "PURVA": {"state": "unreachable", "reason": "HTTP 403", "url": "u"}}
        open_titles = ["Adapter: SKYLINE · needs review", "Adapter: PURVA · needs review", "Acme Ltd · needs review"]
        want, close = h.issue_plan(res, open_titles)
        self.assertEqual(["Adapter: CAMEO · needs review"], list(want))
        self.assertEqual(["Adapter: SKYLINE · needs review"], close)

    def test_every_adapter_has_a_page(self):
        self.assertTrue(set(h.load_specs()) <= set(h.PAGES))


if __name__ == "__main__":
    unittest.main()
