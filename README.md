# allotcheck-data

Public IPO data for the AllotCheck Android app, built automatically by GitHub Actions. **No personal data**: no PANs,
no users, no devices, no analytics. No GMP (grey market premium) anywhere; a test fails if a GMP field reaches the JSON.
Not investment advice.

| URL | What |
|---|---|
| `/v1/ipos.json` | IPO master: dates, band, lot, full issue size (pre-anchor), registrar, lead managers, objects, financials, strengths/risks, reservation, fresh/OFS, shareholder quota, documents, official issue price, listings |
| `/v1/history.json` | Listed IPOs: official issue price, BSE listing-day open/high/low, final subscription, with source links |
| `/status.json` | Last run: time, ok, each source's state, counts, needs-review count |

Served by **Cloudflare Pages** (deploys each commit, output folder `public`) with **GitHub Pages** as backup. The app
tries Cloudflare → GitHub Pages → its own cache.

## Pipeline (`fetch.py`, every 6 h + manual)

| Step | Source | Notes |
|---|---|---|
| 1 | SEBI "Red Herring Prospectus filed with RoC" | A record per IPO; the RHP is read once: registrar, lead managers, face value, fresh/OFS, objects, restated financials, contacts, reservation, strengths, risks, shareholder quota |
| 2 | SEBI "Final Offer Documents" | Prospectus cover → official issue price ("at a price of ₹X per equity share … offer price") |
| 3 | BSE issue pages (Playwright, headless) | Dates, band, lot, share count **before** the anchor notice (= full issue size), final subscription. If BSE refuses (401/403/429 or redirect), the step stops for that run and is logged in `status.json`; live data then stays on the phone |
| 4 | BSE bhavcopy (public CSV) | Listing-day open/high/low → `history.json` |
| 5 | Build | `checks.py` gates every section: numbers parse, years in order, totals add up, short heading + 1–2 sentences. A failing section is left out and becomes a GitHub Issue labelled `needs-review`, closed automatically once it passes |

Rules: polite client (honest User-Agent, robots.txt, ≥ 3 s between requests to a host, disk cache), official sources
only, no private APIs, no getting round bot protection, never a guessed number.

## Workflows

| Workflow | When | Fails if |
|---|---|---|
| `fetch.yml` | every 6 h, manual (`backfill_days` input for history) | `fetch.py` failed (data is still committed) |
| `health.yml` | every 3 h | `status.json` older than 12 h or the last run failed (repo copy, GitHub Pages, and Cloudflare if the repo variable `CF_PAGES_URL` is set) |
| `keepalive.yml` | weekly | the fetch schedule is not active (it re-enables it) or had no success in 24 h |
| `tests.yml` | push / PR | unit tests fail |

## Local

```
pip install -r requirements.txt && python -m playwright install chromium
python -m unittest discover -s tests -t .
python fetch.py --no-bse            # SEBI + bhavcopy only
python fetch.py --backfill 730      # with two years of BSE history
```
