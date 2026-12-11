// Fallback scheduler for allotcheck-data, in case GitHub's own cron doesn't fire.
// Cloudflare cron trigger → if the last fetch.yml run started more than STALE_H hours ago, start one
// (workflow_dispatch); same for health.yml. It only starts the repo's own workflows; it reads and sends no data.
const STALE_H = { "fetch.yml": 6.5, "health.yml": 3.5 };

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

async function kick(env, wf, staleH) {
  const r = await gh(env, `/actions/workflows/${wf}/runs?per_page=1`);
  if (!r.ok) return `${wf}: list HTTP ${r.status}`;
  const last = (await r.json()).workflow_runs?.[0];
  const ageH = last ? (Date.now() - Date.parse(last.created_at)) / 3.6e6 : Infinity;
  if (ageH < staleH) return `${wf}: last run ${ageH.toFixed(1)} h ago, nothing to do`;
  const d = await gh(env, `/actions/workflows/${wf}/dispatches`, { method: "POST", body: JSON.stringify({ ref: "main" }) });
  return `${wf}: last run ${ageH.toFixed(1)} h ago → dispatch HTTP ${d.status}`;
}

async function run(env) {
  const out = [];
  for (const [wf, h] of Object.entries(STALE_H)) out.push(await kick(env, wf, h));
  console.log(out.join(" | "));
  return out;
}

export default {
  async scheduled(_event, env, ctx) { ctx.waitUntil(run(env)); },
  async fetch() { return new Response("allotcheck-data cron fallback\n", { headers: { "content-type": "text/plain" } }); },
};
