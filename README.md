# allotcheck-data

Public IPO data for the AllotCheck Android app, built automatically by GitHub Actions. **No personal data**: no PANs,
no users, no devices, no analytics. Not investment advice. Unofficial grey-market figures live only in `/v1/gmp.json`,
each with its source, link and time; a test fails if one reaches an official file.

| URL | What |
|---|---|
| `/v1/ipos.json` | IPO master: dates, band, lot, full issue size (pre-anchor), registrar, lead managers, objects, financials, strengths/risks, reservation, fresh/OFS, shareholder quota, documents, official issue price, listings |
| `/v1/history.json` | Listed IPOs: official issue price, BSE listing-day open/high/low, final subscription, with source links |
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
| 3 | BSE issue pages (Playwright, headless) | **BSE answers HTTP 403 to GitHub's runners**, so this step stops and is logged each run; live data stays on the phone |
| 3b | Basis of Allotment | The registrar's post-issue advert (SEBI ICDR format) → category-wise applications received, valid counts and minimum-bid ratio where the table is complete, shares reserved, minimum bid, final subscription. Found via the BSE issue page link, else on the **company's own website as declared on its RHP/Prospectus cover**. Published only when the table adds up and the document names the company |
| 3f | **Subscription history** (`allotdata/boahistory.py`, `allotdata/mufg.py`) | For every listing day without a final subscription: the "Basis Of Allotment" PDF on MUFG Intime's public page (only numbers the page itself has listed, `data/mufg_ids.json`; never guessed), else the company's own website. At most 10 sites a run, each site 3 times, 30 days apart; tries and reasons in `data/boa_history.json`. Scans are read with Tesseract. Accepted only when the document names the company and the issue price, every "times" equals shares applied ÷ reserved, and the table adds up. → `odds_archive.json` → `odds.json`: only the extracted numbers and dates, source "Basis of Allotment (company filing)", no document and no link to a copy. Documents from BSE announcements, read gently on the owner's phone, come in through `tools/add_boa.py` |
| 4 | BSE bhavcopy (public CSV download; works from GitHub) | Listing-day open/high/low → `history.json` (with the Basis of Allotment subscription and the Prospectus price) |
| 3c | RHP "Basis for Offer Price" + promoters' average cost | `preIpo` (`allotdata/preipo.py`): primary issues, secondary transfers, WACA, promoters' cost, each with date, price, type and RHP page; only when price × shares matches the stated total |
| 3d | SEBI-registered research analysts' own pages (`allotdata/analysts.py`: Canara Bank Securities INH000001253, KC Securities INH000001428, Sushil Finance INH000000867; numbers checked on SEBI's register 15 Dec 2026) | `analysts`: name, SEBI number, verdict word(s), date, link, for open and upcoming IPOs. No report text. A site that refuses us or whose terms forbid automated access is skipped |
| 3e | Unofficial figures (`allotdata/greymarket.py`): GMPWatch (first), IPOGyani (only when GMPWatch has nothing) for GMP; Planify for unlisted-share dealer quotes. robots.txt allows the pages and no legal page of theirs forbids automated access or reuse (read 16 Dec 2026; read again before adding a source) | `gmp.json`. Skipped on refusal; no chart mixes two sources |
| 4b | Backfill (`--backfill N`) | SEBI Final Offer Documents for the last N days (browser walk of the list) → Prospectus → company's Basis of Allotment → BSE bhavcopy. History rows only; every skipped IPO is logged with its reason in `data/backfill.json` |
| 5 | Build | `checks.py` gates every section. One GitHub Issue (`needs-review`) per IPO lists the core sections (financials, objects of the issue, issue size) whose heading is in the document but whose content wasn't read; sections the document doesn't have yet (e.g. amounts still "[●]") open nothing. Closed automatically when fixed |

Hosts fetched: `www.sebi.gov.in`, `www.canmoney.in`, `kcsecurities.com`, `www.sushilfinance.com` (analyst views), `www.gmpwatch.in`, `ipogyani.com`, `www.planify.in` (unofficial figures), `www.bseindia.com` (pages refused; bhavcopy download only), `in.mpms.mufg.com` (public page and the document it links), and each company's own
domain from its SEBI-filed cover (only that domain, robots.txt obeyed). Approved but refused from servers, so unused:
`nsearchives.nseindia.com` (NSE archive: HTTP/2 protocol error / timeout to GitHub and to a PC). Registrar sites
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
| `keepalive.yml` | daily | the fetch schedule is not active (it re-enables it) or had no success in 24 h |
| `tests.yml` | push / PR | unit tests fail |

## Local

```
pip install -r requirements.txt && python -m playwright install chromium
python -m unittest discover -s tests -t .
python fetch.py --no-bse            # SEBI + bhavcopy only
python fetch.py --backfill 730      # with two years of BSE history
```
