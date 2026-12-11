"""One-off probe (workflow_dispatch): which official BSE pages show category-wise APPLICATION counts?

For the last N closed IPOs on BSE's historical list it opens the issue page, clicks "BSE Bid Details" and
"Cumulative Bid Details" (JS links), and saves every rendered page plus the issue page's notice links to probe/.
Same rules as the fetch: one page at a time, ≥ 4 s apart, BSE hosts only, stops on 401/403/429. Read-only.
"""
import json
import os
import re
import sys
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from allotdata import bse  # noqa: E402
from allotdata.http import Blocked  # noqa: E402

OUT = os.path.join(HERE, "probe")


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:50]


def main(n=10):
    os.makedirs(OUT, exist_ok=True)
    report = []
    with bse.BseBrowser() as b:
        page = b._page
        rows = [r for r in bse.parse_feed(b.get(bse.HISTORICAL_URL), historical=True) if r.get("detailUrl")]
        rows.sort(key=lambda r: r.get("close") or "", reverse=True)
        for row in rows[:n]:
            name, item = row["name"], {"name": row["name"], "close": row.get("close"), "segment": row.get("segment"), "pages": {}}
            try:
                html = b.get(row["detailUrl"])
                open(os.path.join(OUT, f"{slug(name)}_detail.html"), "w", encoding="utf-8").write(html)
                item["notices"] = [{"text": t, "href": h} for t, h in page.eval_on_selector_all(
                    "a", "els => els.map(a => [a.innerText.trim(), a.href])")
                    if re.search(r"allot|notice|bid|demand|listing", t, re.I) and t][:60]
                for label in ("BSE Bid Details", "Cumulative Bid Details"):
                    loc = page.get_by_text(label, exact=True)
                    if loc.count() == 0:
                        item["pages"][label] = "link not on page"
                        continue
                    try:
                        with page.context.expect_page(timeout=8000) as pop:
                            loc.first.click()
                        p2 = pop.value
                        p2.wait_for_load_state("networkidle", timeout=30000)
                    except Exception:  # noqa: BLE001 - opened in the same tab or a modal instead
                        p2 = page
                        page.wait_for_timeout(5000)
                    host = urlparse(p2.url).hostname or ""
                    if host not in bse.ALLOWED_HOSTS:
                        item["pages"][label] = f"left BSE ({host}); not read"
                    else:
                        f = f"{slug(name)}_{slug(label)}.html"
                        open(os.path.join(OUT, f), "w", encoding="utf-8").write(p2.content())
                        txt = p2.inner_text("body")
                        item["pages"][label] = {"url": p2.url, "file": f,
                                                "mentionsApplications": bool(re.search(r"no\.?\s*of\s*applications?|applications?\s*received", txt, re.I))}
                    if p2 is not page:
                        p2.close()
                    else:
                        b.get(row["detailUrl"])
                    page.wait_for_timeout(int(b.min_interval * 1000))
            except Blocked as e:
                item["error"] = f"refused: {e}"
                report.append(item)
                break
            except Exception as e:  # noqa: BLE001
                item["error"] = f"{type(e).__name__}: {e}"[:300]
            report.append(item)
            print(json.dumps(item, ensure_ascii=False)[:400])
    json.dump(report, open(os.path.join(OUT, "report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 10)
