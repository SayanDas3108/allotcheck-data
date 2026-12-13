"""One GitHub Issue (label needs-review) per IPO whose RHP/Prospectus has a section the parser could not read,
with a checklist of those sections. The body is updated as items change and the issue is closed once nothing is
left. Sections that are simply not in the document (e.g. amounts still "[●]") never open an issue.
Uses the gh CLI with the workflow's GITHUB_TOKEN. Public data only: IPO names and reasons."""
import json
import os
import subprocess
import sys

LABEL = "needs-review"
SUFFIX = " · needs review"


def gh(*args):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def title(name):
    return f"{name}{SUFFIX}"[:240]


def body(name, items):
    lines = [f"- [ ] **{i['section']}**: {i['reason']}" for i in items]
    return (f"**{name}** (`{items[0].get('slug')}`): the parser could not read these sections of the official document. "
            f"They stay hidden in the app until fixed.\n\n" + "\n".join(lines) +
            "\n\nThe fetcher re-checks every run, updates this list and closes the issue when nothing is left.")


def main(path):
    with open(path, encoding="utf-8") as f:
        items = json.load(f)
    gh("label", "create", LABEL, "--color", "d93f0b", "--description", "A section failed its automatic check", "--force")
    open_issues = json.loads(gh("issue", "list", "--label", LABEL, "--state", "open", "--limit", "500", "--json", "number,title,body"))
    by_ipo = {}
    for i in items:
        by_ipo.setdefault(i["name"], []).append(i)
    want = {title(n): (n, its) for n, its in by_ipo.items()}
    have = {}
    open_issues = [i for i in open_issues if not i["title"].startswith("Adapter: ")]   # tools/adapter_health.py owns those
    for i in open_issues:
        if i["title"].endswith(SUFFIX) and i["title"] not in have:
            have[i["title"]] = i
        else:   # old one-issue-per-section format, or a duplicate: superseded
            gh("issue", "close", str(i["number"]), "--comment", "Superseded: one issue per IPO now, and sections that are "
               "not in the document no longer open issues. Closed by the fetcher.")
            print("closed old:", i["title"])
    for t, (name, its) in want.items():
        b = body(name, its)
        if t not in have:
            gh("issue", "create", "--title", t, "--label", LABEL, "--body", b)
            print("opened:", t)
        elif have[t]["body"].strip() != b.strip():
            gh("issue", "edit", str(have[t]["number"]), "--body", b)
            print("updated:", t)
    for t, i in have.items():
        if t not in want:
            gh("issue", "close", str(i["number"]), "--comment", "Every section reads now, the IPO closed more than 3 days ago, or the record was removed. Closed by the fetcher.")
            print("closed:", t)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join("data", "review.json"))
