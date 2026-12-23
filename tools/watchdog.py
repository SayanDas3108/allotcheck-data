"""Watches this repository's own workflows, so nobody has to. Runs after every workflow run and every 6 h.

- A workflow that failed twice in a row -> one GitHub issue, assigned to the owner (GitHub e-mails it); closed by itself
  once the workflow succeeds again.
- fetch.yml failed -> started again, at most MAX_RETRIES times in a row (otherwise the next try is 6 h away).
- A scheduled workflow that GitHub switched off (60 days without activity) -> switched on again.
- A token that expires within WARN_DAYS days -> an issue. Its date comes from the Cloudflare Worker, which reads it from
  GitHub's own answer once a day, or from ops/tokens.json (dates only, never a token).
- The Worker called before but not for WORKER_SILENT_DAYS days -> an issue: its token has probably expired. A health run
  that was "dispatched" counts as its call: only the Worker starts health that way (13 times in 18-21 Dec 2026).

Uses the gh CLI with the workflow's own GITHUB_TOKEN. Nothing about users exists here.

    python tools/watchdog.py            # needs GH_TOKEN, GH_REPO, OWNER; TOKEN_EXPIRES optional
    python tools/watchdog.py --test     # opens one test issue, to check that the e-mail arrives
"""
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone

LABEL = "watchdog"
BAD = ("failure", "timed_out", "startup_failure")
WARN_DAYS = 14
WORKER_SILENT_DAYS = 3
MAX_RETRIES = 3
SELF = "watchdog.yml"
TOKENS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ops", "tokens.json")


# ---------------- decisions (pure, tested) ----------------

def failures_in_a_row(runs):
    """[runs] newest first: how many of the finished ones failed before the last success. Cancelled ones don't count."""
    n = 0
    for r in runs:
        if r.get("status") != "completed" or r.get("conclusion") in ("cancelled", "skipped", "neutral", None):
            continue
        if r["conclusion"] not in BAD:
            break
        n += 1
    return n


def retry_fetch(runs):
    """Start fetch again: its last run failed, none is running or waiting, and it wasn't tried too often already."""
    if any(r.get("status") != "completed" for r in runs[:3]):
        return False
    return 0 < failures_in_a_row(runs) <= MAX_RETRIES


def expiry(text):
    """"2027-12-12 10:00:00 UTC", "2027-12-12" -> date; "never" and nonsense -> None."""
    m = re.match(r"\s*(\d{4})-(\d{2})-(\d{2})", text or "")
    try:
        return date(*map(int, m.groups())) if m else None
    except ValueError:
        return None


def expiring(tokens, today):
    """{name: date} of tokens that expire within WARN_DAYS days (or have expired)."""
    return {n: d for n, d in ((n, expiry(t)) for n, t in tokens.items()) if d and d - today <= timedelta(days=WARN_DAYS)}


def worker_silent(runs, now):
    """Days since the Worker's last call; None while it has never called, or called recently."""
    at = [datetime.fromisoformat(r["createdAt"].replace("Z", "+00:00")) for r in runs
          if "Worker" in (r.get("displayTitle") or "") or r.get("workflowName") == "health"]
    days = (now - max(at)).days if at else 0
    return days if days >= WORKER_SILENT_DAYS else None


HEALTH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "source_health.json")
SOURCE_ALERT = 2


def sources_failing(health):
    """{issue title: text} for third-party sources that gave 0 rows [SOURCE_ALERT] fetch runs in a row (owner, 23 Dec 2026)."""
    out = {}
    for name, e in sorted((health or {}).items()):
        if e.get("zeroRuns", 0) >= SOURCE_ALERT:
            kind, _, site = name.partition(":")
            what = {"grey": "grey-market prices", "list": "IPO list fallback"}.get(kind, kind)
            out[f"Source gives nothing: {site} ({what})"] = (
                f"**{site}** gave 0 rows for the {what} in {e['zeroRuns']} fetch runs in a row (last good rows: {e.get('lastGood') or 'never'}).\n\n"
                f"Last note: {e.get('note') or '-'}\n\nIts last good rows stay published with their own times; the app hides grey-market "
                "prices older than 3 days. Don't work around a block: if the site refuses us or shows a bot check, it stays skipped. "
                "This issue closes by itself once the source gives rows again.")
    return out


