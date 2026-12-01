# State Department foreign-aid master database

**Search it:** https://yobiebenjamin.github.io/state-foreign-aid-master/ ·
companion to the [USAID Project Master Database](https://github.com/YobieBenjamin/usaid-project-master)

Yobie Benjamin | yobie AT ieee DOT org | [linkedin.com/in/yobie](https://www.linkedin.com/in/yobie)

On 1 July 2025 the U.S. Department of State took over the foreign-assistance awards USAID used to
administer. GAO ([GAO-26-108607](https://www.gao.gov/products/gao-26-108607)) found USAID terminated
about 6,780 of its 7,510 awards and that about $52.1 billion in remaining awards moved under State's
management. No government site lists in one place which aid programs State now pays for and how they
relate to what USAID ran. This repository builds that list, one row per award, and links it back to
USAID project history.

## One command

```bash
./run.sh              # downloads every source, builds output/, validates itself (exit code 1 if it fails)
./run.sh --selftest   # offline test on synthetic data
./run.sh --publish    # build, then publish results/ and a GitHub Release
```

The GitHub Actions workflow runs the full build every Monday and on demand (Actions → *Build State
foreign-aid master* → Run workflow), and publishes only if validation passes.

## What's in it

| file | contents |
|---|---|
| `results/state_awards.parquet` / `.csv.gz` | **One row per award**: State foreign-aid awards plus former USAID awards, FY2025 onward |
| `results/state_by_country.csv` | awards, currently funded awards and obligations per country |
| `results/health_compacts.csv` | America First bilateral global-health agreements (KFF tracker) |
| `results/funding_opportunities.csv` | State Department funding notices on Grants.gov since January 2025 |
| `results/federal_accounts.csv` | every State/USAID federal account and whether it was counted as foreign aid |
| `results/REPORT.md`, `stats.json` | build report and validation |

### Key `state_awards` columns
`award_key` (USAspending unique key) · `award_id` · `title` · `description` · `origin`
(*State award* / *Former USAID award*) · `administered_by` · `status` (*active* / *ended*) ·
`currently_funded` · `ended_early_signal` · `instrument` · `recipient` · `countries` / `iso3` ·
`sector` · `assistance_listing` · `awarding_office` · `funding_office` · `federal_accounts` ·
`fa_basis` (why it counts as aid) · `start_date` / `end_date` / `potential_end_date` ·
`obligated_since_fy_from_usd` · `obligated_fyYYYY_usd` · `obligated_since_transfer_usd` ·
`deobligated_usd` · `total_obligated_usd` · `total_outlayed_usd` · **`usaid_project_uid`** /
`usaid_project_title` / `usaid_link` · **`possible_usaid_predecessors`** / `predecessor_basis` ·
`usaspending_url`

## How it decides

- **Foreign aid, not embassy operations.** State's award files include embassy guards, IT,
  construction, consular work and exchanges. An award is kept when it is a USAID record or carries a
  USAID award number; or is paid from a foreign-aid federal account (Global Health Programs, Migration
  and Refugee Assistance, International Narcotics Control and Law Enforcement, Economic Support Fund,
  NADR, Peacekeeping, and so on, classified by account title every build and listed in
  `federal_accounts.csv`); or, when accounts are missing, has a foreign-aid assistance listing or bureau.
  Educational and cultural exchanges are left out.
- **Currently funded** = end date in the future and net new obligations since 1 October 2024.
- **Former USAID award** = made by USAID (USAID record, or a USAID award-number format such as
  `72…` / `AID-…`), now administered by State. Its transactions under both agencies are merged into one row.
- **Linked to USAID** = the award number appears in the USAID Project Master Database (`usaid_link = same award number`).
- **Possible USAID predecessor** (new State awards only) = a USAID project active since 2023 with the
  same implementing partner (fuzzy name match ≥ 92) in the same country. Inferred, not official; check it.
- **Ended early signal** = ended since 20 January 2025 with money de-obligated (contracts: also before the planned end).
- Amounts are nominal US dollars of net obligations; multi-country awards are never split across countries.

## Not included

Aid run by other agencies (MCC, DFC, HHS/CDC, Treasury, Defense); sub-awards; money State moves to
other agencies or multilaterals without a USAspending award; and anything not yet reported to
USAspending (reporting lags by weeks to months). ForeignAssistance.gov has not been updated since
September 2024, so it is not used.

## Sources

| source | used for |
|---|---|
| [USAspending.gov award data archive](https://www.usaspending.gov/download_center/award_data_archive) — Department of State (019) and USAID (072), contracts and assistance | the awards |
| [USAspending federal accounts API](https://api.usaspending.gov/) | foreign-aid account classification |
| [USAID Project Master Database](https://github.com/YobieBenjamin/usaid-project-master) | links to USAID projects |
| [KFF tracker of America First bilateral global-health agreements](https://www.kff.org/global-health-policy/kff-tracker-america-first-mou-bilateral-global-health-agreements/) | health agreements |
| [Grants.gov API](https://grants.gov/api) (agency DOS) | funding notices |

## License and citation

Code: MIT. Data: U.S. Government works; the health-agreement table is compiled by KFF. Cite as in
[`CITATION.cff`](CITATION.cff).
