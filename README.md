# State Department Foreign-Aid Master Database

**Search it:** https://yobiebenjamin.github.io/state-foreign-aid-master/ ·
companion to the [USAID Project Master Database](https://github.com/YobieBenjamin/usaid-project-master)

Yobie Benjamin | yobie AT ieee DOT org | [linkedin.com/in/yobie](https://www.linkedin.com/in/yobie)

An open, searchable record of the foreign-aid awards the U.S. Department of State funds or administers since
USAID was shut down in 2025, the former USAID awards State inherited, and how they relate to USAID's project history.

> **Status:** independent research project, not an official U.S. government product. Read
> [section 8, Known problems and limitations](#8-known-problems-limitations-and-risks) before relying on any figure.

## Contents
1. [Why this exists](#1-why-this-exists)
2. [What you can find](#2-what-you-can-find)
3. [Using the website](#3-using-the-website)
4. [Common questions, step by step](#4-common-questions-step-by-step)
5. [What each column means](#5-what-each-column-means)
6. [How awards are selected and classified](#6-how-awards-are-selected-and-classified)
7. [Where the data comes from](#7-where-the-data-comes-from)
8. [Known problems, limitations and risks](#8-known-problems-limitations-and-risks)
9. [Downloading and verifying the data](#9-downloading-and-verifying-the-data)
10. [For developers: rebuild, validation, layout](#10-for-developers)
11. [How to cite](#11-how-to-cite)

---

## 1. Why this exists

On 1 July 2025 the Department of State took over the foreign-assistance awards USAID used to administer. The
Government Accountability Office ([GAO-26-108607](https://www.gao.gov/products/gao-26-108607)) found that USAID
terminated about 6,780 of its 7,510 awards (worth $79.1 billion over their lives) and that roughly $52.1 billion
in remaining awards moved to State's management. GAO also found State "lacks complete and accurate data about
foreign assistance awards". No government site lists, in one place, which aid programs State now pays for and how
they relate to what USAID ran. ForeignAssistance.gov, the usual source, has not been updated since September 2024.

This project builds that list from the public award records in USAspending.gov, links it to the USAID Project
Master Database, and adds the new "America First" bilateral health agreements and State's funding notices.

## 2. What you can find

From the latest build ([`results/REPORT.md`](results/REPORT.md); numbers change weekly):

| | |
|---|---|
| Foreign-aid awards with activity since 1 Oct 2024 (FY2025 onward) | about 14,700 |
| — currently funded (end date ahead and new money since FY2025) | about 1,780 awards, $23.5 billion |
| — former USAID awards now administered by State | about 5,860 (about 810 still active) |
| — awards made by State itself | about 8,820 |
| Awards linked to a USAID project by award number | about 3,060 |
| New State awards with a *possible* USAID predecessor (inferred) | about 800 |
| Countries | 189 |
| America First bilateral health agreements (KFF tracker) | 36 countries |

## 3. Using the website

- **Awards tab** (opens on *currently funded* awards): search titles, recipients, award numbers or USAID project
  names, and filter by country, status, origin (State vs former USAID), link to USAID, instrument (grants vs
  contracts), sector and minimum amount. Click any award for its full record, amounts by fiscal year, links to
  USAspending.gov and to the related USAID project.
- **Health agreements**: the America First bilateral global-health agreements by country.
- **Funding notices**: State Department notices from Grants.gov (see the known problem in §8.1).
- **Countries**: awards and money by country; click a country to see its awards.
- **SQL**: run any read-only query in your browser (DuckDB). **About & download**: every file.
- Every view can be downloaded as CSV; the URL keeps your filters so you can share a search.

## 4. Common questions, step by step

- **"What is State still funding in Kenya?"** Awards tab → country *Kenya* → status *Currently funded*.
- **"Which USAID projects are still alive under State?"** Awards → link *Same award as a USAID project* → status
  *Currently funded*. Each row names the USAID project; click through to its history.
- **"Did a new State award replace a USAID project?"** Awards → origin *New State awards* → link *Possible USAID
  predecessor*. These links are **inferred** (same implementing partner in the same country) and must be checked.
- **"Which awards were cut?"** SQL tab → example *ended early, money pulled back* (a signal, not a confirmed termination).
- **"How much did State promise Nigeria under the health MOU?"** Health agreements tab.

## 5. What each column means

### `state_awards` (one row per award)
| column | meaning |
|---|---|
| `award_key` | USAspending's unique award key (use it in the USAspending link) |
| `award_id`, `parent_award_id` | contract number (PIID) or grant number (FAIN); parent IDV for task orders |
| `title`, `description` | first line and full text of the award description as reported |
| `origin` | *Former USAID award* (USAID record or USAID-format number such as `72…`/`AID-…`) or *State award* |
| `administered_by` | Department of State, noting where the latest record is still a USAID record |
| `status` | *active* (current end date in the future), *ended*, *unknown* |
| `currently_funded` | active **and** net new obligations since 1 Oct 2024 |
| `ended_early_signal` | ended since 20 Jan 2025 with money de-obligated (contracts: also before the planned end) |
| `instrument`, `award_type` | Assistance (grant/cooperative agreement) or Contract, and the detailed type |
| `recipient`, `recipient_uei`, `recipient_country` | the prime recipient |
| `countries`, `iso3`, `n_countries` | place(s) of performance, standardized |
| `sector`, `assistance_listing` | assistance listing (CFDA) title/number, or product-service description for contracts |
| `awarding_office`, `funding_office`, `federal_accounts` | who made and who paid for the award; Treasury accounts |
| `fa_basis` | why the award counts as foreign aid (see §6) |
| `start_date`, `end_date`, `potential_end_date`, `last_action_date` | period of performance |
| `obligated_since_fy_from_usd`, `obligated_fyYYYY_usd` | net obligations (new money minus de-obligations) since FY2025, and by fiscal year |
| `obligated_since_transfer_usd` | net obligations since 1 July 2025 |
| `deobligated_usd` | money taken back since FY2025 (negative) |
| `total_obligated_usd`, `total_outlayed_usd`, `potential_value_usd` | lifetime figures as reported by USAspending |
| `usaid_project_uid`, `usaid_project_title`, `usaid_link` | the USAID project sharing this award's number |
| `possible_usaid_predecessors`, `predecessor_basis` | inferred predecessors for new State awards (up to 3) |
| `usaspending_url` | the official award page |

### Other tables
- `state_by_country`: awards, currently funded awards, former-USAID vs State awards, and obligations per country
  (single-country awards only in the dollar column; multi-country awards shown separately at full value).
- `health_compacts`: the KFF tracker table (country, agreement date, total, U.S. and country funding).
- `funding_opportunities`: Grants.gov notices (number, title, bureau, dates, estimated funding, ceiling, link).
- `federal_accounts`: every State/USAID Treasury account seen and whether it was counted as foreign aid.

## 6. How awards are selected and classified

1. **Source records.** USAspending award archive files for the Department of State (agency 019) and USAID (072),
   contracts and assistance, for fiscal years 2025 onward. Transactions are grouped into one row per award.
2. **Foreign aid, not embassy operations.** State's files include embassy guards, construction, IT, consular work
   and exchanges. An award is kept when (in this order):
   1. it is a USAID record or carries a USAID-format award number, or
   2. it is paid from a foreign-aid federal account (Global Health Programs, Migration and Refugee Assistance,
      International Narcotics Control and Law Enforcement, Economic Support Fund, NADR, Peacekeeping, etc. —
      classified each build by account title, see `federal_accounts.csv`), or
   3. account data is missing and it has a foreign-aid assistance listing or bureau.
   Contracts paid from operations accounts, and educational and cultural exchanges, are left out.
3. **Linking to USAID.** Award numbers are normalized and matched to every award and activity number in the USAID
   Project Master Database. For new State awards with no match, a *possible predecessor* is suggested when a USAID
   project active since 2023 had the same implementing partner (fuzzy name match ≥ 92/100) in the same country.

## 7. Where the data comes from

| source | used for | refresh |
|---|---|---|
| [USAspending.gov award data archive](https://www.usaspending.gov/download_center/award_data_archive) (State 019, USAID 072) | the awards | monthly upstream; weekly here |
| [USAspending federal accounts API](https://api.usaspending.gov/) | foreign-aid account classification | weekly |
| [USAID Project Master Database](https://github.com/YobieBenjamin/usaid-project-master) | links to USAID projects | as published |
| [KFF tracker of the America First bilateral health agreements](https://www.kff.org/global-health-policy/kff-tracker-america-first-mou-bilateral-global-health-agreements/) | health agreements | when KFF updates |
| [Grants.gov API](https://grants.gov/api) | State funding notices | weekly |

U.S. Government records are public domain. The health-agreement table is compiled by **KFF**; it is reproduced for
research with attribution — check [KFF's terms](https://www.kff.org/terms-of-use/) before reusing it elsewhere.

### Page-load count

Each page, the app and every static page, loads one small image from [hits.sh](https://hits.sh/), an open-source hit
counter ([github.com/silentsoft/hits](https://github.com/silentsoft/hits)), at the very bottom of the page. Each
load of the image adds one to this site's count, and the image shows the site's running total. It counts page loads,
not people, and bots are included; it loads with the page, so every page load is counted. Like any image request, it sends hits.sh the visitor's IP address and browser details; the image is
requested without a referrer. The site sets no cookies and runs no analytics script. The per-day counts are public
at https://hits.sh/yobiebenjamin.github.io/state-foreign-aid-master/. The counter is set in `site.config.json`
(`hits`); an empty value removes the image and `https://hits.sh` from the Content-Security-Policy.

## 8. Known problems, limitations and risks

### 8.1 Defects in the current build
- **Funding notices: 0.** The latest build retrieved no Grants.gov notices, so the Funding notices tab is empty.
  The search request used agency code `DOS`, which returned nothing; this needs a fix (likely the agency filter
  format) and a validation check so an empty result fails the build instead of publishing silently.
- **Some USAspending files were missing** in the latest run (its download service refuses some automated
  requests). Awards from those files are absent until a later run succeeds; the report lists what was missing.

### 8.2 Coverage gaps
- **Only USAspending-reported prime awards.** Sub-awards, government-to-government transfers without an award,
  contributions to international organizations recorded outside award data, and money not yet reported are missing.
- **Reporting lag.** Agencies report to USAspending weeks to months late; the current fiscal year is thin (FY2027
  shows only about $9 million so far). Recent months will rise as reports arrive.
- **Only State and USAID.** Aid run by other agencies — MCC, DFC, HHS/CDC (including PEPFAR money implemented by
  CDC), Treasury, Defense — is not included.
- **Window starts 1 Oct 2024.** Awards with no transaction since then are not in this database (see the USAID database).
- **GAO reports State's own award data is incomplete**; this database inherits whatever State reports.

### 8.3 Classification and linking risks
- **"Foreign aid" is decided by rules**, not by an official flag. Some aid may be excluded (e.g. paid from an
  operations account), and some non-aid may be included (e.g. an office name that matches). `fa_basis` shows why
  each award was kept so you can filter by the rule you trust.
- **"Former USAID" partly relies on award-number patterns** (`72…`, `AID-…`); a State award with such a number
  would be misclassified.
- **Possible predecessors are inferred** by fuzzy matching of organization names in the same country. Large
  partners (e.g. international NGOs and UN agencies) appear in many countries and programs, so false positives are
  likely. Treat them as leads.
- **"Ended early" is a heuristic** (ended since 20 Jan 2025 with money de-obligated). It misses terminations not
  yet reported and flags some normal close-outs. About 1,900 awards are flagged.

### 8.4 Interpretation risks
- **Country = place of performance**, not beneficiary. The United States ($8.1 billion), Switzerland ($5.9 billion,
  Geneva-based UN agencies), Austria and Qatar rank high because awards are performed or paid there, not because
  they receive aid.
- **Obligations are not spending**, and net obligations can be negative (about 4,200 awards have more money taken
  back than added in the window).
- **Lifetime totals** (`total_obligated_usd`) include money obligated before FY2025, possibly by USAID.
- **Health agreements are commitments** for 2026–2030 between governments, not awards, and are not added to award totals.
- Amounts are nominal U.S. dollars.

### 8.5 Reproducibility, maintenance and security
- Counts change weekly as USAspending republishes files and late reports arrive; cite the build date shown on the site.
- The site loads a ~34 MB database engine plus data in the browser; first load on a phone can be slow.
- Validation checks plausibility (enough awards, both origins present, positive totals, links to USAID, many
  countries) — not the accuracy of each record. It currently does **not** fail when funding notices are empty.
- See [SECURITY.md](SECURITY.md) for how to verify that the data and site are genuine.

## 9. Downloading and verifying the data

| file | contents |
|---|---|
| `results/state_awards.parquet`, `results/state_awards.csv.gz` | every award (all columns) |
| `results/state_by_country.csv` | country summary |
| `results/health_compacts.csv` | health agreements |
| `results/funding_opportunities.csv` | funding notices |
| `results/federal_accounts.csv` | accounts and whether they count as aid |
| `results/REPORT.md`, `results/stats.json` | build report and validation |
| [Releases](../../releases) | each build as one zip, with a ready-to-query DuckDB file |

Verify a file: `shasum -a 256 -c SHA256SUMS` in `results/`, or `gh attestation verify results/<file> -R YobieBenjamin/state-foreign-aid-master`.

## 10. For developers

```bash
./run.sh              # downloads every source, builds output/, validates itself (exit 1 if it fails)
./run.sh --selftest   # offline test on synthetic data shaped like the real sources
./run.sh --publish    # build, then publish results/ and a GitHub Release
```

The GitHub Actions workflow runs the full build every Monday (and on demand), publishes only when validation
passes, attests the published files, and keeps the run log on the `ci-logs` branch. Layout: `state_pipeline.py`
(download, classify, link, validate), `index.html` + `site/src/app.js` (explorer, bundled to `site/app.js`),
`site/duckdb` (self-hosted DuckDB-WASM), `publish.sh`, `.github/workflows/`.

### Static pages for search engines and AI assistants
The explorer is a JavaScript app, which crawlers and AI assistants read poorly, so a static layer is generated
from `results/` ([`findability_pages.py`](findability_pages.py), renderer [`findability.py`](findability.py), the same
file as in the Federal Budget Explorer and the USAID Project Explorer); nothing in it is written by hand. It is
regenerated by `publish.sh` and by the workflow **Static pages for search engines and AI assistants** whenever
`results/` or the generator changes. Until the first data build is published it has the hub and the methodology.

| pages | URL | JSON |
|---|---|---|
| hub with key figures | `aid/` | `api/index.json` |
| country (3 awards or more) | `aid/country/<country>/` | `api/country/<country>.json` |
| administering agency | `aid/agency/<agency>/` | `api/agency/<agency>.json` |
| awarding office / bureau (3 awards or more) | `aid/office/<office>/` | `api/office/<office>.json` |
| program area (sector, 3 awards or more) | `aid/sector/<sector>/` | `api/sector/<sector>.json` |
| methodology | `aid/methodology/` | `api/methodology.json` |

Each page works without JavaScript and has one H1, a summary sentence from neutral templates (no judgment words),
figures, an inline SVG chart of obligations by fiscal year, sources, related pages, the date of the data, a citation
line and a deep link into the explorer; the head has a unique title and description, a canonical URL, Open Graph
and Twitter tags with a generated share image, and JSON-LD (`BreadcrumbList` everywhere, schema.org `Dataset` on the
data pages and the explorer's home). Crawl files: `sitemap.xml`, `robots.txt` (every crawler allowed, AI crawlers
named), `llms.txt` and `llms-full.txt`, `CITATION.cff`. `findability-manifest.txt` lists the SHA-256 of every
generated file and is signed with a build-provenance attestation.

- **Base URL**: `base_url` in [`site.config.json`](site.config.json), the one place to change for a custom domain.
- **Google and Bing**: the owner's public verification tokens are in `site.config.json`; the generator writes
  `google4b4aac9a83330270.html`, `BingSiteAuth.xml` and the home-page meta tags (committed copies serve them before
  the first generation). Then: Verify in Google Search Console and Bing Webmaster Tools, and submit `sitemap.xml`.
- **IndexNow**: changed URLs are sent to `api.indexnow.org` after each change (Bing, DuckDuckGo and others); the
  key is public by design; a failed ping only warns.

Run locally: `python3 findability_pages.py`, `python3 findability.py check .`, `python3 tests/findability_test.py`.

## 11. How to cite

Benjamin, Y. (2026). *State Department Foreign-Aid Master Database* [Data set].
https://github.com/YobieBenjamin/state-foreign-aid-master. Cite the build date, and the underlying sources
(USAspending.gov; KFF for the health agreements). Code: MIT. Data: U.S. Government works; KFF table per KFF's terms.
