"""Pre-IPO share deals disclosed in the RHP's "Basis for Offer Price" section (SEBI ICDR, Schedule VI, Part A, (9)(K)):
primary issues of the last 18 months, secondary transfers, else the last five deals of three years, and the weighted
average cost of acquisition (WACA), plus the promoters' average cost. Official document only: no unlisted-share dealer
or grey-market price is ever used.

A deal is kept only when it proves itself:
1. price x shares = the total consideration printed in the same row (any unit), or the price equals the RHP's own WACA;
2. the price is on today's share basis: it equals the WACA, or its column says "adjusted", or it is per equity share
   and the RHP mentions no bonus issue or share split after the deal.
Anything else is left out (and counted in "dropped"). No names are stored: date, price, type, nature, page.
"""
import re
from datetime import date, datetime

from .rhp import to_number

_MON = {m: i + 1 for i, m in enumerate("january february march april may june july august september october november december".split())}
_LONG = re.compile(r"\b(" + "|".join(_MON) + r")\s*(\d{1,2})\s*,?\s*(\d{4})", re.I)
_HIT = re.compile(r"primary\s*/?\s*(new )?issu|last five \(?5?\)?\s*(primary|secondary)|secondary (sale|transactions?)|weighted average cost of acquisition", re.I)
_BASIS = re.compile(r"^\s*BASIS FOR (THE )?(OFFER|ISSUE) PRICE\s*$", re.M)
MAX_REGION = 14
MAX_DEALS = 40
UNITS = (1, 1e5, 1e6, 1e7)


def _s(c):
    return re.sub(r"\s+", " ", c or "").strip()


