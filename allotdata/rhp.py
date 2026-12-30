"""Pre-fill values from a Red Herring Prospectus (RHP) PDF, for a human to review before publishing.

Nothing extracted here is published automatically. Every function works on plain page text so it can be
unit-tested without a PDF; `extract_bytes` is the thin PyMuPDF wrapper.

Money in the output is ₹ crore (RHPs use ₹ million or ₹ lakh: 1 crore = 10 million = 100 lakh).
"""
import re

NUM = r"\(?-?\d{1,3}(?:,\d{2,3})*(?:\.\d+)?\)?|\(?-?\d+(?:\.\d+)?\)?"
_NUM_RE = re.compile(rf"^(?:₹\s*)?({NUM})$")

REGISTRAR_CODES = [
    (r"kfin", "KFIN"),
    (r"mufg\s*intime|link\s*intime", "MUFG"),
    (r"bigshare", "BIGSHARE"),
    (r"cameo", "CAMEO"),
    (r"skyline", "SKYLINE"),
    (r"maashitla", "MAASHITLA"),
    (r"purva", "PURVA"),
]

FIN_ROWS = {
    "revenue": r"^(?:total )?revenue from operations",
    "pat": r"^(restated )?(net )?profit\s*(/\s*\(loss\))?\s*(after tax )?for the (period|year)|^(restated )?(net )?profit\s*(/\s*\(loss\))?\s*after tax|^profit for the (period|year)",
    "assets": r"^total assets$",
    "netWorth": r"^net ?worth|^total equity$",
    "borrowings": r"^total borrowings",
}

_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
_DATE = re.compile(rf"\b({_MONTHS})\s+(\d{{1,2}}),\s*(\d{{4}})", re.I)
_FISCAL = re.compile(r"\b(?:fiscal|financial year|fy)\s*(?:year\s*)?(\d{4}|\d{2})\b", re.I)
_DASH = {"-", "–", "—", "nil", "NIL"}


def to_number(tok: str):
    """'1,234.50' -> 1234.5, '(699.72)' -> -699.72, '2433.03' -> 2433.03; anything else -> None."""
    t = tok.strip().replace("₹", "").strip()
    m = _NUM_RE.match(t)
    if not m:
        return None
    raw = m.group(1)
    neg = raw.startswith("(") and raw.endswith(")")
    raw = raw.strip("()").replace(",", "")
    try:
        v = float(raw)
    except ValueError:
        return None
    return -v if neg else v


def unit_factor(text: str):
    """Multiplier from the table's stated unit to ₹ crore, or None if no unit is stated."""
    t = text.lower()
    if re.search(r"(₹|rs\.?|inr)\s*(in\s*)?millions?|in\s*(₹|rs\.?|inr)?\s*millions?|million", t):
        return 0.1
    if re.search(r"lakhs?|lacs?", t):
        return 0.01
    if re.search(r"crores?", t):
        return 1.0
    return None


def _label_for(month: str, year: int, stub: bool) -> str:
    m = month.lower()
    yy = year % 100
    if m == "march":
        return f"FY{yy:02d}"
    nxt = (year + 1) % 100
    return {"september": f"H1 FY{nxt:02d}", "december": f"9M FY{nxt:02d}", "june": f"Q1 FY{nxt:02d}"}.get(m, f"{month.title()[:3]} {year}")


_MONTH_NO = {m: k + 1 for k, m in enumerate(_MONTHS.split("|"))}
# Column-header dates as RHPs print them: "June 30, 2026", "31st March 2026", "31 March, 2026", "30-06-2026".
_ANY_DATE = re.compile(rf"\b(?:(?P<m1>{_MONTHS})\s+(?P<d1>\d{{1,2}}),?\s*(?P<y1>\d{{4}})"
                       rf"|(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<m2>{_MONTHS}),?\s*(?P<y2>\d{{4}})"
                       rf"|(?P<d3>\d{{1,2}})[-./](?P<n3>\d{{1,2}})[-./](?P<y3>20\d{{2}}))\b", re.I)
_MONTH_NAMES = _MONTHS.split("|")


def _period_labels(lines):
    """Ordered period labels from a table header, e.g. ['H1 FY27', 'H1 FY26', 'FY26', 'FY25', 'FY24']."""
    head = " ".join(lines[:45])
    # The header ends where the rows start. "Income" alone is not enough: headings say "(including other
    # comprehensive income)" above the dates.
    cut = re.search(r"\brevenue\s+from\s+operations\b", head, re.I)
    if not cut:
        first = _ANY_DATE.search(head)
        cut = re.search(r"\b(assets|income)\b", head[first.end():] if first else head, re.I)
        if cut and first:
            head = head[:first.end() + cut.start()]
            cut = None
    if cut:
        head = head[:cut.start()]
    labels = []
    for m in _ANY_DATE.finditer(head):
        if m.group("m1"):
            month, year = m.group("m1"), int(m.group("y1"))
        elif m.group("m2"):
            month, year = m.group("m2"), int(m.group("y2"))
        else:
            n = int(m.group("n3"))
            if not 1 <= n <= 12:
                continue
            month, year = _MONTH_NAMES[n - 1], int(m.group("y3"))
        labels.append(_label_for(month, year, False))
    # "Three months ended June 30, 2026 | June 30, 2025 | Fiscal 2026 | 2025 | 2024": bare years after "Fiscal".
    rest = _ANY_DATE.sub(" ", head)
    fy = re.search(r"\b(?:fiscal|financial\s+year)\b", rest, re.I)
    if fy:
        for y in re.findall(r"\b(20\d{2})\b", rest[fy.start():]):
            labels.append(f"FY{int(y) % 100:02d}")
    if not labels:
        for m in _FISCAL.finditer(head):
            y = int(m.group(1)); y = y if y > 100 else 2000 + y
            labels.append(f"FY{y % 100:02d}")
    # keep order, drop exact repeats (headers sometimes repeat on wrapped lines)
    out = []
    for l in labels:
        if l not in out:
            out.append(l)
    return out


def _values_after(lines, i, n):
    """n numbers after line i (same line tail, then following lines). '-' counts as an empty cell (None).
    Allows the label to wrap onto up to two more lines before the numbers start."""
    vals = []
    tail = re.sub(r"^[^\d(\-–—]*", "", lines[i]) if re.search(r"\d", lines[i]) else ""
    for tok in tail.split():
        v = to_number(tok)
        if v is not None or tok in _DASH:
            vals.append(v)
    wrapped = 0
    j = i + 1
    while len(vals) < n and j < len(lines):
        ln = lines[j]
        v = to_number(ln)
        toks = ln.split()
        if v is not None or ln in _DASH or ln.lower() in _DASH:
            vals.append(v)
        elif len(toks) > 1 and all(to_number(t) is not None or t in _DASH for t in toks):
            vals.extend(to_number(t) for t in toks)
        elif re.search(r"[A-Za-z]{2,}", ln):
            if vals or wrapped >= 2:
                break
            wrapped += 1
        j += 1
    return vals if len(vals) >= n else None


