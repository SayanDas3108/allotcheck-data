# allotcheck-data

Public IPO data for the AllotCheck Android app, built automatically by GitHub Actions. **No personal data**: no PANs,
no users, no devices, no analytics. Not investment advice. Unofficial grey-market figures live only in `/v1/gmp.json`,
each with its source, link and time; a test fails if one reaches an official file.

| URL | What |
|---|---|
| `/v1/ipos.json` | IPO master: dates, band, lot, full issue size (pre-anchor), registrar, lead managers, objects, financials, strengths/risks, reservation, fresh/OFS, shareholder quota, documents, official issue price, listings |
| `/v1/history.json` | Listed IPOs: official issue price, BSE listing-day open/high/low, final subscription, with source links |
| `/v1/rules.json` | The switches of `rules/rules.json` + investor limits, times and tax rates, each **read from its official document** (`allotdata/rules.py`): SEBI's ICDR FAQs, ICDR Regulations and General Information Document, the Finance Bill. Page and read date per value; the sentence it came from is in `data/rules_read.json`. A sentence that is no longer there = no value, and the run fails |
| `/v1/gmp.json` | **Unofficial**: GMP by day per IPO and unlisted-share dealer quotes by day, from third-party sites (`allotdata/greymarket.py`). Never part of the official data, never used for sorting, odds or history. Off switch: `rules/rules.json` → `"features": {"greyMarket": false}` |
| `rules.json` → `features.bseAutomation` | Switch for everything automated with BSE (missing = **on**). `false`: the phones stop reading BSE; this service reads no bhavcopy and no BSE page, empties `listings` / `listingDays` and its stored BSE figures. After switching back on, run `fetch.py --backfill 730` once. (Old versions stay in the git history.) |
| `/status.json` | Last run: time, ok, each source's state, counts, needs-review count |

The app's privacy policy is `public/privacy/index.html` (https://allotcheck-data.pages.dev/privacy), built from the app repo's `docs/PRIVACY.md` by `tools/privacy_page.py`; the fetcher never touches it.

Served by **Cloudflare Pages** (deploys each commit, output folder `public`) with **GitHub Pages** as backup. The app
tries Cloudflare → GitHub Pages → its own cache.

## Pipeline (`fetch.py`, every 6 h + manual)

| Step | Source | Notes |
|---|---|---|
| 1 | SEBI "Red Herring Prospectus filed with RoC" | A record per IPO; the RHP (or, without one, the Prospectus) is read once: registrar (cover block only, never a lead manager), lead managers, face value, fresh/OFS, objects, restated financials, contacts, reservation, strengths, risks, shareholder quota, close date |
| 2 | SEBI "Final Offer Documents" | Prospectus cover → official issue price ("at a price of ₹X per equity share … offer price"; not the employee-discount or pre-IPO price) |
| 3b | Basis of Allotment | The registrar's post-issue advert (SEBI ICDR format) → category-wise applications received, valid counts and minimum-bid ratio where the table is complete, shares reserved, minimum bid, final subscription. Found via the BSE issue page link, else on the **company's own website as declared on its RHP/Prospectus cover**. Published only when the table adds up and the document names the company |
| 3f | **Subscription history** (`allotdata/boahistory.py`, `allotdata/mufg.py`) | For every listing day without a final subscription: the "Basis Of Allotment" PDF on MUFG Intime's public page (only numbers the page itself has listed, `data/mufg_ids.json`; never guessed), else the company's own website. At most 10 sites a run, each site 3 times, 30 days apart; tries and reasons in `data/boa_history.json`. Scans are read with Tesseract. Accepted only when the document names the company and the issue price, every "times" equals shares applied ÷ reserved, and the table adds up. → `odds_archive.json` → `odds.json`: only the extracted numbers and dates, source "Basis of Allotment (company filing)", no document and no link to a copy. |
| 4 | BSE bhavcopy (public CSV download; works from GitHub) | Listing-day open/high/low → `history.json` (with the Basis of Allotment subscription and the Prospectus price) |
| 3c | RHP "Basis for Offer Price" + promoters' average cost | `preIpo` (`allotdata/preipo.py`): primary issues, secondary transfers, WACA, promoters' cost, each with date, price, type and RHP page; only when price × shares matches the stated total |
| 3d | SEBI-registered research analysts' own pages (`allotdata/analysts.py`: Canara Bank Securities INH000001253, KC Securities INH000001428, Sushil Finance INH000000867; numbers checked on SEBI's register 15 Dec 2026) | `analysts`: name, SEBI number, verdict word(s), date, link, for open and upcoming IPOs. No report text. A site that refuses us or whose terms forbid automated access is skipped |
| 3e | Unofficial figures (`allotdata/greymarket.py`): GMPWatch (first), IPOGyani (only when GMPWatch has nothing) for GMP; Planify for unlisted-share dealer quotes. robots.txt allows the pages and no legal page of theirs forbids automated access or reuse (read 16 Dec 2026; read again before adding a source) | `gmp.json`. Skipped on refusal; no chart mixes two sources |
| 3f | IPO list of GMPWatch and IPOGyani (`allotdata/weblist.py`): name, dates, price band, lot, exchange only. Not used: Groww (terms IV.2 forbid copying or entering its content into a database, read 17 Dec 2026), Chittorgarh (forbids automated access) | `fallback.json`, which the app uses only while it can't read an exchange's own list, labelled with the site's name. Also the daily coverage check: `data/coverage.json`, and a needs-review issue when an open mainboard IPO is missing from our records |
| 4b | Backfill (`--backfill N`) | SEBI Final Offer Documents for the last N days (browser walk of the list) → Prospectus → company's Basis of Allotment → BSE bhavcopy. History rows only; every skipped IPO is logged with its reason in `data/backfill.json` |
| 5 | Build | `checks.py` gates every section. One GitHub Issue (`needs-review`) per IPO lists the core sections (financials, objects of the issue, issue size) whose heading is in the document but whose content wasn't read; sections the document doesn't have yet (e.g. amounts still "[●]") open nothing. Closed automatically when fixed |