def wanted(workflows, tokens, today, silent, health=None):
    """{issue title: text} of everything that is wrong now. [workflows] = {name: runs, newest first}."""
    out = dict(sources_failing(health))
    for name, runs in workflows.items():
        n = failures_in_a_row(runs)
        if n >= 2:
            links = "\n".join(f"- {r['createdAt']}: {r['conclusion']} {r['url']}" for r in runs[:n][:5])
            out[f"Workflow failing: {name}"] = (f"**{name}** failed {n} times in a row.\n\n{links}\n\nThe app keeps showing the last good data. "
                                                "This issue closes by itself once the workflow succeeds again.")
    for name, d in expiring(tokens, today).items():
        left = (d - today).days
        out[f"Token expires: {name}"] = (f"**{name}** {'expired' if left < 0 else 'expires'} on {d.isoformat()}" + (f" ({left} days left)" if left >= 0 else "") +
                                         ".\n\nCreate a new fine-grained token (GitHub → Settings → Developer settings → Fine-grained tokens, only this repository, "
                                         "Actions: read and write; \"No expiration\" is possible) and replace the secret in Cloudflare → Workers → allotcheck-cron → Settings.\n\n"
                                         "Without it GitHub's own schedule still runs the workflows, only without the hourly check that they really started.")
    if silent:
        out["Cloudflare Worker is silent"] = (f"The Worker allotcheck-cron hasn't called for {silent} days. Its token may have expired or been revoked; "
                                              "see Cloudflare → Workers → allotcheck-cron → Logs. GitHub's own schedule still runs.")
    return out


# ---------------- GitHub ----------------

def gh(*args, check=True):
    r = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8")
    if check and r.returncode:
        raise RuntimeError(f"gh {args[0]} {args[1] if len(args) > 1 else ''}: {r.stderr.strip()[:300]}")
    return r.stdout


def open_issue(title, text, owner):
    """Assigned and mentioned: GitHub e-mails the owner for both."""
    gh("issue", "create", "--title", title, "--label", LABEL, "--assignee", owner, "--body", f"@{owner}\n\n{text}")
    print("opened:", title)


def main():
    owner, now = os.environ["OWNER"], datetime.now(timezone.utc)
    gh("label", "create", LABEL, "--color", "b60205", "--description", "Opened by tools/watchdog.py", "--force")
    if "--test" in sys.argv:
        open_issue(f"Test: watchdog e-mail {now:%Y-%m-%d %H:%M} UTC", "A test. If this arrived by e-mail, alerts about failing workflows and expiring tokens will too. Close it.", owner)
        return 0
    flows = json.loads(gh("api", "repos/{owner}/{repo}/actions/workflows", "--jq", "[.workflows[] | {name, path, state}]"))
    flows = [f for f in flows if f["path"].startswith(".github/workflows/") and os.path.exists(f["path"])]
    runs = {}
    for f in flows:
        file = os.path.basename(f["path"])
        if f["state"].startswith("disabled"):
            gh("workflow", "enable", file, check=False)
            print(f"{file} was {f['state']}: switched on again")
        runs[file] = json.loads(gh("run", "list", "--workflow", file, "--limit", "12", "--json", "status,conclusion,createdAt,url,displayTitle"))
    if retry_fetch(runs.get("fetch.yml") or []):
        gh("workflow", "run", "fetch.yml")
        print("fetch.yml failed: started again")
    tokens = {}
    if os.path.exists(TOKENS):
        with open(TOKENS, encoding="utf-8") as f:
            tokens = json.load(f)
    if os.environ.get("TOKEN_EXPIRES"):
        tokens["GH_TOKEN in the Cloudflare Worker"] = os.environ["TOKEN_EXPIRES"]
    calls = json.loads(gh("run", "list", "--workflow", SELF, "--event", "workflow_dispatch", "--limit", "20", "--json", "createdAt,displayTitle", check=False) or "[]")
    calls += json.loads(gh("run", "list", "--workflow", "health.yml", "--event", "workflow_dispatch", "--limit", "5", "--json", "createdAt,displayTitle,workflowName", check=False) or "[]")
    health = {}
    if os.path.exists(HEALTH):
        with open(HEALTH, encoding="utf-8") as f:
            health = json.load(f)
    want = wanted({k: v for k, v in runs.items() if k != SELF}, tokens, now.date(), worker_silent(calls, now), health)
    have = {i["title"]: i["number"] for i in json.loads(gh("issue", "list", "--label", LABEL, "--state", "open", "--limit", "100", "--json", "number,title"))}
    for t, text in want.items():
        if t not in have:
            open_issue(t, text, owner)
    for t, n in have.items():
        # A token warning is only closed by a run that knows the date (the Worker's, or ops/tokens.json).
        if t in want or t.startswith("Test: ") or (t.startswith("Token expires: ") and t.split(": ", 1)[1] not in tokens):
            continue
        gh("issue", "close", str(n), "--comment", "Solved: closed by the watchdog.")
        print("closed:", t)
    print(f"{len(runs)} workflows checked, {len(want)} problems")
    return 0


if __name__ == "__main__":
    sys.exit(main())
