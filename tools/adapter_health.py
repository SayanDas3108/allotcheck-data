"""Daily health check of the registrar allotment pages the AllotCheck app fills (adapters/adapters.json).

For each registrar it loads the official allotment page ONCE, in a headless browser with the honest data-service user
agent, WITHOUT typing anything (no PAN, no captcha, no submit), and checks that:
  - the page answers (HTTP 2xx),
  - the IPO list loads (the company select has at least one IPO), and
  - the selectors the app needs on that first page exist.
A page GitHub can't reach (401/403/429, network error, timeout) is "unreachable": the app reads it on the phone, so no
issue is opened (rule: no routing around blocks). A page that loads but has lost a selector opens one needs-review
issue per registrar ("Adapter: <CODE> · needs review"), updated or closed by later runs.

Output: data/adapter_health.json. Usage: python tools/adapter_health.py [--issues]
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from allotdata.http import USER_AGENT  # noqa: E402

# Same URLs as the app's compiled Registrars.sites (hosts are never data). One load per page per run.
PAGES = {
    "KFIN": "https://ipostatus.kfintech.com/",
    "MUFG": "https://in.mpms.mufg.com/Initial_Offer/public-issues.html",   # linked from MUFG's homepage (13 Dec 2026)
    "BIGSHARE": "https://ipo.bigshareonline.com/IPO_Status.html",
    "SKYLINE": "https://www.skylinerta.com/ipo.php",
    "MAASHITLA": "https://maashitla.com/allotment-status/public-issues",
    "CAMEO": "https://ipostatus1.cameoindia.com/",
    "PURVA": "https://www.purvashare.com/investor-service/ipo-query",
}
# Selectors of the engine's hand-written adapters (KFIN/MUFG) and of Bigshare's page, which GitHub can't read today.
BUILT_IN = {
    "KFIN": {"company": ".MuiSelect-select", "listIsWidget": True, "pan": "#outlined-start-adornment"},
    "MUFG": {"company": "select#ddlCompany", "pan": "#txtStat, #demartNumber"},
    "BIGSHARE": {},
}
LABEL = "needs-review"
PREFIX = "Adapter: "
SUFFIX = " · needs review"
BLOCKED = (401, 403, 429)


def first_page_selectors(spec):
    """Selectors that must exist on the first page, before anything is picked (a later page isn't checked)."""
    need = {}
    if spec.get("company"):
        need["company"] = spec["company"]
    if spec.get("companyNavigates"):       # PAN box, captcha and submit are on the page after picking the IPO
        return need
    for k in ("panSelect", "pan", "captcha", "submit"):
        if spec.get(k):
            need[k] = spec[k]
    return need


def verdict(status, error, found, options, spec, text_len=1000):
    """Pure: one registrar's result from what the browser saw. found = {name: bool}, options = IPOs in the list,
    text_len = length of the page's visible text (0 = the page drew nothing here, e.g. it won't run headless)."""
    if error or status is None:
        return {"state": "unreachable", "reason": error or "no answer"}
    if status in BLOCKED:
        return {"state": "unreachable", "reason": f"HTTP {status} (read on the phone instead)"}
    if not 200 <= status < 300:
        return {"state": "broken", "reason": f"HTTP {status}"}
    missing = sorted(k for k, ok in found.items() if not ok)
    if missing and text_len < 50:
        return {"state": "unreachable", "reason": "the page drew nothing for this browser (read on the phone instead)"}
    if missing:
        return {"state": "broken", "reason": "selector not found: " + ", ".join(f"{k} = {spec.get(k)}" for k in missing)}
    if "company" in found and not spec.get("listIsWidget") and options < 1:
        return {"state": "broken", "reason": "the IPO list is empty"}
    return {"state": "ok", "reason": f"{options} IPOs listed" if not spec.get("listIsWidget") else "page and selectors present"}


def load_specs():
    with open(os.path.join(ROOT, "adapters", "adapters.json"), encoding="utf-8") as f:
        specs = json.load(f)["specs"]
    return {**BUILT_IN, **specs}


def probe(page, url, spec):
    status, error = None, None
    try:
        r = page.goto(url, wait_until="domcontentloaded", timeout=60000)
        status = r.status if r else None
        page.wait_for_timeout(5000)          # JS pages (React) render their list after load
    except Exception as e:                   # network error / timeout: unreachable from here
        error = f"{type(e).__name__}: {str(e).splitlines()[0][:160]}"
    found, options, text_len = {}, 0, 0
    if status and 200 <= status < 300:
        text_len = len((page.inner_text("body") or "").strip())
        for k, sel in first_page_selectors(spec).items():
            found[k] = page.locator(sel).count() > 0
        if found.get("company") and not spec.get("listIsWidget"):
            options = page.eval_on_selector(spec["company"], """s => s.options ? Array.from(s.options).filter(o =>
                o.value && o.value !== '0' && !/^\\s*(-+\\s*)?(select|choose)\\b/i.test(o.text)).length : 0""")
    return status, error, found, options, text_len


def run():
    from playwright.sync_api import sync_playwright
    specs = load_specs()
    out = {}
    with sync_playwright() as p:
        kw = {"channel": os.environ["ALLOTDATA_BROWSER_CHANNEL"]} if os.environ.get("ALLOTDATA_BROWSER_CHANNEL") else {}
        b = p.chromium.launch(headless=True, **kw)
        try:
            ctx = b.new_context(user_agent=USER_AGENT)
            for code, url in PAGES.items():
                spec = specs.get(code, {})
                page = ctx.new_page()
                status, error, found, options, text_len = probe(page, url, spec)
                page.close()
                out[code] = {"url": url, "status": status, **verdict(status, error, found, options, spec, text_len)}
                print(f"{code:10} {out[code]['state']:12} {out[code]['reason']}")
        finally:
            b.close()
    doc = {"checked": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "registrars": out}
    os.makedirs(os.path.join(ROOT, "data"), exist_ok=True)
    with open(os.path.join(ROOT, "data", "adapter_health.json"), "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1)
        f.write("\n")
    return doc


def gh(*args):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def issue_plan(results, open_titles):
    """Pure: which adapter issues to open (title → body) and which open ones to close."""
    want = {f"{PREFIX}{c}{SUFFIX}": (f"The health check loaded {r['url']} without any PAN and found a problem: "
                                     f"**{r['reason']}**.\n\nFix the selectors in `adapters/adapters.json`, run "
                                     f"`tools/sign_adapters.py`, and the app picks them up without an update. "
                                     f"This issue closes itself once the page checks out.")
            for c, r in results.items() if r["state"] == "broken"}
    close = [t for t in open_titles if t.startswith(PREFIX) and t not in want and
             results.get(t[len(PREFIX):-len(SUFFIX)], {}).get("state") == "ok"]
    return want, close


def sync_issues(results):
    gh("label", "create", LABEL, "--color", "d93f0b", "--description", "A section failed its automatic check", "--force")
    open_issues = json.loads(gh("issue", "list", "--label", LABEL, "--state", "open", "--limit", "500", "--json", "number,title,body"))
    mine = {i["title"]: i for i in open_issues if i["title"].startswith(PREFIX)}
    want, close = issue_plan(results, list(mine))
    for t, body in want.items():
        if t not in mine:
            gh("issue", "create", "--title", t, "--label", LABEL, "--body", body)
            print("opened:", t)
        elif mine[t]["body"].strip() != body.strip():
            gh("issue", "edit", str(mine[t]["number"]), "--body", body)
    for t in close:
        gh("issue", "close", str(mine[t]["number"]), "--comment", "The page and its selectors check out again. Closed by the health check.")
        print("closed:", t)


if __name__ == "__main__":
    doc = run()
    if "--issues" in sys.argv:
        sync_issues(doc["registrars"])
