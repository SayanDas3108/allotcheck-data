"""MUFG Intime's public allotment page: it offers, per IPO, a "Basis Of Allotment" link to the registrar's own document.

Only documents of IPOs the page itself lists (now, or on an earlier run: data/mufg_ids.json) are opened. The numbers of
older IPOs are never guessed. The page fills its list by script, so it is opened in a headless browser once a run,
without a PAN; nothing is typed or submitted."""
import html as html_mod
import json
import os
import re

from .http import Blocked
from .normalize import nkey

PAGE = "https://in.mpms.mufg.com/Initial_Offer/public-issues.html"
_HOST = "in.mpms.mufg.com"


def options(html):
    """{number: company name} of the page's IPO list (not its NCD, rights or buyback entries)."""
    m = re.search(r'<select[^>]*id="ddlCompany".*?</select>', html, re.S | re.I)
    out = {}
    for num, text in re.findall(r'<option[^>]*value="(\d{4,7})"[^>]*>([^<]+)', m.group(0) if m else ""):
        name = re.match(r"\s*(.+?)\s*-\s*(?:SME\s+)?IPO\s*$", html_mod.unescape(text), re.I)
        if name:
            out[num] = name.group(1)
    return out


def document(num):
    """The address behind the page's "Basis Of Allotment" link."""
    return f"https://{_HOST}/Initial_Offer/PDF/{int(num)}/BasisOfAllotment.pdf"


def load(path):
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def remember(path, found, today):
    """Adds what the page lists today to the file; entries that left the page stay (their documents stay online)."""
    ids = load(path)
    for num, name in found.items():
        ids[num] = {"name": name, "first": (ids.get(num) or {}).get("first") or today}
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(ids, f, ensure_ascii=False, indent=1, sort_keys=True)
    return ids


def documents(ids, name):
    """Documents of the issue(s) with exactly this company name, newest first."""
    k = nkey(name)
    return [document(n) for n in sorted(ids, key=int, reverse=True) if nkey(ids[n]["name"]) == k]


def read_page(channel=None):
    """The page's HTML once its list is filled. A refusal raises Blocked."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, channel=channel or os.environ.get("PW_CHANNEL") or None)
        try:
            page = browser.new_page()
            r = page.goto(PAGE, wait_until="domcontentloaded", timeout=45000)
            if r and r.status in (401, 403, 429):
                raise Blocked(f"HTTP {r.status} from {_HOST}")
            page.wait_for_function("document.querySelectorAll('#ddlCompany option').length > 1", timeout=30000)
            return page.content()
        finally:
            browser.close()