_ENUM = re.compile(r"^(?:\(?[a-z]\)|\(?[ivx]+\)|[ivx]+\.|[a-z]\.|\d+\.|\(\d+\))\s+", re.I)


def _rows(lines, rx, n):
    """Rows whose label matches rx. Labels may start with "(a)", "I." or "1." and may wrap over up to three lines."""
    out = []
    for i, ln in enumerate(lines):
        label = _ENUM.sub("", re.sub(r"\s+", " ", ln).strip())
        two = label + " " + lines[i + 1].strip() if i + 1 < len(lines) else None
        three = two + " " + lines[i + 2].strip() if two is not None and i + 2 < len(lines) else None
        if rx.search(label) or (two and rx.search(two)) or (three and rx.search(three)):
            v = _values_after(lines, i, n)
            if v:
                out.append(v[:n])
    return out


def find_summary_pages(pages):
    """Indexes of pages holding a short summary financial table (revenue, net worth, borrowings on one page)."""
    hits = []
    for i, t in enumerate(pages[:200]):
        u = t.upper()
        if re.search(r"SUMMARY (OF )?(RESTATED )?(CONSOLIDATED )?FINANCIAL (INFORMATION|STATEMENTS)|SUMMARY OF (THE )?FINANCIAL INFORMATION", u) \
                and re.search(r"REVENUE FROM OPERATIONS", u) and re.search(r"NET ?WORTH|TOTAL BORROWINGS", u):
            hits.append(i)
    return hits


def parse_financial_table(text: str):
    """A short summary table on one page -> {'unitFactor', 'periods'} in ₹ crore, or None."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    labels = _period_labels(lines)
    if not labels:
        return None
    factor = unit_factor(text) or 0.1
    n = len(labels)
    values = {}
    for field, pat in FIN_ROWS.items():
        rows = _rows(lines, re.compile(pat, re.I), n)
        if rows:
            values[field] = rows[0]
    if "revenue" not in values:
        return None
    return {"unitFactor": factor, "periods": _periods(labels, values, factor)}


def _periods(labels, values, factor):
    periods = []
    for k, lab in enumerate(labels):
        row = {"label": lab, "end": None}
        for f in FIN_ROWS:
            v = values.get(f)
            row[f] = round(v[k] * factor, 2) if v and v[k] is not None else None
        periods.append(row)
    return periods


def _flat(t: str) -> str:
    return re.sub(r"\s+", " ", t).upper()


# The summary statements' headings as RHPs print them (checked on 15 RHPs, Oct-Dec 2026): "Summary of restated
# consolidated statement of profit and loss", "SUMMARY RESTATED STATEMENT OF PROFIT AND LOSS", "Restated Consolidated
# Statement of Profit & Loss", "SUMMARY OF RESTATED CONSOLIDATED INFORMATION OF PROFIT AND LOSS", "Summary of the
# restated consolidated statements of profit and loss", ...
_STMT = (r"(?:SUMMARY\s+(?:OF\s+)?(?:THE\s+)?)?(?:RESTATED\s+)?(?:SUMMARY\s+)?(?:CONSOLIDATED\s+|STANDALONE\s+)?(?:SUMMARY\s+)?"
         r"(?:STATEMENTS?|INFORMATION)\s+OF\s+")
_PL_HEAD = re.compile(r"(?:SUMMARY|RESTATED)[^.]{0,60}?" + _STMT + r"(?:RESTATED\s+)?(?:CONSOLIDATED\s+)?PROFIT\s*(?:AND|&)\s*LOSS"
                      r"|SUMMARY\s+(?:STATEMENT\s+)?OF\s+(?:RESTATED\s+)?(?:CONSOLIDATED\s+)?PROFIT\s*(?:AND|&)\s*LOSS")
_BS_HEAD = re.compile(r"(?:SUMMARY|RESTATED)[^.]{0,60}?" + _STMT + r"(?:RESTATED\s+)?(?:CONSOLIDATED\s+)?ASSETS\s*(?:AND|&)\s*LIABILITIES"
                      r"|SUMMARY\s+(?:STATEMENT\s+)?OF\s+(?:RESTATED\s+)?(?:CONSOLIDATED\s+)?ASSETS\s*(?:AND|&)\s*LIABILITIES")


def parse_restated_summary(pages):
    """'Summary of assets and liabilities' + 'Summary of profit and loss' pages (restated, ₹ million usually)."""
    pl = next((i for i, t in enumerate(pages[:250]) if _PL_HEAD.search(_flat(t)[:400]) and not re.search(r"PRO\s*FORMA", _flat(t)[:400])
               and re.search(r"revenue\s+from\s+operations", t, re.I)), None)
    bs = next((i for i, t in enumerate(pages[:250]) if _BS_HEAD.search(_flat(t)[:400]) and not re.search(r"PRO\s*FORMA", _flat(t)[:400])
               and re.search(r"total\s+(assets|equity)", t, re.I)), None)
    if pl is None:
        return None
    pl_lines = [ln.strip() for ln in pages[pl].splitlines() if ln.strip()]
    labels = _period_labels(pl_lines)
    if not labels:
        return None
    n = len(labels)
    factor = unit_factor(pages[pl]) or 0.1
    values = {}
    rev = _rows(pl_lines, re.compile(FIN_ROWS["revenue"], re.I), n)
    if rev:
        values["revenue"] = rev[0]
    pat_rows = _rows(pl_lines, re.compile(r"^restated (net )?profit\s*/?\s*(\(loss\))?\s*after tax|^(restated )?profit\s*(/\s*\(loss\))?\s*for the (period|year)", re.I), n)
    if pat_rows:
        values["pat"] = pat_rows[0]
    if bs is not None:
        bs_text = pages[bs] + "\n" + (pages[bs + 1] if bs + 1 < len(pages) else "")
        bs_lines = [ln.strip() for ln in bs_text.splitlines() if ln.strip()]
        bfactor = unit_factor(pages[bs]) or factor
        scale = bfactor / factor
        def pick(rx):
            r = _rows(bs_lines, re.compile(rx, re.I), n)
            return [None if v is None else v * scale for v in r[0]] if r else None
        values["assets"] = pick(r"^total assets$")
        values["netWorth"] = pick(r"^net ?worth|^total equity$")
        borrow = _rows(bs_lines, re.compile(r"^-?\s*borrowings$", re.I), n)
        if borrow:
            values["borrowings"] = [sum((r[k] or 0) for r in borrow) * scale for k in range(n)]
    if "revenue" not in values:
        return None
    return {"unitFactor": factor, "periods": _periods(labels, values, factor), "pages": [pl + 1] + ([bs + 1] if bs is not None else [])}


REGISTRAR_NAMES = {
    "KFIN": "KFin Technologies Limited",
    "MUFG": "MUFG Intime India Private Limited",
    "BIGSHARE": "Bigshare Services Private Limited",
    "CAMEO": "Cameo Corporate Services Limited",
    "SKYLINE": "Skyline Financial Services Private Limited",
    "MAASHITLA": "Maashitla Securities Private Limited",
    "PURVA": "Purva Sharegistry (India) Private Limited",
}
_NOT_A_REGISTRAR = re.compile(r"capital|financial|securities|advisor|bank|merchant|markets|wealth|broking", re.I)


def parse_registrar(text: str, lead_managers=()):
    """The registrar named in the cover block "REGISTRAR TO THE OFFER" (up to the bid programme).

    Cover tables put header cells ("NAME AND LOGO OF THE REGISTRAR", "CONTACT PERSON", ...) and line breaks inside
    the name, so the block is flattened first. A known registrar wins (earliest in the block); an unknown name is
    accepted only if it is not a lead manager and does not look like one. Otherwise None (the field stays hidden)."""
    for m in re.finditer(r"REGISTRAR TO THE (?:OFFER|ISSUE)", text):
        win = re.sub(r"\s+", " ", text[m.end():m.end() + 900])
        stop = re.search(r"BID\s*/\s*(?:OFFER|ISSUE)|ISSUE PROGRAMME|OFFER PROGRAMME", win, re.I)
        win = win[:stop.start()] if stop else win
        hits = [(h.start(), c) for rx, c in REGISTRAR_CODES for h in [re.search(rx, win, re.I)] if h]
        if hits:
            code = min(hits)[1]
            return REGISTRAR_NAMES[code], code
        lms = {re.sub(r"\W+", "", n).lower() for n in lead_managers}
        for name in re.findall(r"((?:[A-Z][A-Za-z&.,()]*\s){1,8}?(?:Private Limited|Limited))", win):
            name = name.strip()
            name = re.sub(r"^(?:(?:NAME|AND|LOGO|OF|THE|REGISTRAR|CONTACT|PERSON|TELEPHONE|E-MAIL|EMAIL)\s)+", "", name)
            if name and not _NOT_A_REGISTRAR.search(name) and re.sub(r"\W+", "", name).lower() not in lms:
                return name, "OTHER"
    return None, None


_LM_END = re.compile(r"\b(?:Private Limited|Limited|LLP)\b")
# A line that is only the tail of a name broken over two lines: "Private Limited", "Advisors Limited", "Limited#".
_LM_TAIL = re.compile(r"^(?:(?:Advisors|Securities|Brokers|Company|Capital|Services|Markets|Investment|Financial|Management|"
                      r"Wealth|India|\(India\)|Private)\s+){0,3}(?:Limited|LLP)\b")
_LM_HEADER = re.compile(r"\b(?:NAME|LOGO|TELEPHONE|CONTACT|E-?MAIL|BRLMS?|BOOK RUNNING)\b", re.I)
_LM_GENERIC = {"advisors", "securities", "brokers", "company", "capital", "services", "markets", "private", "india"}


def _lm_name(n):
    """A lead manager's name, or None for a fragment ("Private Limited", "Advisors Limited") or a stray line."""
    n = re.sub(r"\s+", " ", n).strip(" ,;#*)")
    core = [w for w in n.split() if w not in ("Private", "Limited", "LLP")]
    if not core or all(w.lower() in _LM_GENERIC for w in core) or "@" in n or len(n) > 100:
        return None
    return n


