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
    "revenue": r"^revenue from operations",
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


def _period_labels(lines):
    """Ordered period labels from a table header, e.g. ['H1 FY27', 'H1 FY26', 'FY26', 'FY25', 'FY24']."""
    head = " ".join(lines[:45])
    cut = re.search(r"\b(revenue from operations|assets|income)\b", head, re.I)
    if cut:
        head = head[:cut.start()]
    labels = []
    for m in _DATE.finditer(head):
        lab = _label_for(m.group(1), int(m.group(3)), False)
        labels.append(lab)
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
        if v is not None or ln in _DASH:
            vals.append(v)
        elif re.search(r"[A-Za-z]{2,}", ln):
            if vals or wrapped >= 2:
                break
            wrapped += 1
        j += 1
    return vals if len(vals) >= n else None


def _rows(lines, rx, n):
    out = []
    for i, ln in enumerate(lines):
        label = re.sub(r"\s+", " ", ln).strip()
        if rx.search(label) or (i + 1 < len(lines) and rx.search(label + " " + lines[i + 1].strip())):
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


def parse_restated_summary(pages):
    """'Summary of assets and liabilities' + 'Summary of profit and loss' pages (restated, ₹ million usually)."""
    pl = next((i for i, t in enumerate(pages[:250]) if re.search(r"SUMMARY (STATEMENT )?OF (RESTATED )?(CONSOLIDATED )?PROFIT AND LOSS", t.upper())
               and re.search(r"revenue from operations", t, re.I)), None)
    bs = next((i for i, t in enumerate(pages[:250]) if re.search(r"SUMMARY (STATEMENT )?OF (RESTATED )?(CONSOLIDATED )?ASSETS AND LIABILITIES", t.upper())
               and re.search(r"total (assets|equity)", t, re.I)), None)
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


def parse_lead_managers(cover: str):
    block = re.search(r"BOOK RUNNING LEAD MANAGERS?(.*?)REGISTRAR TO THE (?:OFFER|ISSUE)", cover, re.S)
    if not block:
        return []
    names = re.findall(r"([A-Z][A-Za-z&.,() ]{2,80}?(?:Private Limited|Limited|LLP))", block.group(1))
    out = []
    for n in names:
        n = re.sub(r"\s+", " ", n).strip(" ,")
        if n not in out and len(out) < 8:
            out.append(n)
    return out


def parse_face_value(cover: str):
    m = re.search(r"face value of ₹\s*(\d+(?:\.\d+)?)\s*each", cover, re.I)
    return float(m.group(1)) if m else None


def parse_issue(cover: str):
    """Fresh issue / offer for sale amounts in ₹ crore when the RHP states them (often '[●]' until pricing)."""
    def amount(rx):
        m = re.search(rx + r".{0,400}?AGGREGATING UP TO ₹\s*([\d,]+(?:\.\d+)?)\s*(MILLION|LAKHS?|CRORES?)", cover, re.I | re.S)
        if not m:
            return None
        v = to_number(m.group(1))
        f = {"million": 0.1, "lakh": 0.01, "lakhs": 0.01, "crore": 1.0, "crores": 1.0}[m.group(2).lower()]
        return round(v * f, 2) if v is not None else None
    fresh = amount(r"FRESH ISSUE OF UP TO")
    ofs = amount(r"OFFER FOR SALE OF UP TO")
    total = round(fresh + ofs, 2) if fresh is not None and ofs is not None else None
    return {"freshCr": fresh, "ofsCr": ofs, "totalCr": total}


_PLACEHOLDER = re.compile(r"^\[?\s*[●•]\s*\]?(\(\d\))*$")


def parse_objects(pages):
    """Rows of the 'Utilisation of Net Proceeds' table: [{'text', 'amountCr'}]. amountCr is None while the RHP
    still shows a placeholder ([●]), e.g. for general corporate purposes."""
    for idx, t in enumerate(pages):
        m = re.search(r"^\s*utili[sz]ation of (the )?net proceeds\s*$", t, re.I | re.M)
        if not m:
            continue
        body = t[m.end():] + "\n" + (pages[idx + 1] if idx + 1 < len(pages) else "")
        factor = unit_factor(body[:600]) or unit_factor(t) or 0.1
        lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
        start = next((k + 1 for k, ln in enumerate(lines[:12]) if re.search(r"amount|particulars", ln, re.I)
                      and not re.search(r"amount|particulars", lines[k + 1] if k + 1 < len(lines) else "", re.I)), None)
        if start is None:
            continue
        out, buf = [], []
        for ln in lines[start:start + 60]:
            # A footnote marker on its own line ("(2)") starts the notes: to_number would read it as -2.
            if re.match(r"^\(\d\)", ln):
                break
            # The table's header repeated at the top of the next page.
            if re.search(r"^(sr\.?|no\.|particulars|estimated amount|amount)\b", ln, re.I) and to_number(ln) is None:
                buf = []
                continue
            v = to_number(ln.replace("Up to", "").strip())
            if v is not None and v < 0:
                v = None
                continue
            if v is not None or _PLACEHOLDER.match(ln):
                text = re.sub(r"(\s*\(\d\))+\s*$", "", re.sub(r"^\d+\.\s*", "", " ".join(buf).strip())).strip()
                if re.match(r"^(total )?net proceeds|^total", text, re.I):
                    break
                if 5 <= len(text) <= 300:
                    out.append({"text": text, "amountCr": round(v * factor, 2) if v is not None else None})
                buf = []
            else:
                buf.append(ln)
                if len(buf) > 5:
                    break
        if out:
            return out[:12]
    return []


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


def sections_in(pages):
    """-> (present, absent): sections whose heading is / is not in the document. "issue" counts as absent while the
    cover still shows "[●]" for the amounts (the RHP is filed before pricing); it is present once amounts are printed."""
    text = "\n".join(pages)
    present = [k for k, rx in _HEADINGS.items() if re.search(rx, text, re.I)]
    absent = [k for k in _HEADINGS if k not in present]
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
