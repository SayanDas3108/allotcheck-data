"""Third-party sources that give nothing (owner, 23 Dec 2026): each run records how many rows every source gave. A source
with 0 rows in [ALERT_AFTER] runs in a row is an ERROR in the log, and tools/watchdog.py opens an issue for it (GitHub
e-mails the owner); the issue closes by itself once the source gives rows again. data/source_health.json:
{"<source>": {"rows": n, "zeroRuns": k, "at": time, "lastGood": time, "note": text}}.
"""
import json
import os

ALERT_AFTER = 2


def update(old, counts, now, notes=None):
    """old health + {source: rows read now} -> new health. Sources not read now keep their entry."""
    out = {k: dict(v) for k, v in (old or {}).items()}
    for src, n in counts.items():
        e = out.get(src) or {}
        zero = (e.get("zeroRuns", 0) + 1) if n == 0 else 0
        out[src] = {"rows": n, "zeroRuns": zero, "at": now, "lastGood": now if n else e.get("lastGood"),
                    "note": (notes or {}).get(src) or ""}
    return out


def failing(health):
    """{source: entry} of the sources that gave nothing [ALERT_AFTER] runs in a row."""
    return {k: v for k, v in (health or {}).items() if v.get("zeroRuns", 0) >= ALERT_AFTER}


def load(path):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save(path, health):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(health, f, ensure_ascii=False, indent=1, sort_keys=True)