def parse_date(c):
    """'July 24, 2025', 'Februar y 24, 2026', '02.07.2025', 'February 27, 2026*' -> ISO date, else None."""
    t = _s(c)
    m = re.match(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b", t)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.match(r"([a-z]{3,9})(\d{1,2}),?(\d{4})", re.sub(r"\s+", "", t), re.I)
        if not m or m.group(1).lower() not in _MON:
            return None
        d, mo, y = int(m.group(2)), _MON[m.group(1).lower()], int(m.group(3))
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return None


def _num(c):
    """A money or share count cell: '₹493.33', '38/-', '1,926,6 04', '8,000,000*' -> number; 'Nil', '-', 'NA' -> None."""
    t = re.sub(r"\s+", "", c or "").replace("₹", "").replace("/-", "").strip("*#^@$~")
    v = to_number(t)
    return v if v is not None and v >= 0 else None


def _role(h):
    """What a column holds, from its header text."""
    t = re.sub(r"[\s-]+", "", h).lower()     # headers are broken inside words: "Transfe r price per share"
    if "percent" in t or "%" in t or "facevalue" in t and "price" not in t and "number" not in t and "no.of" not in t and "cost" not in t:
        return None
    if t.startswith("dateof") or "dateof" in t and "price" not in t:
        return "date"
    if "total" in t or "aggregateconsideration" in t:
        return "total"
    if re.search(r"price|costper|consideration/?per|considerationper", t):
        return "price"
    if re.search(r"^(aggregate)?(number\.?|no\.?)of|(number|no\.)of(equity|spec|secur|share)|^securit", t) and not re.search(r"transfer(or|ee)s", t):
        return "qty"
    if re.search(r"natureof(allotment|transaction|acquisition)|typeoftrans|^type$|reason", t):
        return "nature"
    if re.search(r"natureof(specified)?security|typeof(preference)?sh|nameofsecurity", t):
        return "security"
    if "transferor" in t:
        return "transferor"
    return None


def read_table(rows, carry=None):
    """One extracted table -> (deals, carry). Rows are lists of cell texts (PyMuPDF). [carry] = the last date and nature
    of the same table on the page before."""
    first = next((i for i, r in enumerate(rows) if any(parse_date(c) for c in r)), None)
    if first is None:
        # A continuation page without a new date: the header is the rows before the first one holding two numbers.
        first = next((i for i, r in enumerate(rows) if sum(1 for c in r if _num(c) is not None) >= 2), None)
        if first is None or not carry:
            return [], carry
    if first == 0:
        return [], carry
    width = max(len(r) for r in rows)
    head = {}
    for c in range(width):
        t = " ".join(_s(r[c]) for r in rows[:first] if c < len(r) and _s(r[c]))
        if t:
            head[c] = t
    cols = sorted(head)
    roles = {c: _role(head[c]) for c in cols}
    prices = [c for c in cols if roles[c] == "price"]
    if "date" not in roles.values() or not (prices or "total" in roles.values()):
        return [], carry
    adj = [c for c in prices if re.search(r"adjust", head[c], re.I)]
    secondary = "transferor" in roles.values() or re.search(r"transfer", head[cols[0]], re.I) is not None
    last = dict(carry or {})
    out = []
    for r in rows[first:]:
        cells = [(c, _s(v)) for c, v in enumerate(r) if _s(v)]
        if not cells:
            continue
        # The extractor can shift a value one or two columns from its header: align by order when the row is full,
        # else by the nearest header.
        if len(cells) == len(cols):
            row = dict(zip(cols, (v for _, v in cells)))
        else:
            row = {}
            for c, v in cells:
                k = min(cols, key=lambda h: (abs(h - c), h))
                if len(head[k]) <= 2:   # a header broken into stray letters: use the nearest real column
                    k = min((h for h in cols if len(head[h]) > 2), key=lambda h: (abs(h - c), h), default=k)
                if abs(k - c) <= 2 and k not in row:
                    row[k] = v
        label = _s(" ".join(v for _, v in cells[:2]))
        if re.match(r"(total|bonus|weighted|waca)\b", label, re.I):
            if re.match(r"bonus", label, re.I):
                out.append({"bonusRow": True})
            continue
        for c, v in row.items():
            if roles[c] == "date":
                d = parse_date(v)
                if d:
                    last["date"], last["nature"] = d, None
            elif roles[c] == "nature" and not re.fullmatch(r"[\W\d]*", v):
                last["nature"] = v
        if not last.get("date"):
            continue

        def val(role):
            cs = [c for c in cols if roles[c] == role]
            cs.sort(key=lambda c: not re.search(r"adjust|post effect", head[c], re.I))
            for c in cs:
                n = _num(row.get(c, ""))
                if n is not None:
                    return n, c
            return None, None

        price, pc = val("price")
        derived = None
        if not prices:    # "Number of shares" and "Total cost" only: candidate prices, used if one equals the WACA
            q0, t0 = val("qty")[0], val("total")[0]
            if q0 and t0:
                derived = [t0 * u / q0 for u in UNITS]
        if not price and not derived:
            continue
        qty, total = [n for n in (_num(row.get(c, "")) for c in cols if roles[c] == "qty") if n], val("total")[0]
        nature = last.get("nature") or ""
        sec = next((row.get(c, "") for c in cols if roles[c] == "security"), "")
        if derived:
            out.append({"date": last["date"], "price": None, "candidates": derived, "nature": nature[:80], "proved": False, "adjusted": False,
                        "equity": True, "type": "secondary" if secondary or re.search(r"secondary|transfer|sale|purchase", nature, re.I) else "primary"})
            continue
        out.append({
            "date": last["date"], "price": price, "nature": nature[:80],
            "type": "secondary" if secondary or re.search(r"secondary|transfer|sale|purchase", nature, re.I) else "primary",
            "proved": total is not None and any(q * price and abs(total * u - q * price) <= max(0.011 * q * price, 0.0051 * u) for q in qty for u in UNITS),
            "adjusted": pc in adj,
            "equity": not re.search(r"preference|ccps|cccps|debenture|ccd", sec + " " + head[pc], re.I),
        })
    return out, last


def read_waca(rows):
    """The summary table against floor / cap price -> {"primary": x, "secondary": y, "all": z} (only stated numbers)."""
    flat = " ".join(_s(c) for r in rows[:6] for c in r)
    if not re.search(r"\bfloor\b", flat, re.I) or not re.search(r"\bcap\b", flat, re.I) or not re.search(r"weighted|waca", flat, re.I):
        return {}
    out = {}
    for r in rows:
        cells = [_s(c) for c in r if _s(c)]
        if len(cells) < 2:
            continue
        m = [k for k in ("primary", "secondary") if re.search(k, cells[0], re.I)]
        if not m and re.search(r"according to \(([ab])\)", cells[0]):
            m = ["primary" if "(a)" in cells[0] else "secondary"]
        v = _num(cells[1])
        if re.search(r"primary\s*/\s*secondary", cells[0], re.I):
            m = ["all"]
        if len(m) == 2 and re.search(r"last (5|five)|18 months", cells[0], re.I):
            m = ["primary"] if re.search(r"primary", cells[0][:120], re.I) and not re.search(r"secondary", cells[0][:90], re.I) else []
        if len(m) == 1 and v:
            out.setdefault(m[0], v)
    return out


def capital_chapter(pages):
    """Page indexes of "Capital Structure" (up to "Objects of the Offer"), or [] when the headings aren't found."""
    a = next((i for i, t in enumerate(pages) if re.search(r"^\s*(SECTION [IVX]+:?\s*)?CAPITAL STRUCTURE\s*$", t, re.M)), None)
    b = next((i for i, t in enumerate(pages) if a is not None and i > a and re.search(r"^\s*OBJECTS OF THE (OFFER|ISSUE)\s*$", t, re.M)), None)
    return list(range(a, b)) if a is not None and b is not None else []


def last_share_change(pages):
    """Latest date of a bonus issue or share split named in the RHP, else None. Prices from before it aren't comparable
    unless the RHP adjusted them."""
    best = None
    chapter = capital_chapter(pages)    # the share capital history; the accounts elsewhere repeat other dates
    if chapter:
        pages = [pages[i] for i in chapter]
    rx = re.compile(r"bonus (?:issue|shares?|allotment|equity)|sub-?\s?divi(?:ded|sion)|split of|stock split", re.I)
    for t in pages:
        if not rx.search(t):
            continue
        f = re.sub(r"\s+", " ", t)
        for m in rx.finditer(f):
            around = f[max(0, m.start() - 160):m.end() + 160]
            for d in _LONG.finditer(around):
                if re.search(r"(committee|certificate|prospectus|udin)\W*(?:\w+\W+){0,2}dated\W*$", around[:d.start()], re.I) or re.match(r"\W*UDIN", around[d.end():], re.I):
                    continue
                iso = parse_date(d.group(0))
                if iso and (best is None or iso > best):
                    best = iso
    return best


def promoter_costs(rows):
    """Average cost of acquisition per equity share of the promoters (Capital Structure chapter): the distinct prices.
    Only rows under a "Promoters" heading, or a table whose name column is headed "Name of ... Promoter(s)" alone."""
    body = next((i for i, r in enumerate(rows) if _num((_cells(r) + ["", ""])[1]) is not None and len(_cells(r)) >= 3), None)
    if not body:
        return []
    head = " ".join(" ".join(_cells(r)) for r in rows[:body])
    if not re.search(r"average cost", head, re.I) or not re.search(r"acquisition", head, re.I) or \
            re.search(r"\bfloor\b|\bcap price|offered", head, re.I) or not re.search(r"shares? (of|held|as)|number of", head, re.I):
        return []
    mine = re.compile(r"(?!.*(selling|group))\W*(the |our |individual |corporate |name of (the )?(corporate |individual )?)*promoters?\b", re.I)
    on = any(len(c) == 1 and mine.match(c[0]) for c in map(_cells, rows[:body])) or bool(mine.match(_s(rows[0][0])))
    out = []
    for r in rows[body:]:
        c = _cells(r)
        if len(c) == 1:
            if re.search(r"promoter|shareholder", c[0], re.I):
                on = bool(mine.match(c[0]))
            continue
        if on and len(c) >= 3 and (_num(c[1]) or 0) > 1000:
            v = _num(c[2])
            if v:
                out.append(round(v, 2))
    return sorted(set(out))


def _cells(r):
    return [_s(c) for c in r if _s(c)]


def region(pages):
    """Page indexes of the WACA disclosures in "Basis for Offer Price"."""
    start = next((i for i, t in enumerate(pages) if _BASIS.search(t)), None)
    hits = [i for i, t in enumerate(pages) if _HIT.search(re.sub(r"\s+", " ", t))]
    if start is None:
        return []
    hits = [h for h in hits if start <= h <= start + 45]
    if not hits:
        return []
    end = min(hits[-1] + 1, len(pages) - 1)
    return list(range(max(hits[0], end - MAX_REGION), end + 1))


def build(tables, changed=None, rhp_date=None, summary_tables=()):
    """[tables] = [(page number, rows)] of the region; [changed] = last_share_change. -> {"deals": [...], "waca": {...}, "dropped": n} or None."""
    waca, wpage, raw, carry = {}, None, [], None
    for page, rows in tables:
        w = read_waca(rows)
        if w:
            for k, v in w.items():
                waca.setdefault(k, v)
            wpage = wpage or page
            continue
        got, carry = read_table(rows, carry)
        raw += [dict(g, page=page) for g in got]
    bonus_row = any(g.get("bonusRow") for g in raw)
    deals, dropped = {}, 0
    for g in raw:
        if g.get("bonusRow"):
            continue
        if g["price"] is None:
            g["price"] = next((v for v in waca.values() for c in g["candidates"] if abs(c - v) <= 0.001 * v), None)
            if g["price"] is None:
                dropped += 1
                continue
        is_waca = any(abs(g["price"] - v) <= 0.006 * v for v in waca.values())
        basis = is_waca or g["adjusted"] or (g["equity"] and not bonus_row and not (changed and changed >= g["date"]))
        if not (g["proved"] or is_waca) or not basis:
            dropped += 1
            continue
        k = (g["date"], round(g["price"], 2), g["type"])
        deals.setdefault(k, {"date": k[0], "price": k[1], "type": k[2], "nature": g["nature"] or None, "page": g["page"]})
    out = sorted(deals.values(), key=lambda d: (d["date"], d["price"]))[-MAX_DEALS:]
    if rhp_date:
        out = [d for d in out if d["date"] <= rhp_date]
        for page, rows in summary_tables:
            costs = promoter_costs(rows)
            if costs:
                lo_hi = costs if len(costs) <= 2 else [costs[0], costs[-1]]
                out += [{"date": rhp_date, "price": c, "type": "promoter", "nature": "Promoters' average cost", "page": page} for c in lo_hi]
                break
    if not out and not waca:
        return None
    return {"deals": out, "waca": waca or None, "wacaPage": wpage if waca else None, "dropped": dropped}


def parse_pdf(pdf: bytes, rhp_date=None, pages=None):
    import fitz  # PyMuPDF

    doc = fitz.open(stream=pdf, filetype="pdf")
    pages = pages or [p.get_text() for p in doc]
    tabs = [(i + 1, t.extract()) for i in region(pages) for t in doc[i].find_tables().tables]
    summ = []
    for i in capital_chapter(pages):
        t = pages[i]
        if re.search(r"average cost of acquisition", re.sub(r"\s+", " ", t), re.I):
            summ += [(i + 1, x.extract()) for x in doc[i].find_tables().tables]
    return build(tabs, last_share_change(pages), rhp_date, summ)