def _lm_nameish(line):
    """A line that can be the start of a name broken over several lines: short, capitalised, no contact or header text."""
    return (bool(line) and (line[:1].isupper() or line[:1] == "(") and len(line.split()) <= 5 and not re.search(r"[:@\d/]", line)
            and not _LM_HEADER.search(line) and not _LM_END.search(line))


def _lm_lines(block):
    """The block's lines with names broken over several lines joined again ("Citigroup Global Markets India" + "Private
    Limited", "Anand" + "Rathi" + "Advisors" + "Limited"), and "(formerly known as ...)" dropped. A tail ("Private
    Limited", "Advisors Limited", "Limited") takes up to 4 name-like lines right above it, stopping at a blank line, a
    contact line or a header cell."""
    block = re.sub(r"\(\s*formerly[^)]*\)", " ", block, flags=re.I | re.S)
    out = []
    for line in (l.strip() for l in block.splitlines()):
        if line and _LM_TAIL.match(line):
            head = []
            while out and len(head) < 4 and _lm_nameish(out[-1]):
                head.insert(0, out.pop())
            out.append(" ".join(head + [line]))
        else:
            out.append(line)
    return out

def parse_lead_managers(cover: str):
    block = re.search(r"BOOK RUNNING LEAD MANAGERS?(.*?)REGISTRAR TO THE (?:OFFER|ISSUE)", cover, re.S)
    if not block:
        return []
    out = []
    for line in _lm_lines(block.group(1)):
        for n in re.findall(r"([A-Z][A-Za-z&.,() ]{2,80}?(?:Private Limited|Limited|LLP))", line):
            n = _lm_name(n)
            if n and n not in out and len(out) < 12:
                out.append(n)
    return out

def parse_exchanges(cover: str):
    """The exchanges the cover says the shares are "proposed to be listed on": ["BSE", "NSE"], ["BSE"] (BSE SME) or
    ["NSE"] (NSE Emerge). Read from the sentence itself (up to its full stop), so an "in-principle approval" from an
    exchange elsewhere on the page doesn't count. [] when the cover doesn't say."""
    flat = re.sub(r"\s+", " ", cover)
    m = re.search(r"proposed to be listed on (.{0,400}?)(?:\.\s|\.$)", flat, re.I)
    if not m:
        return []
    s = m.group(1)
    if re.fullmatch(r"(?:the )?stock exchanges?", s.strip(), re.I):
        # "proposed to be listed on the Stock Exchanges." -> the definition right after names them
        s = flat[m.end():m.end() + 400]
        s = s[:re.search(r"(?:\.\s)", s).start()] if re.search(r"\.\s", s) else s
    out = []
    if re.search(r"\bBSE\b|Bombay Stock Exchange", s):
        out.append("BSE")
    if re.search(r"\bNSE\b|National Stock Exchange|EMERGE", s, re.I):
        out.append("NSE")
    return out


def parse_face_value(cover: str):
    m = re.search(r"face value of ₹\s*(\d+(?:\.\d+)?)\s*each", cover, re.I)
    return float(m.group(1)) if m else None


