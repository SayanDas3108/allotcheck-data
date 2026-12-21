"""Investor rules shown in the app ("Before you apply", tax estimate): every value is read here from the official
document itself, never typed (owner, 21 Dec 2026: no hand-entered numbers in the published data).

For each rule: the document, the sentence that must be in it, and the wording shown, where {v} is the value found. A
sentence that isn't there, or that occurs with different values, gives no value: the rule is left out and the run fails
loudly (the watchdog then opens an issue). A document that can't be reached keeps what was read from it before, with
that date. rules/rules.json holds only the owner's switches.

Tax: the Income Tax Department's site refuses scripts (HTTP 403), so the rates come from the Finance Bill of the current
Union Budget and the holding period from the Budget memorandum that set it.
"""
import re
from datetime import date

SEBI = "https://www.sebi.gov.in/sebi_data/"
DOCS = {
    "faq": {"url": SEBI + "faqfiles/may-2025/1747290561386.pdf",
            "title": "SEBI FAQs on Issue of Capital and Disclosure Requirements (May 2025)"},
    "icdr": {"url": SEBI + "attachdocs/mar-2026/1774592300989.pdf",
             "title": "SEBI (Issue of Capital and Disclosure Requirements) Regulations, 2018, as amended up to 21 March 2026"},
    "gid": {"url": SEBI + "commondocs/mar-2020/Annexure%20PO_p.pdf",
            "title": "SEBI General Information Document for Investing in Public Offers"},
    "bill": {"url": "https://www.indiabudget.gov.in/doc/Finance_Bill.pdf", "title": "Finance Bill, {year} (Union Budget, Government of India)",
             "year": r"THE FINANCE BILL, (20\d\d)"},
    "memo": {"url": "https://www.indiabudget.gov.in/budget2024-25/doc/memo.pdf",
             "title": "Memorandum to the Finance (No. 2) Bill, 2024 (Union Budget, Government of India)"},
}
STALE_DAYS = 45      # a document not read for this long: the run says so loudly

_WORDS = {w: n for n, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_NUM = r"(\d[\d,]*(?:\.\d+)?|" + "|".join(_WORDS) + ")"
_AMT = _NUM[:-1] + r")\s*(lakhs?)?"

# key: (document, sentence, kind of value, wording, where in the document)
RULES = {
    "retailMaxInr": ("faq", r'“Retail individual investor” means an investor who applies or bids for securities for a value of not more than Rs\.? ?' + _AMT, "inr",
                     "Retail individual investors bid for a value of not more than {v}. Above that, an individual's bid counts as Non-Institutional (NII).", ""),
    "smeMinLots": ("icdr", r"minimum application size shall be " + _NUM + r" lots per application", "count",
                   "In an SME issue every application must be for at least {v} lots, and above {also}. SME issues have no separate retail category with smaller bids.", "Regulation 267(2)"),
    "cutoffRetailOnly": ("faq", r"“Cut-off” option is available for only retail individual investors", None,
                         "The 'cut-off' option is only for retail individual investors.", ""),
    "upiMaxInr": ("faq", r"The limit for an IPO application made by individual investors through UPI is Rs\.? ?" + _AMT, "inr",
                  "Individual investors can block money through UPI for applications up to {v}. For more, apply through net-banking ASBA with your bank.", ""),
    "ownUpi": ("faq", r"using third party UPI id or by any category of investors using a third party bank account will not be considered valid", None,
               "Use a UPI ID linked to a bank account in the applicant's own name. Applications made with a third-party UPI ID or bank account are rejected.", ""),
    "oneApplicationPerBankAccount": ("faq", r"Only one application can be made from a bank account in a Public Issue", None,
                                     "Only one application can be made from a bank account in a public issue.", ""),
    "demat": ("faq", r"only in demat mode hence it is mandatory to have demat account", None,
              "Shares from an IPO are credited only to a demat account, so each application needs the applicant's own demat account.", ""),
    "mandateBy": ("faq", r"can be acted upon before (\d\d:\d\d [ap]m) on T working day i\.e\. closure of the issue day", "time",
                  "Accept the UPI mandate in your UPI app before {v} on the issue's closing day; requests not acted on by then lapse.", ""),
    "niiSplitInr": ("icdr", r"applicants with application size of more than two lakh rupees and up to " + _AMT + r" rupees", "inr",
                    "Non-Institutional bids are split at {v}: sNII up to it, bNII above it. The issue's offer document (Offer Structure) gives the exact split for that IPO.", "Regulation 32(3A)"),
    "multipleBids": ("gid", r"Bids bearing the same PAN may be treated as multiple Bids by a Bidder and may be rejected", None,
                     "One PAN may apply only once in a category; multiple bids from one PAN in the same category can all be rejected.", "section 4.1.4.2"),
    "fundsBlocked": ("faq", r"Transaction will be declined in case the account has insufficient funds\. The application shall be treated as invalid", None,
                     "Keep the money in the bank account until the allotment: the amount stays blocked until the allotment is finalised, then only the amount for the allotted shares is debited "
                     "and the rest is unblocked. If the balance is too low when you accept the block request, the application is invalid.", ""),
    "stcgRatePct": ("bill", r"short-term capital gains referred to in section 196 of the said Act " + _NUM + "%", "pct",
                    "Short-term capital gains on listed equity shares sold on a recognised stock exchange (STT paid) are taxed at {v}, plus surcharge and cess.", ""),
    "ltcgRatePct": ("bill", r"long-term capital gains referred to in section 198 of the said Act exceeding ₹ ?[\d,]+ " + _NUM + "%", "pct",
                    "Long-term capital gains on listed equity shares (STT paid) above the yearly exemption are taxed at {v}, plus surcharge and cess.", ""),
    "ltcgExemptInr": ("bill", r"long-term capital gains referred to in section 198 of the said Act exceeding ₹ ?" + _AMT, "inr",
                      "Long-term capital gains on listed equity shares are tax-free up to {v} in a financial year (all such gains together).", ""),
    "ltcgHoldMonths": ("memo", r"For all listed securities, the holding period is proposed to be " + _NUM + " months", "count",
                       "Listed equity shares become long-term when held for more than {v} months.", ""),
    "cessPct": ("bill", r"“Health and Education Cess on income-tax”, calculated at the rate of " + _NUM + "(?:%| per cent)", "pct",
                "Health and Education Cess of {v} is added to the income tax (surcharge, if any, not included in this estimate).", ""),
}
# The second figure of the SME rule: "Provided that the minimum application size shall be above ₹2 lakhs."
_SME_ABOVE = re.compile(r"minimum application size shall be above ₹ ?" + _AMT, re.I)


def clean(text):
    """One line: no line breaks, plain hyphens, and without the amendment footnotes of SEBI's consolidated text
    ("489[two lots] per application490[:]" -> "two lots per application:")."""
    t = re.sub(r"[‐‑‒–]", "-", text)
    t = re.sub(r"\d{0,4}\[(?!\*)", "", t).replace("]", "")
    return re.sub(r"\s+", " ", t)


def number(s, lakh=None):
    n = _WORDS.get(s.lower())
    n = float(s.replace(",", "")) if n is None else float(n)
    n = n * 100000 if lakh else n
    return int(n) if n == int(n) else n


def inr(n):
    """200000 -> ₹2,00,000 (Indian digit groups)."""
    s = str(int(n))
    head, tail = s[:-3], s[-3:]
    head = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head)
    return "₹" + (head + "," if head else "") + tail


