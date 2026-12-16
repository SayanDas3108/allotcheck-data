"""Past allotment odds (AllotCheck F5): an archive of each closed IPO's final category subscription and the official
allotment ratios, both from its Basis of Allotment (or the Basis-of-Allotment figures kept in our listing history).
Never pruned: data/odds_archive.json; published as public/v1/odds.json. Facts from official documents only; the app
labels anything it computes from them as "≈ Approx."."""
import json
import os
import re
from datetime import datetime, timezone

from .normalize import nkey

CATS = ("Retail", "sNII", "bNII")
SOURCE = "Basis of Allotment (company filing)"
TIMES = ("overall", "qib", "retail", "nii", "snii", "bnii")
_RATIO = re.compile(r"^\d+ : \d+$")


def _times(sub):
    return {k: round(float(v), 4) for k, v in (sub or {}).items() if k in TIMES and isinstance(v, (int, float)) and v > 0}


def entry(rec):
    """One archive row from a data record, or None when it has neither a ratio nor a category subscription."""
    app = rec.get("applications") or {}
    rows = app.get("rows") or []
    ratios = {r["category"]: r["ratio"] for r in rows if r.get("category") in CATS and _RATIO.match(r.get("ratio") or "")}
    counts = {r["category"]: r["applied"] for r in rows if r.get("category") != "Anchor" and isinstance(r.get("applied"), int)}
    times = _times(rec.get("boaSubscription"))
    if not ratios and not any(k in times for k in ("retail", "snii", "bnii")):
        return None
    size, size_from = (rec.get("issue") or {}).get("totalCr"), "prospectus"
    if not size:
        total = next((r.get("reserved") for r in rows if r.get("category") == "Total"), None)
        price = rec.get("issuePrice")
        size, size_from = (round(total * price / 1e7, 2), "boa") if total and price else (None, None)
    out = {"key": nkey(rec["name"]), "name": rec["name"], "segment": rec.get("segment") or "MAINBOARD",
           "closeDate": rec.get("closeDate"), "sizeCr": size, "sizeFrom": size_from, "times": times, "ratios": ratios,
           "applications": counts, "lot": app.get("lot"), "issuePrice": rec.get("issuePrice"), "source": app.get("source") or "Basis of Allotment",
           "url": app.get("url")}
    return {k: v for k, v in out.items() if k in ("times", "ratios") or v not in (None, {}, "")}


def from_listing(row):
    """A history row (Basis of Allotment subscription + bhavcopy listing): category times only, no ratios."""
    times = _times(row)
    if "retail" not in times:
        return None
    src = (row.get("sources") or {}).get("subscription")
    out = {"key": nkey(row["name"]), "name": row["name"], "segment": row.get("segment") or "MAINBOARD",
           "closeDate": None, "listedOn": row.get("listedOn"), "times": times, "ratios": {},
           "issuePrice": row.get("issuePrice"), "source": "Basis of Allotment", "url": src}
    return {k: v for k, v in out.items() if k in ("times", "ratios") or v not in (None, {}, "")}


def merge(old, new):
    """A newer row fills in what an older one lacked; it never removes official figures already archived."""
    out = dict(old)
    for k, v in new.items():
        if k in ("times", "ratios", "applications"):
            out[k] = {**old.get(k, {}), **v}
        elif v is not None:
            out[k] = v
    return out


def archive(records, listings, path):
    """Updates the archive file from the current records and listing history; returns the archived rows."""
    arch = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {"entries": {}}
    ents = arch.setdefault("entries", {})
    for row in filter(None, map(from_listing, listings)):
        ents[row["key"]] = merge(ents.get(row["key"], {}), row)
    for row in filter(None, map(entry, records)):
        ents[row["key"]] = merge(ents.get(row["key"], {}), row)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(arch, f, ensure_ascii=False, indent=1, sort_keys=True)
    return sorted(ents.values(), key=lambda e: e.get("closeDate") or e.get("listedOn") or "", reverse=True)


def public(row):
    """What is published of an archive row: the extracted numbers and dates with their source, never the document or a
    link to a copy of it (owner, 16 Dec 2026). The address stays in the archive, to check a figure against."""
    return {**{k: v for k, v in row.items() if k != "url"}, "source": SOURCE}


def publish(rows, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"schema": 1, "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "notice": "Final subscription and allotment ratios from each issue's Basis of Allotment. Past data, not a prediction.",
                   "entries": [public(r) for r in rows]}, f, ensure_ascii=False, separators=(",", ":"))
    return len(rows)