_AMT = r"AGGREGATING (?:UP )?TO ₹\s*([\d,]+(?:\.\d+)?)\s*[*^#]*\s*(MILLION|LAKHS?|CRORES?)"
_UNIT = {"million": 0.1, "lakh": 0.01, "lakhs": 0.01, "crore": 1.0, "crores": 1.0}


_CELL = re.compile(r"Not applicable|(?:up to )?(?:[\d,]+|\[\s*[●•]?\s*\])\s*[*^#]*\s*Equity Shares.{0,260}?aggregating (?:up )?to\s*₹\s*"
                   r"([\d,]+(?:\.\d+)?|\[\s*[●•]?\s*\])\s*[*^#]*\s*(million|lakhs?|crores?)", re.I)


def _details_table(flat):
    """The cover's "DETAILS OF THE ISSUE/OFFER TO THE PUBLIC" table: Fresh Issue | Offer for Sale | Total cells, each
    "Not applicable" or "N Equity Shares ... aggregating to ₹ X million". -> (fresh, ofs, total) in ₹ crore; 0.0 for
    "Not applicable", None for a placeholder or a missing cell."""
    m = re.search(r"DETAILS OF (?:THE )?(?:ISSUE|OFFER)(?: TO (?:THE )?PUBLIC)?(?! FOR SALE)\b", flat, re.I)
    if not m:
        return None
    tail = flat[m.end():m.end() + 1800]
    # The row starts with its type, right before the first cell (the header row names the same words without cells).
    kind = re.search(r"(Fresh Issue and Offer for Sale|Fresh Issue \+ Offer for Sale|Offer for Sale|Fresh Issue)\s+"
                     r"(?=Not applicable|(?:up to )?(?:[\d,]+|\[\s*[●•]?\s*\])\s*[*^#]*\s*Equity)", tail, re.I)
    if not kind:
        return None
    cells = []
    for c in _CELL.finditer(tail[kind.end():]):
        if c.group(0).lower() == "not applicable":
            cells.append(0.0)
        else:
            v = to_number(c.group(1)) if "[" not in c.group(1) else None
            cells.append(round(v * _UNIT[c.group(2).lower()], 2) if v is not None else None)
        if len(cells) == 3:
            break
    k = kind.group(1).lower()
    if k == "fresh issue":                       # no OFS column value needed
        fresh = cells[0] if cells else None
        return fresh, 0.0, fresh
    if k == "offer for sale":
        ofs = next((c for c in cells if c), None)
        return 0.0, ofs, ofs
    if len(cells) >= 2:
        f, o = cells[0], cells[1]
        t = cells[2] if len(cells) > 2 else None
        # The total cell can be unreadable ("20,923,52 0 Equity Shares") so the next match comes from a later table.
        if f is not None and o is not None and (t is None or abs(f + o - t) > max(0.02 * (f + o), 0.5)):
            t = round(f + o, 2)
        return f, o, t
    return None


_AMT = r"AGGREGATING (?:UP )?TO ₹\s*([\d,]+(?:\.\d+)?)\s*[*^#]*\s*(MILLION|LAKHS?|CRORES?)"
_UNIT = {"million": 0.1, "lakh": 0.01, "lakhs": 0.01, "crore": 1.0, "crores": 1.0}


def parse_issue(cover: str):
    """Fresh issue / offer for sale amounts in ₹ crore when the document states them (often '[●]' in an RHP until
    pricing). First the cover's "Details of the issue to the public" table, else the cover's own sentence:
    "FRESH ISSUE OF UP TO 7,215,007 EQUITY SHARES ... AGGREGATING UP TO ₹ 5,000.00 MILLION", "OFFER FOR SALE (THE
    “OFFER FOR SALE”) OF ...", or a fresh issue only: "PUBLIC OFFER OF 2,70,00,000 EQUITY SHARES ... AGGREGATING TO
    ₹ 17,550 LAKHS (“THE ISSUE”)" (RHPs and Prospectuses, Oct-Dec 2026)."""
    flat = re.sub(r"\s+", " ", cover)
    tab = _details_table(flat)
    if tab and tab[0] is not None and tab[1] is not None:
        f, o, t = tab
        return {"freshCr": f, "ofsCr": o, "totalCr": t if t is not None else round(f + o, 2)}

    def amount(rx):
        m = re.search(rx + r"(?:UP TO )?(?:[\d,]+|\[\s*[●•]?\s*\])\s*[*^#]*\s*EQUITY SHARES.{0,400}?" + _AMT, flat, re.I)
        if not m:
            return None
        v = to_number(m.group(1))
        return round(v * _UNIT[m.group(2).lower()], 2) if v is not None else None
    fresh = amount(r"FRESH ISSUE OF ")
    ofs = amount(r"OFFER FOR SALE (?:\(THE [^)]{0,40}\) )?OF ")
    has_ofs = re.search(r"OFFER FOR SALE (?:\(THE [^)]{0,40}\) )?OF (?:UP TO )?(?:[\d,]|\[)", flat, re.I)
    has_fresh = re.search(r"FRESH ISSUE OF (?:UP TO )?(?:[\d,]|\[)", flat, re.I)
    if fresh is None and not has_ofs:
        fresh = amount(r"\b(?:ISSUE|OFFER) OF ")                 # a fresh issue only: the whole issue is fresh
        if fresh is not None:
            ofs = 0.0
    elif ofs is not None and not has_fresh:
        fresh = 0.0                                             # an offer for sale only
    total = round(fresh + ofs, 2) if fresh is not None and ofs is not None else None
    return {"freshCr": fresh, "ofsCr": ofs, "totalCr": total}


_PLACEHOLDER = re.compile(r"^\[?\s*[●•]\s*\]?(\(\d\))*$")


_OBJ_HEAD = re.compile(r"^\s*(?:requirement of funds and |proposed |estimated )?(?:schedule of (?:implementation and )?)?"
                       r"(?:utili[sz]ation and deployment|utili[sz]ation|deployment) of (?:the )?net (?:issue |offer )?proceeds\s*:?\s*$",
                       re.I | re.M)
_OBJ_COLS = re.compile(r"amount|particulars|percentage|% of|^fiscal\s+\d{4}", re.I)


