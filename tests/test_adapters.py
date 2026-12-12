import base64
import json
import os
import unittest

from cryptography.hazmat.primitives.serialization import load_der_public_key

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALLOWED = {"company", "companyNavigates", "panRadio", "panRadioLabel", "panSelect", "panOption", "pan", "captcha",
           "captchaLen", "submit", "submitNavigates", "result", "noRecord"}


class AdaptersTest(unittest.TestCase):
    def read(self, name, mode="r"):
        with open(os.path.join(ROOT, "adapters", name), mode) as f:
            return f.read()

    def test_signature_matches_the_exact_bytes(self):
        key = load_der_public_key(base64.b64decode(self.read("public_key.txt").strip()))
        key.verify(base64.b64decode(self.read("adapters.json.sig").strip()), self.read("adapters.json", "rb"))

    def test_specs_have_selectors_only_never_hosts_or_urls(self):
        doc = json.loads(self.read("adapters.json"))
        self.assertEqual(1, doc["schema"])
        for code, spec in doc["specs"].items():
            self.assertTrue(code.isupper(), code)
            self.assertLessEqual(set(spec), ALLOWED, code)
            for v in spec.values():
                self.assertNotRegex(str(v), r"https?:|//|\.(com|in|net)\b", code)


if __name__ == "__main__":
    unittest.main()
