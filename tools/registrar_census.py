"""Registrar census: which registrar handled each mainboard IPO in the last N days (default 365).

Walks SEBI's "Final Offer Documents filed with RoC" list (Prospectus after pricing) and reads the registrar from
each cover ("REGISTRAR TO THE OFFER"), with the same parser the fetcher uses. Polite client (honest User-Agent,
robots.txt, >= 3 s per host, 403/429 = stop). SME issues are not filed with SEBI; their registrars come from the
exchange pages read on the phone. Output: data/registrar_census.json (+ a table on stdout).

Usage: python tools/registrar_census.py [days]
"""
import collections
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from allotdata import rhp, sebi  # noqa: E402
from allotdata.http import Blocked, PoliteClient  # noqa: E402


def main(days=365):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    client = PoliteClient(os.path.join(root, ".cache", "census"))
    rows = [r for r in sebi.browse_final_listing(days) if r["kind"] == "Prospectus"]
    print(f"{len(rows)} prospectuses in {days} days", flush=True)
    out = []
    for n, r in enumerate(rows, 1):
        item = {"date": r["date"], "company": r["company"], "url": r["url"], "registrar": None, "code": None}
        try:
            page = client.get(r["url"], ttl=30 * 86400)
            pdf_url = sebi.parse_filing_pdf(page)
            if pdf_url:
                import fitz
                pdf = client.get(pdf_url, ttl=365 * 86400, binary=True)
                doc = fitz.open(stream=pdf, filetype="pdf")
                cover = "\n".join(doc[i].get_text() for i in range(min(3, doc.page_count)))
                item["registrar"], item["code"] = rhp.parse_registrar(cover, rhp.parse_lead_managers(cover))
        except Blocked as e:
            print("Blocked:", e, flush=True)
            break
        except Exception as e:  # one bad PDF must not stop the census
            item["error"] = f"{type(e).__name__}: {e}"[:200]
        out.append(item)
        print(f"{n}/{len(rows)} {r['date']} {r['company'][:50]} -> {item['code']} {item['registrar']}", flush=True)
    counts = collections.Counter(x["code"] or "UNKNOWN" for x in out)
    others = collections.Counter(x["registrar"] for x in out if x["code"] == "OTHER")
    res = {"generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "days": days, "source": "SEBI final offer documents (mainboard)",
           "total": len(out), "counts": dict(counts.most_common()), "otherNames": dict(others.most_common()), "ipos": out}
    with open(os.path.join(root, "data", "registrar_census.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: res[k] for k in ("total", "counts", "otherNames")}, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 365)