def parse_objects(pages):
    """Rows of the 'Utilisation of Net Proceeds' table: [{'text', 'amountCr'}]. amountCr is None while the RHP
    still shows a placeholder ([●]), e.g. for general corporate purposes.
    Headings seen: "Utilisation of Net Proceeds", "Requirement of Funds and Utilisation of Net Proceeds", "PROPOSED
    UTILISATION OF NET ISSUE PROCEEDS", "Estimated Utilization of Net Proceeds" (RHPs, Oct-Dec 2026). Every such
    heading is tried, in page order, until one has a readable table."""
    for idx, t in enumerate(pages):
        for m in _OBJ_HEAD.finditer(t):
            out = _objects_table(t[m.end():] + "\n" + (pages[idx + 1] if idx + 1 < len(pages) else ""), t)
            if out:
                return out[:12]
    # A single object with no table (NBFCs: "proposes to utilize the Net Proceeds from the Fresh Issue towards
    # augmenting our Company's Tier I capital base ... (“Object”)"): the object, no amount.
    for t in pages:
        m = re.search(r"proposes to utili[sz]e the Net Proceeds (?:from the Fresh Issue )?towards (.{10,300}?)\s*\(\s*[“\"]Object[”\"]\s*\)",
                      re.sub(r"\s+", " ", t), re.I)
        if m:
            text = m.group(1).strip().rstrip(",;")
            return [{"text": text[0].upper() + text[1:], "amountCr": None}]
    return []


def _objects_table(body, page):
    factor = unit_factor(body[:600]) or unit_factor(page) or 0.1
    lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
    start = next((k + 1 for k, ln in enumerate(lines[:12]) if _OBJ_COLS.search(ln)
                  and not _OBJ_COLS.search(lines[k + 1] if k + 1 < len(lines) else "")), None)
    if start is None:
        # A very wide header (Sillverton: eight columns, one word a line) hides the amount column: start at row "1.".
        start = next((k for k, ln in enumerate(lines[:60]) if re.match(r"^1\.(?:\s+[A-Za-z].*)?$", ln)), None)
        if start is None:
            return []
    # A many-line column header ("Total | estimated | cost | Estimated amount to be | funded from Net | Proceeds(1) |
    # Fiscal 2027"): the rows start at the first "1." when there is one before any amount.
    first_num = next((k for k in range(start, min(len(lines), start + 60)) if _cell_number(lines[k]) is not None), None)
    enum = next((k for k in range(start, min(len(lines), start + 60)) if re.match(r"^(?:1\.|\(i\)|i\.)(?:\s+[A-Za-z].*)?$", lines[k])), None)
    header = " ".join(lines[:start if enum is None or (first_num is not None and enum >= first_num) else enum])
    if enum is not None and (first_num is None or enum < first_num):
        start = enum
    # Several amount columns where the first is the total cost, not the part paid from the Net Proceeds: an amount is
    # kept only when the row's first two figures agree (otherwise the column can't be told apart: hidden).
    multi = bool(re.search(r"total\s+estimated", header, re.I) and re.search(r"from\s+(?:the\s+)?net\s+proceeds", header, re.I))
    out, buf = [], []
    k = start
    end = min(len(lines), start + 80)
    while k < end:
        ln = lines[k]
        k += 1
        # A footnote marker on its own line ("(2)") starts the notes: to_number would read it as -2.
        if re.match(r"^\(\d\)", ln):
            break
        if ln.lower() in ("nil", "-", "–", "—"):              # an empty cell of another column
            continue
        if _OBJ_HEAD.match(ln) or re.match(r"^(?:proposed\s+)?schedule of (?:implementation|deployment)", ln, re.I):
            break                                               # the next table (deployment schedule) starts
        if re.match(r"^(?:total\s+)?(?:net|gross)\s+proceeds\b|^(?:grand\s+)?total\b", ln, re.I) and _cell_number(ln) is None:
            # The total row: a label still waiting for its amount ("General corporate purposes" at [●]) is kept.
            _add_object(out, buf, None, factor)
            break
        # The table's header repeated at the top of the next page.
        if re.search(r"^(sr\.?|no\.|particulars|estimated amount|amount)\b", ln, re.I) and to_number(ln) is None:
            buf = []
            continue
        ph = re.match(r"^(.*?)\s*\[\s*[●•]\s*\][*^#]*(?:\(\d\))*$", ln)
        if ph and ph.group(1) and re.search(r"[A-Za-z]{3}", ph.group(1)):   # "General corporate purposes^ [●]"
            buf.append(ph.group(1))
            ln = "[●]"
        v = _cell_number(ln)
        if v is not None and v < 0:
            continue
        if v is not None or _PLACEHOLDER.match(ln):
            row = [v]
            while k < end:
                nxt = lines[k]
                toks = nxt.split()
                if _cell_number(nxt) is not None or nxt.lower() in ("nil", "-", "–", "—"):
                    row.append(_cell_number(nxt))
                elif len(toks) > 1 and all(_cell_number(t) is not None or t.lower() in ("nil", "-") for t in toks):
                    row.extend(_cell_number(t) for t in toks)      # "1,134.63 1,690.97": two cells on one line
                else:
                    break
                k += 1
            amount = v
            if multi and v is not None and not (len(row) > 1 and row[1] is not None and abs(row[1] - v) < 0.005):
                amount = None
            _add_object(out, buf, amount, factor)
            buf = []
        else:
            buf.append(ln)
            # Labels wrap one or two words a line in narrow columns: stop on length, not on line count.
            if len(buf) > 16 or len(" ".join(buf)) > 320:
                break
    return out


def _add_object(out, buf, v, factor):
    text = " ".join(buf).strip()
    text = re.sub(r"^\((?:₹|rs\.?|inr|in)[^)]{0,20}\)\s*", "", text, flags=re.I)   # "(₹ million)" left from the header
    # Header words left over: "Percentage of Net | Proceeds (%)", "Proceeds (in ₹ million) (%)"
    text = re.sub(r"^(?:net\s+)?proceeds\s*(?:\((?:in\s+)?₹[^)]*\)\s*)?(?:\(%\)\s*)?", "", text, flags=re.I)
    text = re.sub(r"\s*\[\s*[●•]?\s*\]?[*^#]*$", "", text)                        # "General corporate purposes^ [●]*"
    text = re.sub(r"^(?:\d+\.|\([ivx]+\)|[ivx]+\.)\s*", "", text, flags=re.I)
    text = re.sub(r"(\s*\(\d\))+\s*$", "", text).strip()
    text = re.sub(r"[#*^]+$", "", text).strip()
    # "a. Our wholly-owned Subsidiaries ..." rows split the row above: counting them would count it twice.
    if re.match(r"^(?:[a-z][.)]|\([a-z]\))\s", text):
        return
    # "... towards: (a) Captive Power Plant;" the row is split into parts: keep the object, not the first part's amount.
    cut = re.search(r"\s\(a\)\s", text)
    if cut:
        text, v = text[:cut.start()].rstrip(" :;,"), None
    if 5 <= len(text) <= 300:
        out.append({"text": text, "amountCr": round(v * factor, 2) if v is not None else None})


