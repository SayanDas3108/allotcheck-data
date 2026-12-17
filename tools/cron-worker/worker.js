// Fallback scheduler for allotcheck-data, in case GitHub's own cron doesn't fire. Version 2 (17 Dec 2026).
// Cloudflare cron trigger, every hour → if the last run of a workflow started more than STALE_H hours ago, start one
// (workflow_dispatch); a workflow GitHub has switched off (60 days without activity) is switched on first.
// Once a day it tells the watchdog workflow when its own token expires (GitHub sends that date with every answer), so a
// warning arrives 14 days before. It only starts the repo's own workflows; it reads and sends no other data.
const STALE_H = { "fetch.yml": 6.5, "health.yml": 3.5 };
const DAILY_HOUR_UTC = 5;

async function gh(env, path, init = {}) {
  return fetch(`https://api.github.com/repos/${env.REPO}${path}`, {
    ...init,
    headers: {
      Authorization: `Bearer ${env.GH_TOKEN}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "allotcheck-cron-fallback",
    },
  });
}

const start = (env, wf, inputs) =>
  gh(env, `/actions/workflows/${wf}/dispatches`, { method: "POST", body: JSON.stringify({ ref: "main", ...(inputs ? { inputs } : {}) }) });

async function kick(env, wf, staleH) {
  const r = await gh(env, `/actions/workflows/${wf}/runs?per_page=1`);
  if (!r.ok) return `${wf}: list HTTP ${r.status}`;
  const last = (await r.json()).workflow_runs?.[0];
  const ageH = last ? (Date.now() - Date.parse(last.created_at)) / 3.6e6 : Infinity;
  if (ageH < staleH) return `${wf}: last run ${ageH.toFixed(1)} h ago, nothing to do`;
  let d = await start(env, wf);
  let note = "";
  if (!d.ok) {
    const on = await gh(env, `/actions/workflows/${wf}/enable`, { method: "PUT" });
    note = `, switched on HTTP ${on.status}`;
    d = await start(env, wf);
  }
  return `${wf}: last run ${ageH.toFixed(1)} h ago${note} → dispatch HTTP ${d.status}`;
}

// "2027-12-12 10:00:00 UTC", or "never" when GitHub sends no date (a token without expiration).
async function tellExpiry(env) {
  const r = await gh(env, "/actions/workflows/watchdog.yml");
  if (!r.ok) return `watchdog: HTTP ${r.status}`;
  const expires = r.headers.get("github-authentication-token-expiration") || "never";
  const d = await start(env, "watchdog.yml", { token_expires: expires });
  return `token expires: ${expires} → watchdog HTTP ${d.status}`;
}

async function run(env, hour) {
  const out = [];
  for (const [wf, h] of Object.entries(STALE_H)) out.push(await kick(env, wf, h));
  if (hour === DAILY_HOUR_UTC) out.push(await tellExpiry(env));
  console.log(out.join(" | "));
  return out;
}

export default {
  async scheduled(event, env, ctx) { ctx.waitUntil(run(env, new Date(event.scheduledTime).getUTCHours())); },
  async fetch() { return new Response("allotcheck-data cron fallback 2\n", { headers: { "content-type": "text/plain" } }); },
};
