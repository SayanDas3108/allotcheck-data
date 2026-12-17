# Cron fallback (Cloudflare Worker)

GitHub sometimes doesn't fire scheduled workflows (`on: schedule`). This Worker runs every hour at :40 on Cloudflare
and starts `fetch.yml` if its last run is more than 6.5 h old, and `health.yml` if more than 3.5 h old
(`workflow_dispatch`); a workflow that GitHub switched off is switched on first. Once a day (05:40 UTC) it tells `watchdog.yml` when its own token
expires, so the owner gets an issue and an e-mail 14 days before. No other data is read or sent.

## Token (create it once)

GitHub → Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → Generate new token:

| Field | Value |
|---|---|
| Name | `allotcheck-cron` |
| Expiration | **No expiration** (allowed for fine-grained tokens; it can do nothing but start this one repository's workflows), or 1 year: the watchdog warns 14 days before |
| Resource owner | your account |
| Repository access | **Only select repositories** → `allotcheck-data` |
| Repository permissions | **Actions: Read and write** (Metadata: Read-only is added automatically). Nothing else |
| Account permissions | none |

## Deploy

Pick one:

**Dashboard (no install):** Cloudflare → Workers & Pages → Create → Worker → name `allotcheck-cron` → paste `worker.js` → Deploy.
Then Settings → Variables and secrets: add a variable `REPO` = `SayanDas3108/allotcheck-data` and a **secret** `GH_TOKEN` = the token.
Settings → Triggers → Cron Triggers → add `40 * * * *`.

**Wrangler:** from this folder, `npx wrangler deploy`, then `npx wrangler secret put GH_TOKEN` and paste the token.

## Check

Workers → `allotcheck-cron` → Logs: each hourly run logs one line per workflow ("nothing to do" or "dispatch HTTP 204").
The Worker's own address answers `allotcheck-data cron fallback 2` when version 2 is deployed.
The Worker's URL only answers with a fixed line; it never starts a check, so nobody else can trigger dispatches through it.