def _cell_number(ln: str):
    """An amount cell: '329.24', '329.24*', 'Up to 45.00', '1,234.50(1)'. A bare '1.' row number is not one."""
    t = re.sub(r"(?:\*+|\^+|#+|(?:\(\d\))+)$", "", ln.replace("Up to", "").strip()).strip()
    if re.fullmatch(r"\d{1,2}\.?", t):
        return None
    return to_number(t)


# ---------------- Contacts, reservation, strengths and risks (drafts for review) ----------------

_TEL = r"(?:Tel(?:ephone)?\.?(?: No\.?)?|Phone)\s*:?\s*(\+?[\d][\d \-()/]{6,28}\d)"
_MAIL = r"E-?mail(?: ID)?\s*:?\s*([\w.+-]+@[\w-]+(?:\.[\w-]+)+)"
_WEB = r"Website\s*:?\s*((?:https?://)?(?:www\.)?[\w-]+(?:\.[\w-]+)+(?:/[^\s]*)?)"


def _clean(t):
    return re.sub(r"\s+", " ", t or "").strip(" ,;")


def _contact_after(text, start, span=700):
    win = text[start:start + span]
    tel = re.search(_TEL, win, re.I)
    mail = re.search(_MAIL, win, re.I)
    web = re.search(_WEB, win, re.I)
    site = web.group(1).rstrip(".,;") if web else None
    if site and not site.startswith("http"):
        site = "https://" + site
    return {"phone": _clean(tel.group(1)) if tel else None, "email": mail.group(1) if mail else None, "website": site}


def website_of(cover, name):
    """A website printed on the cover that carries the company's own name ("Glass Wall Systems" -> glasswallsystems.in),
    for covers whose contact block isn't read. Lead managers' and the registrar's sites never match."""
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in ("limited", "ltd", "the", "india", "of", "and", "private")]
    if not words:
        return None
    for host in re.findall(r"\bwww\.([\w-]+(?:\.[\w-]+)+)", cover.lower()):
        label = host.split(".")[0].replace("-", "")
        if (len(words[0]) >= 5 and label.startswith(words[0])) or (len(words) > 1 and label.startswith(words[0] + words[1][:4])):
            return "https://www." + host
    return None


def parse_company_contact(cover: str):
    """Registered office address, phone, e-mail and website from the RHP cover pages."""
    m = re.search(r"Registered (?:and Corporate )?Office\s*:\s*(.+?)\s*(?:Corporate Office\s*:|Contact Person|Tel(?:ephone)?\.?\s*:|E-?mail)", cover, re.I | re.S)
    if not m:
        return None
    out = {"address": _clean(m.group(1))[:300] or None}
    out.update(_contact_after(cover, m.end() - 20, 500))
    return out if any(out.values()) else None


def parse_registrar_contact(cover: str, name: str | None):
    """Phone, e-mail and website of the registrar, from its block on the cover pages."""
    if not name:
        return None
    key = re.escape(name.split("(")[0].strip()[:18])
    best = None
    for m in re.finditer(key, cover, re.I):
        c = _contact_after(cover, m.end(), 600)
        n = sum(v is not None for v in c.values())
        if best is None or n > best[0]:
            best = (n, c)
    return best[1] if best and best[0] else None


def parse_reservation(pages):
    """Category split from the 'Offer Structure' section: % of the net offer for QIB / NII / retail,
    the anchor share of the QIB portion and the employee reservation amount. Only kept when QIB+NII+retail = 100."""
    for idx, t in enumerate(pages):
        if not re.search(r"^\s*OFFER STRUCTURE\s*$", t, re.M):
            continue
        s = " ".join(" ".join(pages[k].split()) for k in range(idx, min(idx + 3, len(pages))))
        pct = re.findall(r"(?:not (?:less|more) than|up to)\s+(\d{1,2}(?:\.\d+)?)%\s+of\s+the\s+net\s+offer", s, re.I)[:3]
        if len(pct) < 3:
            continue
        q, n, r = (float(x) for x in pct)
        if abs(q + n + r - 100) > 0.01:
            continue
        a = re.search(r"up to\s+(\d{1,2})%\s+of\s+the\s+QIB Portion", s, re.I)
        e = re.search(r"Employee Reservation Portion of up to .{0,120}?aggregating up to ₹\s*([\d,]+(?:\.\d+)?)\s*(million|lakhs?|crores?)", s, re.I)
        emp = None
        if e:
            v = to_number(e.group(1))
            f = {"million": 0.1, "lakh": 0.01, "lakhs": 0.01, "crore": 1.0, "crores": 1.0}[e.group(2).lower()]
            emp = round(v * f, 2) if v is not None else None
        return {"qibPct": q, "niiPct": n, "retailPct": r, "anchorOfQibPct": float(a.group(1)) if a else None, "employeeCr": emp}
    return None


def _short(t, n):
    t = _clean(t)
    if len(t) <= n:
        return t
    cut = t[:n].rsplit(" ", 1)[0].rstrip(",;:")
    return cut + "…"


def _first_sentence(t, n=180):
    t = _clean(t)
    m = re.match(r"(.+?[.;])(\s|$)", t)
    return _short(m.group(1) if m else t, n)


def rich_lines(doc, first=0, last=None):
    """[(page, text, style)] with style 'bi' (bold italic), 'b', 'i' or 'n', from a PyMuPDF document."""
    out = []
    last = len(doc) if last is None else min(last, len(doc))
    for pno in range(first, last):
        for b in doc[pno].get_text("dict")["blocks"]:
            for ln in b.get("lines", []):
                spans = [sp for sp in ln["spans"] if sp["text"].strip()]
                if not spans:
                    continue
                bold = all("Bold" in sp["font"] or sp["flags"] & 16 for sp in spans)
                ital = all("Italic" in sp["font"] or "Oblique" in sp["font"] or sp["flags"] & 2 for sp in spans)
                style = "bi" if bold and ital else "b" if bold else "i" if ital else "n"
                out.append((pno + 1, "".join(sp["text"] for sp in spans).strip(), style))
    return out


