"""Adds Basis of Allotment documents that were read another way to the subscription archive (numbers only).

    python tools/add_boa.py <folder>     # <folder>/index.json: {"<company name>": {"file": "x.pdf", "where": "BSE announcement", "url": ...}}

The same checks as everywhere: company name, issue price, every "times", totals. The PDFs are not copied into this repo."""
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import fetch  # noqa: E402
from allotdata import boahistory  # noqa: E402


def main(folder):
    with open(os.path.join(folder, "index.json"), encoding="utf-8") as f:
        index = json.load(f)
    path = os.path.join(HERE, "data", "odds_archive.json")
    arch = boahistory.load(path) or {"entries": {}}
    days = {d["name"]: d for d in fetch.Store(HERE).listing_days()}
    n = 0
    for name, x in index.items():
        with open(os.path.join(folder, x["file"]), "rb") as f:
            why = boahistory.add(arch["entries"], days[name], f.read(), fetch._pages, x["where"], x.get("url"))
        n += why is None
        print(("ok      " if why is None else "skipped ") + name + (f": {why}" if why else ""))
    boahistory.save(path, arch)
    print(f"{n} of {len(index)} added; still missing {len(boahistory.missing(list(days.values()), arch['entries']))} of {len(days)}")


if __name__ == "__main__":
    main(sys.argv[1])
