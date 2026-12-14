import os
import tempfile
import unittest

from allotdata import bhav
from allotdata.store import Invalid, Store, validate_listing_day

SRC = {"listing": "https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_20261208_F_0000.CSV",
       "issuePrice": "https://www.sebi.gov.in/sebi_data/attachdocs/dec-2026/1796714004462.pdf"}


class ListingDays(unittest.TestCase):
    def row(self, **kw):
        r = {"name": "Matangi Rubber Limited", "segment": "MAINBOARD", "listedOn": "2026-12-08", "closeDate": "2026-12-03",
             "issuePrice": 172, "listingOpen": 173, "dayHigh": 181.6, "dayLow": 164.35, "dayClose": 176.4, "sources": SRC}
        r.update(kw)
        return r

    def test_official_numbers_required(self):
        self.assertEqual(176.4, validate_listing_day(self.row())["dayClose"])
        for f in ("issuePrice", "listingOpen", "dayClose", "listedOn"):
            with self.assertRaises(Invalid):
                validate_listing_day(self.row(**{f: None}))

    def test_sources_must_be_official(self):
        with self.assertRaises(Invalid):
            validate_listing_day(self.row(sources={"listing": "https://example.com/x.csv"}))

    def test_bhavcopy_row_carries_the_close(self):
        rows = bhav.parse("FinInstrmTp,FinInstrmNm,PrvsClsgPric,OpnPric,HghPric,LwPric,ClsPric,TradDt,FinInstrmId,TckrSymb,SctySrs\n"
                          "STK,Matangi Rubber Limited,0.00,173.00,181.60,164.35,176.40,2026-12-08,544000,MATANGI,B\n")
        hit = bhav.listing_row(rows, "Matangi Rubber Limited")
        self.assertEqual(176.4, hit["dayClose"])
        self.assertEqual("MAINBOARD", hit["segment"])

    def test_store_dedupes_and_publishes(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "data"))
            st = Store(d)
            self.assertEqual(1, st.save_listing_days([self.row(), self.row(dayClose=177)]))
            self.assertEqual(1, len(st.listing_days()))


if __name__ == "__main__":
    unittest.main()
