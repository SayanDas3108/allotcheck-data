"""Opens one GitHub Issue (label needs-review) per section that failed its check, and closes issues whose section now
passes. Uses the gh CLI with the workflow's GITHUB_TOKEN. Public data only: review items hold IPO names and reasons."""
import json
import os
import subprocess
import sys

LABEL = "needs-review"


def gh(*args):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def title(item):
    return f"{item['name']} · {item['section']}: {item['reason']}"[:240]


def main(path):
    with open(path, encoding="utf-8") as f:
        items = json.load(f)
    gh("label", "create", LABEL, "--color", "d93f0b", "--description", "A section failed its automatic check", "--force")
    open_issues = json.loads(gh("issue", "list", "--label", LABEL, "--state", "open", "--limit", "500", "--json", "number,title"))
    have = {i["title"]: i["number"] for i in open_issues}
    want = {title(i): i for i in items}
    for t, item in want.items():
        if t not in have:
            body = (f"**{item['name']}** (`{item.get('slug')}`): the **{item['section']}** section failed its check: "
                    f"{item['reason']}.\n\nIt stays hidden in the app. The fetcher retries every run and closes this issue "
                    f"once the section passes.")
            gh("issue", "create", "--title", t, "--label", LABEL, "--body", body)
            print("opened:", t)
    for t, n in have.items():
        if t not in want:
            gh("issue", "close", str(n), "--comment", "Passes its check now (or the record was removed). Closed by the fetcher.")
            print("closed:", t)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join("data", "review.json"))