Hosts fetched: `www.sebi.gov.in`, `www.canmoney.in`, `kcsecurities.com`, `www.sushilfinance.com` (analyst views), `www.gmpwatch.in`, `ipogyani.com`, `www.planify.in` (unofficial figures), `www.bseindia.com` (bhavcopy download only; its pages refuse servers and are read by each phone for itself), `in.mpms.mufg.com` (public page and the document it links), and each company's own
domain from its SEBI-filed cover (only that domain, robots.txt obeyed). Nothing is read from NSE by this service (the app reads NSE's public issue pages on the phone; switch: `features.nseAutomation` in rules.json).
Registrar sites
(KFintech `ipo.kfintech.com` behind a bot-defence script, Bigshare: HTTP 403) are not used. Cameo, Skyline and Maashitla publish a Basis of Allotment for a few
SME issues only (checked 16 Dec 2026). A document that a company's own page links on another host (its CDN) is opened, only that file; never one on NSE's or BSE's
hosts.

Rules: polite client (honest User-Agent, robots.txt, ≥ 3 s between requests to a host, disk cache), official sources
only (except `gmp.json`), no private APIs, no getting round bot protection, never a guessed number.

## Workflows

| Workflow | When | Fails if |
|---|---|---|
| `fetch.yml` | every 6 h, manual (`backfill_days` input for history) | `fetch.py` failed (data is still committed) |
| `health.yml` | every 3 h | `status.json` older than 12 h or the last run failed (repo copy, GitHub Pages, and Cloudflare if the repo variable `CF_PAGES_URL` is set) |
| `keepalive.yml` | daily | a schedule was switched off (it switches every one on again) or no fetch succeeded in 24 h |
| `adapter-health.yml` | daily | a registrar page changed (opens an issue); pages are loaded without a PAN |
| `watchdog.yml` | after every run, every 6 h, daily from the Worker | Never fails for others: it opens one issue, assigned to the owner (= an e-mail), when a workflow failed twice in a row, a token expires within 14 days, or the Worker is silent for 3 days; starts a failed fetch again (3 times at most); closes its issues itself |
| `tests.yml` | push / PR | unit tests fail |
| `provenance.yml` | every push that isn't the bot's | somebody changed a file in `data/` or `public/` by hand (the privacy page may be edited) |

## Without anyone watching

- Nothing here needs a PC: every producer is a step of `fetch.yml`. By hand only: `rules/rules.json` (the owner's switches, no figures) and
  `adapters/` (signed with a key that exists only on the owner's PC, `tools/sign_adapters.py`).
- Time limits: 45 s without a byte = no answer; a host is left alone for the run after 3 of those; 20 min per optional step; no new request after 150 min;
  the build always runs. A network failure never marks a document as read.
- `requirements.txt` is pinned, and the unit tests run on push only, so neither a new library release nor a calendar date can stop the data.
- Secrets: none in this repository (`GITHUB_TOKEN` is made by GitHub for each run). One outside: `GH_TOKEN` in the Cloudflare Worker (`tools/cron-worker`).
  Without it only the hourly double-check stops.

## Local

```
pip install -r requirements.txt && python -m playwright install chromium
python -m unittest discover -s tests -t .
python fetch.py
python fetch.py --backfill 730      # with two years of history (SEBI prospectuses + bhavcopy)
```