def parse_strengths(pages, rich, max_n=6):
    """Strength headings (the RHP's 'Qualitative Factors' list, else the 'Our Strengths' headings) with the first
    sentence under each heading as a short detail. A DRAFT: the reviewer rewrites it in plain words before publishing."""
    titles = []
    for t in pages:
        m = re.search(r"Qualitative Factors(.+?)(?:For further details|Quantitative Factors)", t, re.S)
        if m:
            parts = re.split(r"\n\s*[•●▪◼]\s*\n?", "\n" + m.group(1))
            titles = [_clean(p) for p in parts[1:] if 10 <= len(_clean(p)) <= 300]
            if titles:
                break
    heads, cur = [], None
    on = False
    for _, text, style in rich:
        if not on:
            on = style.startswith("b") and re.fullmatch(r"(?:OUR )?(?:KEY |COMPETITIVE )?STRENGTHS", text.strip().upper()) is not None
            continue
        if style == "b" and text.isupper() and len(text) > 6:
            break  # next section (e.g. OUR STRATEGIES)
        if style == "bi":
            if cur and not cur[1]:
                cur[0] += " " + text  # heading wraps
            else:
                cur = [text, []]
                heads.append(cur)
        elif style == "n" and cur is not None and sum(len(x) for x in cur[1]) < 400:
            cur[1].append(text)
    detail = {}
    for h, body in heads:
        detail[_clean(h).lower()] = _first_sentence(" ".join(body))

    def words(x):
        return set(re.findall(r"[a-z]{4,}", x.lower()))

    out, used = [], set()
    for t in (titles or [_clean(h) for h, _ in heads])[:max_n]:
        free = [kv for kv in detail.items() if kv[0] not in used]
        best = max(free, key=lambda kv: len(words(kv[0]) & words(t)), default=None)
        d = None
        if best and len(words(best[0]) & words(t)) >= 2:
            used.add(best[0])
            d = best[1]
        title = re.sub(r"^Our\s+", "", t)
        out.append({"title": _short(title[:1].upper() + title[1:], 118), "detail": d})
    return out


def parse_risks(rich, max_n=6):
    """The first numbered risk factors: a shortened heading and the first sentence below it. A DRAFT for review."""
    out, head, body, num, on = [], [], [], None, False

    def flush():
        if num is not None and head:
            h = _clean(" ".join(head))
            cut = re.search(r",? (?:and|which|as) (?:any|this|such|these|it|could|may)\b", h)
            title = h[:cut.start()] if cut and cut.start() >= 30 else h
            out.append({"title": _short(title, 118), "detail": _first_sentence(" ".join(body)) if body else None})

    for _, text, style in rich:
        if not on:
            on = "RISK FACTORS" in text.upper() and style.startswith("b")
            continue
        m = re.match(r"^(\d{1,2})\.\s*(.*)$", text)
        if style in ("bi", "b") and m and (num is None or int(m.group(1)) == num + 1):
            flush()
            if len(out) >= max_n:
                return out
            num, head, body = int(m.group(1)), [m.group(2)] if m.group(2) else [], []
        elif num is not None and style in ("bi", "b") and not body:
            head.append(text)
        elif num is not None and style == "n" and sum(len(x) for x in body) < 400:
            body.append(text)
    flush()
    return out[:max_n]


def extract_pages(pages):
    """All pre-fill values from a list of page texts."""
    cover = "\n".join(pages[:4])
    result = {"registrar": None, "registrarCode": None, "leadManagers": parse_lead_managers(cover),
              "exchanges": parse_exchanges(cover),
              "faceValue": parse_face_value(cover), "issue": parse_issue(cover), "objects": parse_objects(pages),
              "financials": {"periods": []}, "warnings": []}
    for t in pages[:8]:
        name, code = parse_registrar(t, result["leadManagers"])
        if name:
            result["registrar"], result["registrarCode"] = name, code
            break
    for i in find_summary_pages(pages):
        tab = parse_financial_table(pages[i])
        if tab:
            result["financials"] = {"periods": tab["periods"]}
            result["financialsPage"] = i + 1
            if unit_factor(pages[i]) is None:
                result["warnings"].append("No unit found on the financial table; assumed ₹ million.")
            break
    if not result["financials"]["periods"]:
        tab = parse_restated_summary(pages)
        if tab:
            result["financials"] = {"periods": tab["periods"]}
            result["financialsPage"] = tab["pages"][0]
    if not result["financials"]["periods"]:
        result["warnings"].append("Summary financial table not found. Enter the figures by hand.")
    result["company"] = parse_company_contact(cover)
    result["closeDate"] = parse_close_date(cover)
    result["openDate"] = parse_open_date(cover)
    result["mandateEnd"] = parse_mandate_end(cover)
    # The bidding programme's closing times; the sentence may run over a page break.
    for i, t in enumerate(pages):
        if re.search(r"upload(?:ed)?\s+until", t, re.I):
            times = parse_close_times(t + "\n" + (pages[i + 1] if i + 1 < len(pages) else ""))
            if times:
                result["closeInstitutional"], result["closeIndividual"] = times
                result["closeTimesPage"] = i + 1
                break
    result["registrarContact"] = parse_registrar_contact(cover, result["registrar"])
    result["reservation"] = parse_reservation(pages)
    result["warnings"].append("Pre-filled by a script: check every value against the RHP before publishing.")
    return result


def extract_rich(pages, rich):
    """extract_pages plus the draft strengths / risks, which need the bold and italic styles."""
    result = extract_pages(pages)
    result["strengths"] = parse_strengths(pages, rich)
    result["risks"] = parse_risks(rich)
    if result["strengths"] or result["risks"]:
        result["warnings"].append("Strengths and risks are rough drafts taken from the RHP: rewrite each one in short, plain words.")
    return result


def extract_bytes(pdf: bytes):
    import fitz  # PyMuPDF

    doc = fitz.open(stream=pdf, filetype="pdf")
    pages = [p.get_text() for p in doc]
    # Strengths sit in 'Our Business', risks in the first part of 'Risk Factors': read styles only where needed.
    risk_start = next((i for i, t in enumerate(pages) if re.search(r"^\s*(SECTION [IVX]+:\s*)?RISK FACTORS\s*$", t, re.M) and i > 5), None)
    biz = next((i for i, t in enumerate(pages) if re.search(r"^\s*(OUR )?(KEY |COMPETITIVE )?STRENGTHS\s*$", t, re.M)), None)
    rich_r = rich_lines(doc, risk_start, risk_start + 8) if risk_start is not None else []
    rich_s = rich_lines(doc, biz, biz + 10) if biz is not None else []
    result = extract_pages(pages)
    result["strengths"] = parse_strengths(pages, rich_s)
    result["risks"] = parse_risks(rich_r)
    if result["strengths"] or result["risks"]:
        result["warnings"].append("Strengths and risks are rough drafts taken from the RHP: rewrite each one in short, plain words.")
    return result


_HEADINGS = {
    "financials": r"summary\s+(?:of\s+)?(?:restated\s+)?(?:consolidated\s+|standalone\s+)?financial\s+(?:information|statements?)"
                  r"|restated\s+(?:consolidated\s+|standalone\s+)?(?:summary\s+)?statement\s+of\s+(?:assets|profit)",
    "objects": r"objects\s+of\s+the\s+(?:offer|issue)",
    "strengths": r"(?:competitive\s+)?strengths",
    "risks": r"risk\s+factors",
    "reservation": r"(?:offer|issue)\s+structure|basis\s+for\s+(?:offer|issue)\s+price",
}