def _shown(v, kind):
    return {"inr": lambda: inr(v), "pct": lambda: f"{v}%", "time": lambda: v, "count": lambda: str(v)}[kind]() if kind else ""


def find(key, pages):
    """The rule as read from [pages] (cleaned text per page): {value, text, page, quote}. None when its sentence isn't
    there or says two different things."""
    _, sentence, kind, wording, _ = RULES[key]
    hits = [(n, m) for n, p in enumerate(pages, 1) for m in re.finditer(sentence, p, re.I)]
    if not hits:
        return None
    n, m = hits[0]
    v = None
    if kind:
        g = [x.groups() for _, x in hits]
        vals = {x[0] if kind == "time" else number(*x) for x in g}
        if len(vals) != 1:
            return None
        v = vals.pop()
    also = ""
    if "{also}" in wording:
        a = {number(*x.groups()) for p in pages for x in _SME_ABOVE.finditer(p)}
        if len(a) != 1:
            return None
        also = inr(a.pop())
    shown = re.sub(r"^0", "", v) if kind == "time" else _shown(v, kind)
    return {"value": None if kind == "time" else v, "text": wording.format(v=shown, also=also), "page": n, "quote": m.group(0)}


def in_force(doc, pages, today):
    """A Finance Bill of year Y counts from 1 April Y: until then its rates are a proposal."""
    pat = DOCS[doc].get("year")
    if not pat:
        return True, None
    m = re.search(pat, " ".join(pages[:4]), re.I)
    return (bool(m) and today >= date(int(m.group(1)), 4, 1)), m and m.group(1)


def read(get, pages_of, old=None, today=None):
    """Reads every document with [get](url) -> bytes. -> (state for data/rules_read.json, notes, bad)
    [bad]: something a person must look at (a sentence that changed, a document unread for STALE_DAYS)."""
    today = today or date.today()
    old = (old or {}).get("rules") or {}
    out, notes, bad = {}, [], []
    for doc, d in DOCS.items():
        keys = [k for k, r in RULES.items() if r[0] == doc]
        kept = {k: old[k] for k in keys if k in old and old[k].get("document") == d["url"]}
        try:
            pages = [clean(p) for p in pages_of(get(d["url"]))]
        except Exception as e:  # noqa: BLE001 - keep what was read before, with its date
            notes.append(f"{doc} not read ({type(e).__name__}: {str(e)[:80]})")
            out.update(kept)
            if len(kept) < len(keys) or min(r["read"] for r in kept.values()) < date.fromordinal(today.toordinal() - STALE_DAYS).isoformat():
                bad.append(f"{d['title'].split(' (')[0]}: not readable")
            continue
        ok, year = in_force(doc, pages, today)
        if not ok:
            notes.append(f"{doc}: {year or 'no year found'}, not in force yet")
            out.update(kept)
            if not kept:
                bad.append(f"{doc}: nothing in force")
            continue
        for k in keys:
            hit = find(k, pages)
            if hit is None:
                bad.append(f"{k}: its sentence is not in the document")
                continue
            if k in old and old[k].get("value") != hit["value"]:
                notes.append(f"{k}: {old[k].get('value')} -> {hit['value']}")
            where = RULES[k][4]
            src = d["title"].format(year=year) + (f", {where}" if where else "")
            out[k] = {"value": hit["value"], "text": hit["text"], "source": src, "url": d["url"], "document": d["url"],
                      "page": hit["page"], "quote": hit["quote"], "read": today.isoformat()}
    return {"rules": out}, notes, bad
