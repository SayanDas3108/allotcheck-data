# Cron fallback (Cloudflare Worker)

GitHub sometimes doesn't fire scheduled workflows (`on: schedule`). This Worker runs every hour at :40 on Cloudflare
and starts `fetch.yml` if its last run is more than 6.5 h old, and `health.yml` if more than 3.5 h old
(`workflow_dispatch`). It does nothing else: no data is read or sent, and when GitHub's own schedule works it never dispatches.

## Token (create it once)

GitHub → Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → Generate new token:

| Field | Value |
|---|---|
| Name | `allotcheck-cron` |
| Expiration | 1 year (put a reminder in your calendar) |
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
The Worker's URL only answers with a fixed line; it never starts a check, so nobody else can trigger dispatches through it.