_PURE_OFS = re.compile(r"(?:our company|the company|we) will not receive (?:any (?:of the )?)?(?:the )?(?:offer )?proceeds", re.I)


def sections_in(pages):
    """-> (present, absent): sections whose heading is / is not in the document. "issue" counts as absent while the
    cover still shows "[●]" for the amounts (the RHP is filed before pricing); it is present once amounts are printed."""
    text = "\n".join(pages)
    present = [k for k, rx in _HEADINGS.items() if re.search(rx, text, re.I)]
    absent = [k for k in _HEADINGS if k not in present]
    # A pure offer for sale has no objects table: "Our Company will not receive any proceeds from the Offer".
    flat = re.sub(r"\s+", " ", text)
    # Mixed issues say "will not receive any proceeds from the Offer for Sale": only the sale part, so not pure OFS.
    if "objects" in present and any(not re.search(r"sale|selling", flat[m.end():m.end() + 80], re.I) for m in _PURE_OFS.finditer(flat)):
        present.remove("objects")
        absent.append("objects")
    cover = "\n".join(pages[:4])
    if re.search(r"AGGREGATING\s+UP\s+TO\s*₹?\s*\[?●", cover, re.I) or not re.search(r"fresh\s+issue|offer\s+for\s+sale", cover, re.I):
        absent.append("issue")
    else:
        present.append("issue")
    return present, absent


_MONTHS = "JANUARY|FEBRUARY|MARCH|APRIL|MAY|JUNE|JULY|AUGUST|SEPTEMBER|OCTOBER|NOVEMBER|DECEMBER"


def _cover_date(cover: str, verb: str):
    from datetime import datetime
    flat = re.sub(r"\s+", " ", cover)
    m = re.search(r"(?:BID|OFFER|ISSUE)\s*/?\s*(?:OFFER|ISSUE)?\s*(?:PERIOD\s*)?" + verb + r"\s+ON\s*(?:\(\d\)|[*^#@]+)?\s*:?\s*"
                  r"(?:[A-Z]+DAY,?\s*)?(" + _MONTHS + r")\s+(\d{1,2}),?\s*(\d{4})", flat, re.I)
    if not m:
        return None
    try:
        return datetime.strptime(f"{m.group(1).title()} {int(m.group(2))} {m.group(3)}", "%B %d %Y").date().isoformat()
    except ValueError:
        return None


def parse_open_date(cover: str):
    """'BID/ OFFER OPENS ON FRIDAY, DECEMBER 11, 2026' -> '2026-12-11', else None. The anchor investor date
    ("ANCHOR INVESTOR BID/OFFER PERIOD …") has no "OPENS ON", so it is never taken."""
    return _cover_date(cover, r"OPEN(?:S|ED)?")


_CLOCK = r"(\d{1,2})\s*[:.]\s*(\d{2})\s*([ap])\.?\s*m\.?"
_CLOSE_TIMES = re.compile(
    r"uploaded\s+until\s*:?\s*(?:\(?[a-z]{1,3}[.)]\s*)?(?:until\s+)?" + _CLOCK + r"\s*(?:\(?IST\)?)?,?\s*(?:in\s+case\s+of|for)\s+(?:the\s+)?Bids\s+(?:by|from|of)?\s*"
    r"([^.;]{5,220}?)[,;]?\s*and\s*;?\s*(?:\(?[a-z]{1,3}[.)]\s*)?(?:until\s+)?" + _CLOCK + r"\s*(?:\(?IST\)?)?\s*(?:or\s+such\s+(?:other\s+)?extended\s+time[^.;]{0,120}?)?,?\s*"
    r"(?:in\s+case\s+of|for)\s+(?:the\s+)?Bids\s+(?:by|from|of)?\s*([^.;]{3,160})", re.I)


def _hhmm(h: str, m: str, ap: str):
    h, m = int(h), int(m)
    if not (1 <= h <= 12 and 0 <= m < 60):
        return None
    return f"{h % 12 + (12 if ap.lower() == 'p' else 0):02d}:{m:02d}"


def parse_close_times(text: str):
    """The bidding programme's sentence: 'On the Bid/Offer Closing Date, the Bids shall be uploaded until: (i) 4.00 p.m. IST in
    case of Bids by QIBs and Non-Institutional Bidders, and (ii) until 5.00 p.m. IST … in case of Bids by Retail Individual
    Bidders' -> ('16:00', '17:00') = (institutional, individual). None when the document words it any other way."""
    flat = re.sub(r"\s+", " ", text)
    for m in _CLOSE_TIMES.finditer(flat):
        first, second = m.group(4), m.group(8)
        if not re.search(r"\bQIBs?\b|Qualified Institutional", first, re.I) or not re.search(r"Non[\s–-]*Institutional|\bN(?:IB|II)s?\b", first, re.I):
            continue
        if not re.search(r"\bR(?:IB|II)s?\b|Retail|Individual|UPI Bidders?", second, re.I):
            continue
        a, b = _hhmm(*m.group(1, 2, 3)), _hhmm(*m.group(5, 6, 7))
        if a and b and "12:00" <= a <= b <= "20:00":
            return a, b
    return None


def parse_mandate_end(cover: str):
    """'UPI mandate end time and date shall be at 5:00 pm on the Bid/ Issue Closing Date' -> '17:00', else None."""
    flat = re.sub(r"\s+", " ", cover)
    m = re.search(r"UPI mandate end time(?: and date)? (?:shall be|is) (?:at )?(\d{1,2})(?:[:.](\d{2}))?\s*([ap])\.?\s*m", flat, re.I)
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3).lower() == "p" and h < 12:
        h += 12
    return f"{h:02d}:{mi:02d}" if 0 <= h < 24 and 0 <= mi < 60 else None


def parse_close_date(cover: str):
    """'BID/ OFFER CLOSES ON(1) MONDAY, DECEMBER 07, 2026' (cells split over lines) -> '2026-12-07', else None."""
    from datetime import datetime
    flat = re.sub(r"\s+", " ", cover)
    m = re.search(r"(?:BID|OFFER|ISSUE)\s*/?\s*(?:OFFER|ISSUE)?\s*(?:PERIOD\s*)?CLOSE[SD]?\s+ON\s*(?:\(\d\)|[*^#@]+)?\s*:?\s*"
                  r"(?:[A-Z]+DAY,?\s*)?(" + _MONTHS + r")\s+(\d{1,2}),?\s*(\d{4})", flat, re.I)
    if not m:
        return None
    try:
        return datetime.strptime(f"{m.group(1).title()} {int(m.group(2))} {m.group(3)}", "%B %d %Y").date().isoformat()
    except ValueError:
        return None
