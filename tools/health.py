"""Fails (exit 1) if the published data is older than 12 h or the last fetch run failed.

    python tools/health.py public/status.json https://<owner>.github.io/allotcheck-data/status.json [https://….pages.dev/status.json]
"""
import json
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

MAX_AGE = timedelta(hours=12)


def load(src):
    if src.startswith("https://"):
        # A named agent: Cloudflare Pages answers 403 to Python's default "Python-urllib" agent.
        headers = {"Cache-Control": "no-cache", "User-Agent": "allotcheck-health/1 (+https://github.com/SayanDas3108/allotcheck-data)"}
        with urllib.request.urlopen(urllib.request.Request(src, headers=headers), timeout=30) as r:
            return json.load(r)
    with open(src, encoding="utf-8") as f:
        return json.load(f)


def problems(st, now):
    out = []
    gen = st.get("generated")
    if not gen:
        return ["no 'generated' time"]
    age = now - datetime.strptime(gen, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if age > MAX_AGE:
        out.append(f"data is {age.total_seconds() / 3600:.1f} h old (limit 12 h)")
    if not (st.get("run") or {}).get("ok"):
        out.append("last fetch run failed: " + "; ".join((st.get("log") or [])[-3:]))
    return out


def main(srcs):
    now = datetime.now(timezone.utc)
    bad = False
    for src in srcs:
        try:
            st = load(src)
        except Exception as e:  # noqa: BLE001
            print(f"FAIL {src}: cannot read ({type(e).__name__}: {e})")
            bad = True
            continue
        p = problems(st, now)
        for name, s in (st.get("sources") or {}).items():
            if not s.get("ok"):
                print(f"note {src}: source {name} not ok: {s.get('note')}")
        print(("FAIL " if p else "ok   ") + src + (": " + "; ".join(p) if p else f" (generated {st.get('generated')})"))
        bad = bad or bool(p)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
