#!/usr/bin/env python3
"""
State Department foreign-aid master database.

Since 1 July 2025 the Department of State administers what is left of U.S. foreign
assistance that USAID used to run. This pipeline builds one searchable table of the
State-administered foreign-aid awards (new State awards plus the former USAID awards
State inherited), links every former USAID award back to its record in the USAID
project master database, flags likely successors of ended USAID projects, and adds the
America First bilateral global-health agreements and State's funding notices.

One command:  ./run.sh            (venv + deps + all stages, self-validating)
Self-test:    ./run.sh --selftest (offline, synthetic data)

Sources (cached under $STATE_DATA_DIR or ./data; re-runs skip finished work):
  usaspending  USAspending.gov award data archive: Department of State (019) and USAID (072),
               contracts + assistance, FY2025 onward
  accounts     USAspending federal-account list (to tell foreign-aid money from embassy operations)
  usaid        USAID project master database (github.com/YobieBenjamin/usaid-project-master)
  mous         KFF tracker of the America First bilateral global-health MOUs (Table-1.xlsx)
  grants       Grants.gov / Simpler.Grants.gov funding notices from the Department of State
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
import time
import zipfile
from pathlib import Path

csv.field_size_limit(2**31 - 1)

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("STATE_DATA_DIR") or (ROOT / "data"))
RAW = DATA / "raw"
OUT = Path(os.environ.get("STATE_OUTPUT_DIR") or (ROOT / "output"))
UA = "state-foreign-aid-master/1.0 (+https://github.com/YobieBenjamin/state-foreign-aid-master)"

USAS_API = "https://api.usaspending.gov/api/v2"
USAID_PROJECTS_URLS = [
    "https://yobiebenjamin.github.io/usaid-project-master/results/usaid_projects.parquet",
    "https://raw.githubusercontent.com/YobieBenjamin/usaid-project-master/main/results/usaid_projects.parquet",
]
KFF_MOU_XLSX = ("https://files.kff.org/Global-Health-Policy/"
                "America-First-MOU-Bilateral-Global-Health-Agreements-Tracker/Table-1.xlsx")
GRANTS_SEARCH = "https://api.grants.gov/v1/api/search2"
GRANTS_FETCH = "https://api.grants.gov/v1/api/fetchOpportunity"
GRANTS_PAGE = "https://simpler.grants.gov/opportunity/{id}"
GRANTS_LEGACY_PAGE = "https://www.grants.gov/search-results-detail/{id}"
USAS_AWARD_PAGE = "https://www.usaspending.gov/award/{key}"
USAID_SITE = "https://yobiebenjamin.github.io/usaid-project-master/"

TRANSFER_DATE = dt.date(2025, 7, 1)   # State took over USAID award administration

# Federal accounts that carry foreign assistance (International Affairs, function 150 foreign
# operations). Classified by title at run time, so renamed or new accounts are picked up.
FA_ACCOUNT_RX = re.compile(
    r"assistance|economic support|narcotics|law enforcement|global health|health programs|child survival|"
    r"migration|refugee|development|nonproliferation|anti-?terrorism|demining|peacekeeping|"
    r"military financing|military education|democracy|disaster|transition initiatives|complex crises|"
    r"humanitarian|food for peace|international organizations and programs|aids|pepfar|"
    r"europe, eurasia|eurasia and central asia|counter.?(narcotics|terror)|freedom fund|population|"
    r"america first opportunity|international security|contributions? .*voluntary", re.I)
NOT_FA_ACCOUNT_RX = re.compile(
    r"diplomatic programs|diplomatic and consular|embassy|capital investment|consular|working capital|"
    r"educational and cultural exchange|office of inspector general|buying power|representation|"
    r"protection of foreign missions|repatriation loans|foreign service (retirement|national)|"
    r"emergencies in the diplomatic|international boundary|fishery|border|commission|"
    r"contributions to international organizations$|salaries|operating expenses", re.I)
# Offices and assistance listings that mark foreign-aid work when the account columns are empty
FA_OFFICE_RX = re.compile(
    r"global health|narcotics|\bINL\b|population, refugees|\bPRM\b|\bGHSD\b|foreign assistance|"
    r"humanitarian|democracy, human rights|\bDRL\b|international security|nonproliferation|\bISN\b|"
    r"political-military|counterterrorism|economic growth|food security|"
    r"disaster|usaid|international development", re.I)
EXCHANGE_RX = re.compile(r"educational and cultural|exchange|fulbright|fellowship program|"
                         r"public diplomacy|cultural heritage|\bECA\b", re.I)
USAID_AWARD_RX = re.compile(r"^(72[0-9A-Z]{4,}|AID[-0-9A-Z]{6,}|7200|AIDOAA|AID-?OAA)", re.I)


def log(msg: str) -> None:
    print(f"[{dt.datetime.now():%H:%M:%S}] {msg}", flush=True)


# --------------------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------------------
def session():
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry
    s = requests.Session()
    s.headers["User-Agent"] = UA
    r = Retry(total=5, backoff_factor=2, status_forcelist=(429, 500, 502, 503, 504), allowed_methods=None)
    s.mount("https://", HTTPAdapter(max_retries=r, pool_maxsize=8))
    s.mount("http://", HTTPAdapter(max_retries=r, pool_maxsize=8))
    return s


def download(url: str, dest: Path, s=None, min_bytes: int = 1, timeout=60, attempts: int = 5) -> bool:
    """Download with resume (HTTP Range) and back-off; writes .part, renames when complete."""
    s = s or session()
    if dest.exists() and dest.stat().st_size >= min_bytes:
        return True
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(1, attempts + 1):
        have = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        try:
            with s.get(url, stream=True, timeout=timeout, allow_redirects=True, headers=headers) as r:
                if r.status_code == 416 and have:
                    break
                if r.status_code in (404, 403, 410):
                    log(f"  HTTP {r.status_code} for {url[:110]}")
                    part.unlink(missing_ok=True)
                    return False
                if r.status_code not in (200, 206):
                    raise IOError(f"HTTP {r.status_code}")
                if r.status_code == 200:
                    have = 0
                total = int(r.headers.get("content-length") or 0) + have
                got, last = have, time.time()
                with open(part, "ab" if r.status_code == 206 else "wb") as fh:
                    for chunk in r.iter_content(1 << 20):
                        fh.write(chunk)
                        got += len(chunk)
                        if time.time() - last > 30:
                            pct = f" ({got * 100 // total}%)" if total else ""
                            log(f"  ... {got / 1e6:,.0f} MB{pct}")
                            last = time.time()
                if total and got < total:
                    raise IOError(f"incomplete {got}/{total} bytes")
            break
        except Exception as e:  # noqa: BLE001
            log(f"  attempt {attempt}/{attempts} failed: {type(e).__name__}: {e}"[:220])
            if attempt == attempts:
                part.unlink(missing_ok=True)
                return False
            time.sleep(min(20 * attempt, 120))
    if not part.exists() or part.stat().st_size < min_bytes:
        part.unlink(missing_ok=True)
        return False
    part.rename(dest)
    return True


# --------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------
def norm_alnum(s) -> str:
    return re.sub(r"[^0-9A-Z]", "", str(s or "").upper())


def split_multi(s, seps=r"[|;\n]"):
    return [p.strip() for p in re.split(seps, str(s or "")) if p.strip()]


def this_fy(today=None) -> int:
    t = today or dt.date.today()
    return t.year + (1 if t.month >= 10 else 0)


ORG_STOP = re.compile(r"\b(inc|incorporated|llc|ltd|limited|corp|corporation|co|company|the|of|and|"
                      r"international|intl|foundation|fund|association|assn|org|organization|"
                      r"usa|us|u s|group|plc|gmbh|sa|ag|pvt|private)\b")


def norm_org(s) -> str:
    s = re.sub(r"^\d+\s*-\s*", "", str(s or ""))          # FA.gov style "003970 - Name"
    s = re.sub(r"\(.*?\)", " ", s.lower())
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = ORG_STOP.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


GENERIC_ORGS = {"", "miscellaneous foreign awardees", "multilateral organizations redacted",
                "redacted due to pii", "multiple recipients", "various", "gov 1", "miscellaneous",
                "redacted", "not applicable"}

_COCO = None
_CTRY: dict[str, tuple[str, str]] = {}


def country_std(name: str) -> tuple[str, str]:
    """-> (standard short name, ISO3 or ''); regional/unknown names pass through."""
    name = (name or "").strip()
    if not name:
        return "", ""
    if name in _CTRY:
        return _CTRY[name]
    global _COCO
    res = (name.title() if name.isupper() else name, "")
    if not re.search(r"region|regional|world|global|worldwide|unspecified|multi|various", name, re.I):
        try:
            import logging
            logging.getLogger("country_converter").setLevel(logging.ERROR)
            import country_converter as coco
            _COCO = _COCO or coco.CountryConverter()
            iso = _COCO.convert(name, to="ISO3", not_found=None)
            if isinstance(iso, str) and re.fullmatch(r"[A-Z]{3}", iso):
                res = (_COCO.convert(iso, src="ISO3", to="name_short", not_found=None), iso)
        except Exception:  # noqa: BLE001
            pass
    _CTRY[name] = res
    return res


def duck():
    import duckdb
    con = duckdb.connect()
    con.execute("SET preserve_insertion_order=false")
    tmp = DATA / "duckdb_tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    con.execute(f"SET temp_directory='{tmp}'")
    return con


def resolver(cols, label):
    low = {c.lower(): c for c in cols}

    def col(*cands, required=True):
        for c in cands:
            if c.lower() in low:
                return '"' + low[c.lower()] + '"'
        for c in cands:
            for lc, orig in low.items():
                if c.lower() in lc:
                    return '"' + orig + '"'
        if required:
            raise SystemExit(f"{label}: none of {cands} in columns {cols}")
        return "NULL"
    return col


def dsql(x):
    return (f"coalesce(try_cast({x} AS DATE), try_strptime({x}, '%m/%d/%Y')::DATE, "
            f"try_strptime({x}, '%Y-%m-%d %H:%M:%S')::DATE, try_strptime(substr({x},1,10), '%Y-%m-%d')::DATE)")


def amt_sql(x):
    return f"coalesce(try_cast(replace(replace({x}, ',', ''), '$', '') AS DOUBLE), 0)"


def rows_to_dicts(cur):
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def pipe(*vals) -> str:
    out = []
    for v in vals:
        for p in split_multi(v):
            if p not in out:
                out.append(p)
    return "|".join(out)


# --------------------------------------------------------------------------------------
# Stage: USAspending award data archive (State 019 + USAID 072, FY2025+)
# --------------------------------------------------------------------------------------
AGENCIES = {"state": "department of state", "usaid": "international development"}


def stage_usaspending(s, fy_from: int):
    d = RAW / "usaspending"
    d.mkdir(parents=True, exist_ok=True)
    r = s.post(f"{USAS_API}/bulk_download/list_agencies/", json={"type": "award_agencies"}, timeout=60)
    r.raise_for_status()
    js = r.json().get("agencies", {})
    allag = (js.get("cfo_agencies") or []) + (js.get("other_agencies") or [])
    ids = {}
    for k, pat in AGENCIES.items():
        ag = next((a for a in allag if pat in a.get("name", "").lower()), None)
        if not ag:
            raise SystemExit(f"usaspending: agency '{pat}' not found in list_agencies")
        ids[k] = ag.get("toptier_agency_id") or ag.get("id")
        log(f"usaspending: {k} agency id {ids[k]} ({ag.get('name')})")
    missing, got = [], 0
    for k, agency_id in ids.items():
        for fy in range(fy_from, this_fy() + 1):
            for typ in ("contracts", "assistance"):
                try:
                    r = s.post(f"{USAS_API}/bulk_download/list_monthly_files/",
                               json={"agency": agency_id, "fiscal_year": fy, "type": typ}, timeout=60)
                    r.raise_for_status()
                    files = [f for f in r.json().get("monthly_files", []) if "_Full_" in f.get("file_name", "")]
                except Exception as e:  # noqa: BLE001
                    log(f"usaspending: {k} FY{fy} {typ}: list failed ({e})"[:200])
                    missing.append(f"{k} FY{fy} {typ}")
                    continue
                if not files:
                    log(f"usaspending: {k} FY{fy} {typ}: no file published yet")
                    continue
                f = sorted(files, key=lambda x: (x.get("updated_date", ""), x.get("file_name", "")))[-1]
                # drop stale copies of the same FY/agency/type (monthly files are re-issued)
                stem = re.sub(r"_\d{8}\.zip$", "", f["file_name"])
                for old in d.glob(stem + "_*.zip"):
                    if old.name != f["file_name"]:
                        old.unlink()
                z = d / f["file_name"]
                if download(f["url"], z, s, min_bytes=500, timeout=900):
                    got += 1
                    log(f"usaspending: {k} FY{fy} {typ}: {z.name} {z.stat().st_size / 1e6:,.1f} MB")
                else:
                    missing.append(f"{k} FY{fy} {typ}")
                time.sleep(3)
    (d / "MISSING.txt").write_text("\n".join(missing))
    if missing:
        log(f"usaspending: WARNING {len(missing)} files missing: {', '.join(missing)}")
    return d if got else None


def stage_accounts(s):
    """Federal accounts of State and USAID with their titles, for the foreign-aid filter."""
    d = RAW / "accounts"
    d.mkdir(parents=True, exist_ok=True)
    out = d / "federal_accounts.json"
    rows = {}
    for code in ("019", "072"):
        for fy in range(2025, this_fy() + 1):
            page = 1
            while page < 50:
                try:
                    r = s.get(f"{USAS_API}/agency/{code}/federal_account/",
                              params={"fiscal_year": fy, "limit": 100, "page": page}, timeout=60)
                    r.raise_for_status()
                    js = r.json()
                except Exception as e:  # noqa: BLE001
                    log(f"accounts: {code} FY{fy} p{page} failed ({e})"[:160])
                    break
                for a in js.get("results", []):
                    if a.get("code"):
                        rows[a["code"]] = a.get("name") or ""
                if not (js.get("page_metadata") or {}).get("hasNext"):
                    break
                page += 1
    if rows:
        out.write_text(json.dumps(rows, indent=1, sort_keys=True))
        log(f"accounts: {len(rows)} federal accounts")
    elif not out.exists():
        log("accounts: WARNING none retrieved; foreign-aid filter falls back to offices and listings")
    return out


def stage_usaid(s):
    d = RAW / "usaid"
    d.mkdir(parents=True, exist_ok=True)
    f = d / "usaid_projects.parquet"
    f.unlink(missing_ok=True)   # always refresh: small and published by the sister project
    for u in USAID_PROJECTS_URLS:
        if download(u, f, s, min_bytes=100_000, timeout=300):
            log(f"usaid: project master {f.stat().st_size / 1e6:,.1f} MB")
            return f
    log("usaid: WARNING project master not available; links to USAID projects skipped")
    return None


def stage_mous(s):
    d = RAW / "mous"
    d.mkdir(parents=True, exist_ok=True)
    f = d / "kff_mou_table.xlsx"
    tmp = d / "kff_mou_table.new.xlsx"
    tmp.unlink(missing_ok=True)
    if download(KFF_MOU_XLSX, tmp, s, min_bytes=2000, timeout=120):
        tmp.replace(f)
        log("mous: KFF MOU table downloaded")
    elif f.exists():
        log("mous: WARNING download failed; using cached copy")
    else:
        log("mous: WARNING KFF table not available")
        return None
    return f


def stage_grants(s, since: str):
    """State Department funding notices posted since `since` (YYYY-MM-DD), with details."""
    d = RAW / "grants"
    d.mkdir(parents=True, exist_ok=True)
    hits, start = [], 0
    while True:
        body = {"rows": 1000, "startRecordNum": start, "agencies": "DOS",
                "oppStatuses": "forecasted|posted|closed|archived", "keyword": ""}
        try:
            r = s.post(GRANTS_SEARCH, json=body, timeout=90)
            r.raise_for_status()
            data = r.json().get("data") or {}
        except Exception as e:  # noqa: BLE001
            log(f"grants: search failed at {start} ({e})"[:200])
            break
        page = data.get("oppHits") or []
        hits += page
        total = int(data.get("hitCount") or 0)
        log(f"grants: {len(hits):,} of {total:,} notices listed")
        start += len(page)
        if not page or start >= total:
            break
        time.sleep(1)
    if not hits:
        return d if (d / "opportunities.json").exists() else None
    since_d = dt.date.fromisoformat(since)
    keep = [h for h in hits if str(h.get("agencyCode", "")).upper().startswith("DOS")
            and (to_date(h.get("openDate")) or dt.date.max) >= since_d]
    cache = d / "details"
    cache.mkdir(exist_ok=True)
    for i, h in enumerate(keep):
        f = cache / f"{h['id']}.json"
        if f.exists() and h.get("oppStatus") in ("closed", "archived"):
            continue
        try:
            r = s.post(GRANTS_FETCH, json={"opportunityId": int(h["id"])}, timeout=60)
            r.raise_for_status()
            f.write_text(r.text)
        except Exception as e:  # noqa: BLE001
            log(f"grants: details {h['id']} failed ({e})"[:160])
        if i % 100 == 99:
            log(f"grants: details {i + 1:,}/{len(keep):,}")
        time.sleep(0.3)
    (d / "opportunities.json").write_text(json.dumps(keep))
    log(f"grants: {len(keep):,} State notices since {since}")
    return d


def to_date(v):
    if v in (None, ""):
        return None
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    s = str(v).strip().split("T")[0].split()[0]
    for f in ("%Y-%m-%d", "%m/%d/%Y", "%b %d, %Y", "%Y%m%d"):
        try:
            return dt.datetime.strptime(s, f).date()
        except ValueError:
            continue
    m = re.match(r"([A-Za-z]{3}) (\d{1,2}), (\d{4})", str(v))
    if m:
        try:
            return dt.datetime.strptime(m.group(0), "%b %d, %Y").date()
        except ValueError:
            return None
    return None


# --------------------------------------------------------------------------------------
# Build: awards
# --------------------------------------------------------------------------------------
def extract_archives(d: Path, kind: str) -> Path | None:
    zips = sorted(d.glob(f"*_{kind}_Full_*.zip"))
    if not zips:
        return None
    x = d / f"x_{kind.lower()}"
    stamp = hashlib.sha1("|".join(z.name for z in zips).encode()).hexdigest()
    if (x / "STAMP").exists() and (x / "STAMP").read_text() == stamp:
        return x
    shutil.rmtree(x, ignore_errors=True)
    x.mkdir()
    for z in zips:
        with zipfile.ZipFile(z) as zf:
            for n in zf.namelist():
                if n.lower().endswith(".csv"):
                    with zf.open(n) as src, open(x / (z.stem + "__" + Path(n).name), "wb") as dst:
                        shutil.copyfileobj(src, dst, 1 << 22)
    (x / "STAMP").write_text(stamp)
    return x


def load_awards(usas_dir: Path, accounts: dict[str, str], fy_from: int):
    """One row per award (contract or assistance), FY{fy_from}+ transactions."""
    con = duck()
    out = []
    fa_acct = {c for c, n in accounts.items() if FA_ACCOUNT_RX.search(n) and not NOT_FA_ACCOUNT_RX.search(n)}
    for kind in ("Contracts", "Assistance"):
        x = extract_archives(usas_dir, kind)
        if not x:
            log(f"awards: no {kind.lower()} files")
            continue
        src = (f"read_csv('{x}/*.csv', all_varchar=true, header=true, ignore_errors=true, "
               f"union_by_name=true, sample_size=20000)")
        cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall()]
        c = resolver(cols, f"usaspending {kind}")
        key = c("contract_award_unique_key", "assistance_award_unique_key", "award_unique_key")
        is_c = kind == "Contracts"
        fy = f"try_cast({c('action_date_fiscal_year')} AS INTEGER)"
        ob = amt_sql(c("federal_action_obligation"))
        q = f"""
        WITH t AS (SELECT * FROM {src} WHERE {fy} >= {fy_from})
        SELECT {key} AS award_key,
          arg_max({c('award_id_piid', 'award_id_fain')}, {dsql(c('action_date'))}) AS award_id,
          arg_max({c('parent_award_id_piid', 'award_id_uri', required=False)}, {dsql(c('action_date'))}) AS parent_id,
          arg_min({c('prime_award_base_transaction_description', 'transaction_description')}, {dsql(c('action_date'))}) AS base_descr,
          arg_max({c('transaction_description')}, {dsql(c('action_date'))}) AS last_descr,
          arg_max({c('awarding_agency_name')}, {dsql(c('action_date'))}) AS awarding_agency,
          arg_max({c('awarding_sub_agency_name', required=False)}, {dsql(c('action_date'))}) AS awarding_sub,
          string_agg(DISTINCT {c('awarding_office_name', required=False)}, '|') AS awarding_offices,
          string_agg(DISTINCT {c('funding_agency_name', required=False)}, '|') AS funding_agencies,
          string_agg(DISTINCT {c('funding_office_name', required=False)}, '|') AS funding_offices,
          string_agg(DISTINCT {c('federal_accounts_funding_this_award', required=False)}, ';') AS fed_accounts,
          arg_max({c('recipient_name')}, {dsql(c('action_date'))}) AS recipient,
          arg_max({c('recipient_uei', required=False)}, {dsql(c('action_date'))}) AS recipient_uei,
          arg_max({c('recipient_country_name', required=False)}, {dsql(c('action_date'))}) AS recipient_country,
          string_agg(DISTINCT {c('primary_place_of_performance_country_name')}, '|') AS pop_countries,
          string_agg(DISTINCT {c('assistance_listing_number', 'cfda_number', required=False) if not is_c else 'NULL'}, '|') AS listing_no,
          string_agg(DISTINCT {c('assistance_listing_title', 'cfda_title', required=False) if not is_c else c('product_or_service_code_description', required=False)}, '|') AS sector,
          arg_max({c('assistance_type_description', required=False) if not is_c else c('award_type', required=False)}, {dsql(c('action_date'))}) AS award_type,
          min({dsql(c('period_of_performance_start_date'))}) AS start_date,
          arg_max({dsql(c('period_of_performance_current_end_date'))}, {dsql(c('action_date'))}) AS end_date,
          max({dsql(c('period_of_performance_potential_end_date', required=False)) if is_c else 'NULL'}) AS potential_end,
          max({dsql(c('action_date'))}) AS last_action,
          min({dsql(c('action_date'))}) AS first_action_in_window,
          sum({ob}) AS obligated_window,
          sum(CASE WHEN {dsql(c('action_date'))} >= DATE '{TRANSFER_DATE}' THEN {ob} ELSE 0 END) AS obligated_since_transfer,
          sum(CASE WHEN {ob} < 0 THEN {ob} ELSE 0 END) AS deobligated_window,
          {",".join(f"sum(CASE WHEN {fy} = {y} THEN {ob} ELSE 0 END) AS ob_fy{y}" for y in range(fy_from, this_fy() + 1))},
          max({amt_sql(c('total_dollars_obligated', 'total_obligated_amount', required=False))}) AS total_obligated,
          max({amt_sql(c('total_outlayed_amount_for_overall_award', required=False))}) AS total_outlayed,
          max({amt_sql(c('potential_total_value_of_award', required=False)) if is_c else '0'}) AS potential_value,
          count(*) AS n_transactions
        FROM t GROUP BY 1"""
        rows = rows_to_dicts(con.execute(q))
        log(f"awards: {len(rows):,} {kind.lower()} awards with FY{fy_from}+ transactions")
        for r in rows:
            r["instrument"] = "Contract" if is_c else "Assistance"
            out.append(r)
    con.close()
    today = dt.date.today()
    keep = []
    for r in out:
        agency = (r["awarding_agency"] or "")
        is_usaid_rec = bool(re.search("international development", agency, re.I))
        aid = norm_alnum(r["award_id"])
        accts = set(split_multi(r["fed_accounts"], r"[;|,]"))
        acct_fa = bool(accts & fa_acct)
        acct_known = bool(accts & set(accounts))
        office_fa = bool(FA_OFFICE_RX.search(pipe(r["awarding_offices"], r["funding_offices"])))
        listing = str(r["listing_no"] or "")
        listing_fa = bool(re.search(r"\b98\.", listing)) or (
            r["instrument"] == "Assistance" and bool(re.search(r"\b19\.", listing))
            and not EXCHANGE_RX.search(r["sector"] or ""))
        exchange = bool(EXCHANGE_RX.search(pipe(r["sector"], r["awarding_offices"], r["funding_offices"])))
        if is_usaid_rec or USAID_AWARD_RX.match(aid) or "international development" in (r["funding_agencies"] or "").lower():
            basis = "USAID record or award"
        elif acct_fa:
            basis = "foreign-aid account"
        elif acct_known and not acct_fa and r["instrument"] == "Contract":
            basis = ""        # contract paid from an operations account (embassies, consular, IT ...)
        elif exchange:
            basis = ""        # exchanges and public diplomacy are not development/humanitarian aid
        elif listing_fa:
            basis = "assistance listing"
        elif office_fa:
            basis = "bureau/office"
        else:
            basis = ""
        if not basis:
            continue
        r["fa_basis"] = basis
        r["origin"] = ("Former USAID award" if (is_usaid_rec or USAID_AWARD_RX.match(aid)
                                                or USAID_AWARD_RX.match(norm_alnum(r["parent_id"])))
                       else "State award")
        r["administered_by"] = "Department of State" + (" (USAID record)" if is_usaid_rec else "")
        end = r["end_date"]
        r["status"] = ("active" if end and end >= today else "ended" if end else "unknown")
        # ended since 20 Jan 2025 with money taken back (and, for contracts, before its planned end)
        r["ended_early_signal"] = bool(end and dt.date(2025, 1, 20) <= end < today
                                       and (r["deobligated_window"] or 0) < 0
                                       and (not r.get("potential_end") or end < r["potential_end"]))
        r["currently_funded"] = r["status"] == "active" and (r["obligated_window"] or 0) > 0
        keep.append(r)
    log(f"awards: {len(keep):,} foreign-aid awards kept "
        f"({sum(r['origin'] == 'Former USAID award' for r in keep):,} former USAID, "
        f"{sum(r['origin'] == 'State award' for r in keep):,} State)")
    return keep, fa_acct


# --------------------------------------------------------------------------------------
# Build: links to the USAID project master database
# --------------------------------------------------------------------------------------
def load_usaid(path: Path | None):
    if not path or not path.exists():
        return {}, {}
    import duckdb
    con = duckdb.connect()
    rows = rows_to_dicts(con.execute(f"""
        SELECT project_uid, project_title, countries, country_iso3, implementing_partners,
               award_and_activity_numbers, coverage_end, project_amount_usd
        FROM read_parquet('{path}')"""))
    by_award, by_iso = {}, {}
    for r in rows:
        for a in split_multi(r["award_and_activity_numbers"]):
            a = re.sub(r"^US-GOV-1-", "", a, flags=re.I)
            n = norm_alnum(a)
            if len(n) >= 8:
                by_award.setdefault(n, r)
        end = r["coverage_end"]
        if end and end >= dt.date(2023, 1, 1):
            orgs = {norm_org(p) for p in split_multi(r["implementing_partners"])} - GENERIC_ORGS
            orgs = {o for o in orgs if len(o) >= 4}
            r["_orgs"] = orgs
            for iso in split_multi(r["country_iso3"]):
                by_iso.setdefault(iso, []).append(r)
    log(f"usaid: {len(rows):,} USAID projects, {len(by_award):,} award numbers indexed")
    return by_award, by_iso


def link_usaid(awards, by_award, by_iso):
    from rapidfuzz import fuzz
    direct = inferred = 0
    for r in awards:
        r["usaid_project_uid"] = r["usaid_project_title"] = r["usaid_link"] = ""
        r["possible_usaid_predecessors"] = r["predecessor_basis"] = ""
        for cand in (r["award_id"], r["parent_id"]):
            hit = by_award.get(norm_alnum(cand)) if cand else None
            if hit:
                r["usaid_project_uid"], r["usaid_project_title"] = hit["project_uid"], hit["project_title"]
                r["usaid_link"] = "same award number"
                direct += 1
                break
        if r["usaid_project_uid"] or r["origin"] != "State award" or not by_iso:
            continue
        org = norm_org(r["recipient"])
        if org in GENERIC_ORGS or len(org) < 4:
            continue
        scored = {}
        for iso in r["iso3"].split("|"):
            for p in by_iso.get(iso, []):
                best = max((fuzz.token_set_ratio(org, o) for o in p["_orgs"]), default=0)
                if best >= 92:
                    scored[p["project_uid"]] = (best, p)
        if scored:
            top = sorted(scored.values(), key=lambda t: (-t[0], -(t[1]["project_amount_usd"] or 0)))[:3]
            r["possible_usaid_predecessors"] = "|".join(f"{p['project_uid']}: {p['project_title']}" for _, p in top)
            r["predecessor_basis"] = "same implementing partner and country (inferred, not official)"
            inferred += 1
    log(f"links: {direct:,} awards carry a USAID project's award number; "
        f"{inferred:,} State awards have inferred USAID predecessors")


# --------------------------------------------------------------------------------------
# Build: health compacts (KFF) and funding notices (Grants.gov)
# --------------------------------------------------------------------------------------
def load_mous(f: Path | None):
    if not f or not f.exists():
        return []
    import openpyxl
    wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        hi = next((i for i, r in enumerate(rows[:15])
                   if sum(v not in (None, "") for v in r) >= 2
                   and any(re.match(r"\s*country\b", str(v or ""), re.I) for v in r)), None)
        if hi is None:
            continue
        hdr = []
        for j, v in enumerate(rows[hi]):
            h = re.sub(r"[^a-z0-9]+", "_", str(v or f"col{j + 1}").strip().lower()).strip("_") or f"col{j + 1}"
            while h in hdr:
                h += "_2"
            hdr.append(h)
        ccol = next(h for h in hdr if "country" in h)
        for r in rows[hi + 1:]:
            rec = {h: (v.isoformat() if isinstance(v, (dt.date, dt.datetime)) else v) for h, v in zip(hdr, r)}
            name = str(rec.get(ccol) or "").strip()
            if not name or re.match(r"^(total|source|note|\*)", name, re.I):
                continue
            std, iso = country_std(re.sub(r"[*†‡\d]+$", "", name).strip())
            out.append({"country": std or name, "country_iso3": iso, "sheet": ws.title,
                        **{k: ("" if v is None else str(v)) for k, v in rec.items() if k != ccol}})
    log(f"mous: {len(out)} rows")
    return out


def load_grants(d: Path | None):
    if not d or not (d / "opportunities.json").exists():
        return []
    out = []
    for h in json.loads((d / "opportunities.json").read_text()):
        det = {}
        f = d / "details" / f"{h['id']}.json"
        if f.exists():
            try:
                det = (json.loads(f.read_text()).get("data") or {})
            except ValueError:
                det = {}
        syn = det.get("synopsis") or det.get("forecast") or {}
        out.append({
            "opportunity_id": str(h.get("id")),
            "opportunity_number": h.get("number") or "",
            "title": h.get("title") or "",
            "agency_code": h.get("agencyCode") or "",
            "agency": h.get("agencyName") or "",
            "status": h.get("oppStatus") or "",
            "open_date": to_date(h.get("openDate")),
            "close_date": to_date(h.get("closeDate")),
            "assistance_listings": "|".join(h.get("alnist") or []) if isinstance(h.get("alnist"), list) else str(h.get("alnist") or ""),
            "estimated_total_funding_usd": _num(syn.get("estimatedFunding")),
            "award_ceiling_usd": _num(syn.get("awardCeiling")),
            "award_floor_usd": _num(syn.get("awardFloor")),
            "expected_awards": str(syn.get("numberOfAwards") or ""),
            "description": re.sub(r"<[^>]+>|\s+", " ", str(syn.get("synopsisDesc") or syn.get("forecastDesc") or ""))[:4000].strip(),
            "url": GRANTS_PAGE.format(id=h.get("id")),
        })
    log(f"grants: {len(out):,} notices")
    return out


def _num(v):
    try:
        x = float(str(v).replace(",", "").replace("$", ""))
        return x if x > 0 else None
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------------------
AWARD_COLS = [
    "award_key", "award_id", "parent_award_id", "title", "description", "origin", "administered_by",
    "status", "currently_funded", "ended_early_signal", "instrument", "award_type",
    "recipient", "recipient_uei", "recipient_country", "countries", "iso3", "n_countries",
    "sector", "assistance_listing", "awarding_office", "funding_office", "federal_accounts",
    "fa_basis", "start_date", "end_date", "potential_end_date", "last_action_date",
    "obligated_since_fy_from_usd", "obligated_since_transfer_usd", "deobligated_usd",
    "total_obligated_usd", "total_outlayed_usd", "potential_value_usd",
    "usaid_project_uid", "usaid_project_title", "usaid_link",
    "possible_usaid_predecessors", "predecessor_basis", "n_transactions", "usaspending_url"]


def shape_awards(raw, fy_from):
    out = []
    for r in raw:
        names, isos = [], []
        for cn in split_multi(r["pop_countries"]):
            std, iso = country_std(cn)
            if std and std not in names:
                names.append(std)
            if iso and iso not in isos:
                isos.append(iso)
        r["iso3"] = "|".join(isos)
        base = (r["base_descr"] or r["last_descr"] or "").strip()
        rec = {
            "award_key": r["award_key"], "award_id": r["award_id"] or "", "parent_award_id": r["parent_id"] or "",
            "title": (base.split(".")[0] if base else (r["award_id"] or ""))[:180],
            "description": pipe(base, r["last_descr"])[:4000],
            "origin": r["origin"], "administered_by": r["administered_by"], "status": r["status"],
            "currently_funded": r["currently_funded"], "ended_early_signal": r["ended_early_signal"],
            "instrument": r["instrument"], "award_type": r["award_type"] or "",
            "recipient": r["recipient"] or "", "recipient_uei": r["recipient_uei"] or "",
            "recipient_country": country_std(r["recipient_country"] or "")[0],
            "countries": "|".join(names), "iso3": r["iso3"], "n_countries": len(names),
            "sector": r["sector"] or "", "assistance_listing": r["listing_no"] or "",
            "awarding_office": r["awarding_offices"] or "", "funding_office": r["funding_offices"] or "",
            "federal_accounts": pipe((r["fed_accounts"] or "").replace(";", "|")), "fa_basis": r["fa_basis"],
            "start_date": r["start_date"], "end_date": r["end_date"], "potential_end_date": r.get("potential_end"),
            "last_action_date": r["last_action"],
            "obligated_since_fy_from_usd": round(r["obligated_window"] or 0, 2),
            "obligated_since_transfer_usd": round(r["obligated_since_transfer"] or 0, 2),
            "deobligated_usd": round(r["deobligated_window"] or 0, 2),
            "total_obligated_usd": round(r["total_obligated"] or 0, 2),
            "total_outlayed_usd": round(r["total_outlayed"] or 0, 2),
            "potential_value_usd": round(r["potential_value"] or 0, 2),
            "n_transactions": r["n_transactions"],
            "usaspending_url": USAS_AWARD_PAGE.format(key=r["award_key"]),
        }
        for y in range(fy_from, this_fy() + 1):
            rec[f"obligated_fy{y}_usd"] = round(r.get(f"ob_fy{y}") or 0, 2)
        out.append(rec)
        r["_rec"] = rec
    return out


def write_outputs(awards, mous, grants, fa_acct, accounts, fy_from, missing_sources):
    import duckdb
    OUT.mkdir(parents=True, exist_ok=True)
    fy_cols = [f"obligated_fy{y}_usd" for y in range(fy_from, this_fy() + 1)]
    cols = AWARD_COLS[:AWARD_COLS.index("obligated_since_fy_from_usd") + 1] + fy_cols + \
        AWARD_COLS[AWARD_COLS.index("obligated_since_fy_from_usd") + 1:]
    db = OUT / "state.duckdb"
    db.unlink(missing_ok=True)
    con = duckdb.connect(str(db))

    def table(name, rows, columns):
        f = OUT / f"{name}.csv"
        with open(f, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in columns})
        if rows:
            con.execute(f"CREATE TABLE {name} AS SELECT * FROM read_csv('{f}', header=true, all_varchar=false, "
                        f"sample_size=-1, quote='\"', escape='\"')")
        else:
            con.execute(f"CREATE TABLE {name} ({', '.join(f'\"{c}\" VARCHAR' for c in columns)})")
        con.execute(f"COPY {name} TO '{OUT / name}.parquet' (FORMAT parquet, COMPRESSION zstd)")

    table("state_awards", awards, cols)
    con.execute(f"""COPY (SELECT award_key, award_id, title, origin, status, currently_funded, instrument,
        recipient, countries, iso3, sector, start_date, end_date, obligated_since_fy_from_usd,
        total_obligated_usd, usaid_project_uid, usaid_project_title,
        possible_usaid_predecessors <> '' AS has_inferred_predecessor,
        left(description, 400) AS description
        FROM state_awards) TO '{OUT}/state_awards_search.parquet' (FORMAT parquet, COMPRESSION zstd)""")

    mcols = []
    for r in mous:
        for k in r:
            if k not in mcols:
                mcols.append(k)
    table("health_compacts", mous, mcols or ["country", "country_iso3"])
    gcols = ["opportunity_id", "opportunity_number", "title", "agency_code", "agency", "status", "open_date",
             "close_date", "assistance_listings", "estimated_total_funding_usd", "award_ceiling_usd",
             "award_floor_usd", "expected_awards", "description", "url"]
    table("funding_opportunities", grants, gcols)

    acct_rows = [{"federal_account": c, "title": n, "counted_as_foreign_aid": c in fa_acct}
                 for c, n in sorted(accounts.items())]
    table("federal_accounts", acct_rows, ["federal_account", "title", "counted_as_foreign_aid"])

    # by country (one row per country an award touches; multi-country awards counted in each)
    con.execute("""CREATE TABLE state_by_country AS
        WITH x AS (SELECT a.*, unnest(string_split(CASE WHEN a.countries = '' THEN 'Unspecified' ELSE a.countries END, '|')) AS country
                   FROM state_awards a)
        SELECT country, count(*) AS awards,
          count(*) FILTER (WHERE currently_funded) AS currently_funded_awards,
          count(*) FILTER (WHERE status = 'active') AS active_awards,
          count(*) FILTER (WHERE origin = 'Former USAID award') AS former_usaid_awards,
          count(*) FILTER (WHERE origin = 'State award') AS state_awards,
          round(sum(obligated_since_fy_from_usd) FILTER (WHERE n_countries = 1), 2) AS obligated_single_country_awards_usd,
          round(sum(obligated_since_fy_from_usd) FILTER (WHERE n_countries > 1), 2) AS obligated_multi_country_awards_usd
        FROM x GROUP BY 1 ORDER BY awards DESC""")
    for t in ("state_by_country",):
        con.execute(f"COPY {t} TO '{OUT / t}.csv' (HEADER)")
        con.execute(f"COPY {t} TO '{OUT / t}.parquet' (FORMAT parquet, COMPRESSION zstd)")

    q = lambda s: con.execute(s).fetchone()[0]  # noqa: E731
    stats = {
        "built_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M"),
        "window": f"FY{fy_from}-FY{this_fy()} (transactions from {fy_from - 1}-10-01)",
        "sources_missing_this_run": ", ".join(missing_sources) or "none",
        "awards": len(awards),
        "currently_funded_awards": q("SELECT count(*) FROM state_awards WHERE currently_funded"),
        "active_awards": q("SELECT count(*) FROM state_awards WHERE status='active'"),
        "former_usaid_awards": q("SELECT count(*) FROM state_awards WHERE origin='Former USAID award'"),
        "former_usaid_awards_active": q("SELECT count(*) FROM state_awards WHERE origin='Former USAID award' AND status='active'"),
        "state_awards": q("SELECT count(*) FROM state_awards WHERE origin='State award'"),
        "awards_linked_to_usaid_projects": q("SELECT count(*) FROM state_awards WHERE usaid_project_uid <> ''"),
        "state_awards_with_inferred_usaid_predecessor": q("SELECT count(*) FROM state_awards WHERE possible_usaid_predecessors <> ''"),
        "ended_early_signals": q("SELECT count(*) FROM state_awards WHERE ended_early_signal"),
        "obligated_in_window_usd": round(q("SELECT coalesce(sum(obligated_since_fy_from_usd),0) FROM state_awards"), 2),
        "obligated_since_transfer_usd": round(q("SELECT coalesce(sum(obligated_since_transfer_usd),0) FROM state_awards"), 2),
        "obligated_currently_funded_usd": round(q("SELECT coalesce(sum(obligated_since_fy_from_usd),0) FROM state_awards WHERE currently_funded"), 2),
        "countries": q("SELECT count(DISTINCT country) FROM state_by_country WHERE country <> 'Unspecified'"),
        "health_compact_rows": len(mous),
        "funding_notices": len(grants),
        "foreign_aid_accounts": len(fa_acct),
    }
    for y in range(fy_from, this_fy() + 1):
        stats[f"obligated_fy{y}_usd"] = round(q(f"SELECT coalesce(sum(obligated_fy{y}_usd),0) FROM state_awards"), 2)
    top = con.execute("""SELECT country, awards, currently_funded_awards, former_usaid_awards,
        obligated_single_country_awards_usd FROM state_by_country WHERE country <> 'Unspecified'
        ORDER BY obligated_single_country_awards_usd DESC NULLS LAST LIMIT 15""").fetchall()
    basis = con.execute("SELECT fa_basis, count(*) FROM state_awards GROUP BY 1 ORDER BY 2 DESC").fetchall()
    con.close()
    return stats, top, basis


def validate(stats, selftest=False):
    min_awards = 3 if selftest else 1000
    checks = {
        f"at least {min_awards:,} awards": stats["awards"] >= min_awards,
        "both former-USAID and State awards present": stats["former_usaid_awards"] > 0 and stats["state_awards"] > 0,
        "some awards currently funded": stats["currently_funded_awards"] > 0,
        "obligations are positive overall": stats["obligated_in_window_usd"] > 0,
        "former USAID awards link to the USAID database": stats["awards_linked_to_usaid_projects"] > 0,
        "awards cover many countries": stats["countries"] >= (2 if selftest else 50),
        "foreign-aid accounts identified": stats["foreign_aid_accounts"] > 0,
    }
    return checks


def write_report(stats, top, basis, checks):
    ok = all(checks.values())
    money = lambda v: f"${v / 1e9:,.2f}B" if abs(v) >= 1e9 else f"${v / 1e6:,.1f}M"  # noqa: E731
    lines = [f"# State Department foreign-aid master database — build report",
             f"Generated {stats['built_utc']} UTC", "", "## Totals", "| metric | value |", "|---|---|"]
    for k, v in stats.items():
        if k == "built_utc":
            continue
        lines.append(f"| {k.replace('_', ' ')} | {money(v) if k.endswith('_usd') else (f'{v:,}' if isinstance(v, int) else v)} |")
    lines += ["", "## How awards were counted as foreign aid", "| basis | awards |", "|---|---:|"]
    lines += [f"| {b or '—'} | {n:,} |" for b, n in basis]
    lines += ["", "## Top countries by obligations (single-country awards)",
              "| country | awards | currently funded | former USAID | obligated |", "|---|---:|---:|---:|---:|"]
    lines += [f"| {c} | {a:,} | {cf:,} | {fu:,} | {money(o or 0)} |" for c, a, cf, fu, o in top]
    lines += ["", "## Validation"] + [f"- [{'x' if v else ' '}] {k}" for k, v in checks.items()]
    lines += ["", "PASSED" if ok else "FAILED"]
    (OUT / "REPORT.md").write_text("\n".join(lines) + "\n")
    (OUT / "stats.json").write_text(json.dumps(stats, indent=2, default=str))
    return ok


# --------------------------------------------------------------------------------------
# Orchestration
# --------------------------------------------------------------------------------------
def build(fy_from, usas_dir, acct_file, usaid_file, mou_file, grants_dir, missing, selftest=False):
    accounts = json.loads(acct_file.read_text()) if acct_file and acct_file.exists() else {}
    raw, fa_acct = load_awards(usas_dir, accounts, fy_from) if usas_dir else ([], set())
    awards = shape_awards(raw, fy_from)
    by_award, by_iso = load_usaid(usaid_file)
    link_usaid(raw, by_award, by_iso)
    for r in raw:
        for k in ("usaid_project_uid", "usaid_project_title", "usaid_link",
                  "possible_usaid_predecessors", "predecessor_basis"):
            r["_rec"][k] = r[k]
    awards.sort(key=lambda a: (-(a["obligated_since_fy_from_usd"] or 0), a["award_key"]))
    stats, top, basis = write_outputs(awards, load_mous(mou_file), load_grants(grants_dir),
                                      fa_acct, accounts, fy_from, missing)
    checks = validate(stats, selftest)
    ok = write_report(stats, top, basis, checks)
    print((OUT / "REPORT.md").read_text())
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fy-from", type=int, default=2025, help="first fiscal year of transactions (default 2025)")
    ap.add_argument("--grants-since", default="2025-01-01", help="funding notices opened on/after this date")
    for s in ("usaspending", "accounts", "usaid", "mous", "grants"):
        ap.add_argument(f"--skip-{s}", action="store_true", help=f"skip the {s} download (use cache if any)")
    ap.add_argument("--selftest", action="store_true", help="offline run on synthetic data")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    s = session()
    missing = []

    def stage(name, skip, fn, cached):
        if skip:
            return cached if cached and Path(cached).exists() else None
        try:
            res = fn()
        except SystemExit:
            raise
        except Exception as e:  # noqa: BLE001
            log(f"{name}: FAILED ({type(e).__name__}: {e})"[:240])
            res = None
        if res is None:
            missing.append(name)
        return res

    usas = stage("usaspending", a.skip_usaspending, lambda: stage_usaspending(s, a.fy_from), RAW / "usaspending")
    acct = stage("accounts", a.skip_accounts, lambda: stage_accounts(s), RAW / "accounts" / "federal_accounts.json")
    usaid = stage("usaid", a.skip_usaid, lambda: stage_usaid(s), RAW / "usaid" / "usaid_projects.parquet")
    mous = stage("mous", a.skip_mous, lambda: stage_mous(s), RAW / "mous" / "kff_mou_table.xlsx")
    grants = stage("grants", a.skip_grants, lambda: stage_grants(s, a.grants_since), RAW / "grants")
    if (RAW / "usaspending" / "MISSING.txt").exists() and (RAW / "usaspending" / "MISSING.txt").read_text().strip():
        missing.append("some USAspending files")
    ok = build(a.fy_from, usas, acct, usaid, mous, grants, missing)
    sys.exit(0 if ok else 1)


# --------------------------------------------------------------------------------------
# Self-test (offline, synthetic data shaped like the real sources)
# --------------------------------------------------------------------------------------
def selftest():
    global DATA, RAW, OUT
    import tempfile
    tmp = Path(tempfile.mkdtemp(prefix="state_selftest_"))
    DATA, RAW, OUT = tmp / "data", tmp / "data" / "raw", tmp / "output"
    fy = this_fy()
    us = RAW / "usaspending"
    us.mkdir(parents=True)
    today = dt.date.today()
    fut, past = (today + dt.timedelta(days=400)).isoformat(), (today - dt.timedelta(days=60)).isoformat()
    a_hdr = ["assistance_transaction_unique_key", "assistance_award_unique_key", "award_id_fain", "award_id_uri",
             "federal_action_obligation", "total_obligated_amount", "total_outlayed_amount_for_overall_award",
             "action_date", "action_date_fiscal_year", "period_of_performance_start_date",
             "period_of_performance_current_end_date", "awarding_agency_name", "awarding_sub_agency_name",
             "awarding_office_name", "funding_agency_name", "funding_office_name",
             "federal_accounts_funding_this_award", "recipient_uei", "recipient_name", "recipient_country_name",
             "primary_place_of_performance_country_name", "assistance_listing_number", "assistance_listing_title",
             "assistance_type_description", "prime_award_base_transaction_description", "transaction_description"]
    a_rows = [
        # former USAID award now administered by State, matched to the USAID database by award number
        ["t1", "ASST_NON_72061524CA00003_7200", "72061524CA00003", "", "5000000", "20000000", "9000000",
         f"{fy - 1}-03-01", str(fy - 1), "2024-01-01", fut, "Agency for International Development", "USAID",
         "USAID/KENYA", "Agency for International Development", "USAID/KENYA", "072-1031", "U1", "JHPIEGO CORPORATION",
         "UNITED STATES", "KENYA", "98.001", "USAID Foreign Assistance for Programs Overseas",
         "COOPERATIVE AGREEMENT (B)", "Maternal and child health in Kenya. Strengthens clinics.", "mod 3"],
        ["t2", "ASST_NON_72061524CA00003_7200", "72061524CA00003", "", "1500000", "20000000", "9000000",
         f"{fy}-01-15", str(fy), "2024-01-01", fut, "Department of State", "Department of State",
         "GHSD", "Department of State", "Bureau of Global Health Security and Diplomacy", "019-1030", "U1",
         "JHPIEGO CORPORATION", "UNITED STATES", "KENYA", "98.001", "USAID Foreign Assistance for Programs Overseas",
         "COOPERATIVE AGREEMENT (B)", "Maternal and child health in Kenya. Strengthens clinics.", "mod 4 under State"],
        # new State award, same partner and country as an ended USAID project -> inferred predecessor
        ["t3", "ASST_NON_SPRMCO26CA0001_1900", "SPRMCO26CA0001", "", "8000000", "8000000", "100000",
         f"{fy}-02-01", str(fy), f"{fy}-02-01", fut, "Department of State", "Department of State",
         "PRM/OAS", "Department of State", "Population, Refugees, and Migration", "019-1143", "U2",
         "INTERNATIONAL RESCUE COMMITTEE, INC.", "UNITED STATES", "UGANDA", "19.517",
         "Overseas Refugee Assistance Programs for Africa", "PROJECT GRANT (B)",
         "Protection and health services for refugees in Uganda.", ""],
        # exchange grant: excluded (public diplomacy, not foreign aid)
        ["t4", "ASST_NON_SECAPE26GR001_1900", "SECAPE26GR001", "", "300000", "300000", "0",
         f"{fy}-02-01", str(fy), f"{fy}-02-01", fut, "Department of State", "Department of State",
         "ECA", "Department of State", "Educational and Cultural Affairs", "019-0209", "U3", "IIE",
         "UNITED STATES", "FRANCE", "19.009", "Academic Exchange Programs - Undergraduate Programs",
         "PROJECT GRANT (B)", "Fulbright exchange.", ""],
        # former USAID award ended early with de-obligation
        ["t5", "ASST_NON_72066025CA00001_7200", "72066025CA00001", "", "-2000000", "1000000", "900000",
         f"{fy - 1}-04-01", str(fy - 1), "2025-01-01", past, "Agency for International Development", "USAID",
         "USAID/DRC", "Agency for International Development", "USAID/DRC", "072-1021", "U4", "CARE",
         "UNITED STATES", "CONGO, THE DEMOCRATIC REPUBLIC OF THE", "98.001", "USAID Foreign Assistance",
         "COOPERATIVE AGREEMENT (B)", "Food security in DRC.", "termination"],
    ]
    c_hdr = ["contract_transaction_unique_key", "contract_award_unique_key", "award_id_piid", "parent_award_id_piid",
             "federal_action_obligation", "total_dollars_obligated", "total_outlayed_amount_for_overall_award",
             "potential_total_value_of_award", "action_date", "action_date_fiscal_year",
             "period_of_performance_start_date", "period_of_performance_current_end_date",
             "period_of_performance_potential_end_date", "awarding_agency_name", "awarding_sub_agency_name",
             "awarding_office_name", "funding_agency_name", "funding_office_name",
             "federal_accounts_funding_this_award", "recipient_uei", "recipient_name", "recipient_country_name",
             "primary_place_of_performance_country_name", "award_type", "product_or_service_code_description",
             "prime_award_base_transaction_description", "transaction_description"]
    c_rows = [
        # embassy guard contract from an operations account: excluded
        ["c1", "CONT_AWD_19AQMM26C0001_1900_-NONE-_-NONE-", "19AQMM26C0001", "", "4000000", "4000000", "0", "9000000",
         f"{fy}-01-10", str(fy), f"{fy}-01-01", fut, fut, "Department of State", "Department of State",
         "AQM MOMENTUM", "Department of State", "Diplomatic Security", "019-0113", "U5", "GUARDS LLC",
         "UNITED STATES", "GERMANY", "DEFINITIVE CONTRACT", "GUARD SERVICES", "Embassy guards", ""],
        # INL contract from a foreign-aid account: kept
        ["c2", "CONT_AWD_19AQMM26F0002_1900_19AQMM24D0001_1900", "19AQMM26F0002", "19AQMM24D0001", "6000000",
         "6000000", "1000000", "12000000", f"{fy}-01-20", str(fy), f"{fy}-01-01", fut, fut,
         "Department of State", "Department of State", "AQM MOMENTUM", "Department of State",
         "International Narcotics and Law Enforcement", "019-1022", "U6", "TETRA TECH",
         "UNITED STATES", "COLOMBIA", "DELIVERY ORDER", "SUPPORT- PROFESSIONAL: PROGRAM MANAGEMENT",
         "Rule of law support Colombia", ""],
        # former USAID contract (still a USAID record), Philippines
        ["c3", "CONT_AWD_72049224C00001_7200_-NONE-_-NONE-", "72049224C00001", "", "2500000", "15000000", "7000000",
         "15000000", f"{fy - 1}-05-01", str(fy - 1), "2024-06-01", fut, fut,
         "Agency for International Development", "USAID", "USAID/PHILIPPINES", "Agency for International Development",
         "USAID/PHILIPPINES", "072-1021", "U7", "CHEMONICS INTERNATIONAL INC.", "UNITED STATES", "PHILIPPINES",
         "DEFINITIVE CONTRACT", "SUPPORT- PROFESSIONAL: OTHER", "Energy secure Philippines", ""],
    ]
    for name, hdr, rows in ((f"FY{fy}_All_Assistance_Full_20261108", a_hdr, a_rows),
                            (f"FY{fy}_All_Contracts_Full_20261108", c_hdr, c_rows)):
        z = us / f"{name}.zip"
        with zipfile.ZipFile(z, "w") as zf:
            buf = [",".join(hdr)] + [",".join('"' + v.replace('"', '""') + '"' for v in r) for r in rows]
            zf.writestr(f"{name}_1.csv", "\n".join(buf) + "\n")
    acct = RAW / "accounts"
    acct.mkdir(parents=True)
    (acct / "federal_accounts.json").write_text(json.dumps({
        "019-0113": "Diplomatic Programs", "019-0209": "Educational and Cultural Exchange Programs",
        "019-1022": "International Narcotics Control and Law Enforcement", "019-1030": "Global Health Programs, State",
        "019-1143": "Migration and Refugee Assistance", "072-1021": "Development Assistance, USAID",
        "072-1031": "Global Health Programs, USAID"}))
    # synthetic USAID project master
    import duckdb
    ud = RAW / "usaid"
    ud.mkdir(parents=True)
    con = duckdb.connect()
    con.execute(f"""COPY (SELECT * FROM (VALUES
        ('USAID-AAA', 'Kenya MCH Activity', 'Kenya', 'KEN', 'JHPIEGO CORPORATION', '72061524CA00003|US-GOV-1-72061524CA00003', DATE '{fut}', 2.0e7),
        ('USAID-BBB', 'Uganda Refugee Response', 'Uganda', 'UGA', 'International Rescue Committee|IRC', 'AID-617-A-20-00001', DATE '2025-03-31', 1.2e7),
        ('USAID-CCC', 'Energy Secure Philippines', 'Philippines', 'PHL', 'Chemonics International', '72049224C00001', DATE '{fut}', 1.5e7)
        ) t(project_uid, project_title, countries, country_iso3, implementing_partners, award_and_activity_numbers,
            coverage_end, project_amount_usd)) TO '{ud}/usaid_projects.parquet' (FORMAT parquet)""")
    con.close()
    import openpyxl
    md = RAW / "mous"
    md.mkdir(parents=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["USG Global Health MOUs by Country"])
    ws.append(["Country", "Date Signed", "U.S. Commitment ($)", "Country Co-Investment ($)", "Duration"])
    ws.append(["Kenya", "2025-12-04", 1600000000, 850000000, "5 years"])
    ws.append(["Philippines*", "2026-01-15", None, None, "5 years"])
    ws.append(["Total", None, 1600000000, 850000000, None])
    wb.save(md / "kff_mou_table.xlsx")
    gd = RAW / "grants" / "details"
    gd.mkdir(parents=True)
    (RAW / "grants" / "opportunities.json").write_text(json.dumps([
        {"id": 360001, "number": "GHSD-AGH-APS-26-001", "title": "Advancing Global Health APS",
         "agencyCode": "DOS-GHSD", "agencyName": "Bureau of Global Health Security and Diplomacy",
         "openDate": "03/02/2026", "closeDate": "02/28/2027", "oppStatus": "posted", "alnist": ["19.019"]}]))
    (gd / "360001.json").write_text(json.dumps({"data": {"synopsis": {
        "estimatedFunding": "4500000000", "awardCeiling": "250000000", "awardFloor": "500000",
        "synopsisDesc": "<p>Supports the America First Global Health Strategy.</p>"}}}))
    ok = build(fy - 1, us, acct / "federal_accounts.json", ud / "usaid_projects.parquet", md / "kff_mou_table.xlsx",
               RAW / "grants", [], selftest=True)
    con = duckdb.connect()
    aw = {r[0]: r for r in con.execute(f"""SELECT award_id, origin, status, currently_funded, usaid_project_uid,
        possible_usaid_predecessors, ended_early_signal, obligated_since_fy_from_usd, countries,
        administered_by FROM read_parquet('{OUT}/state_awards.parquet')""").fetchall()}
    mou = con.execute(f"SELECT country, country_iso3 FROM read_parquet('{OUT}/health_compacts.parquet')").fetchall()
    gr = con.execute(f"SELECT estimated_total_funding_usd, description FROM read_parquet('{OUT}/funding_opportunities.parquet')").fetchall()
    con.close()
    tests = {
        "report passed": ok,
        "operations contract excluded": "19AQMM26C0001" not in aw,
        "exchange grant excluded": "SECAPE26GR001" not in aw,
        "INL contract kept": "19AQMM26F0002" in aw,
        "awards merged across agencies (one Kenya row, $6.5M)": aw.get("72061524CA00003", [None] * 8)[7] == 6.5e6,
        "Kenya award is former USAID and linked": aw["72061524CA00003"][1] == "Former USAID award"
                                                  and aw["72061524CA00003"][4] == "USAID-AAA",
        "latest administering agency wins": aw["72061524CA00003"][9] == "Department of State",
        "new State award has inferred predecessor": aw["SPRMCO26CA0001"][1] == "State award"
                                                    and aw["SPRMCO26CA0001"][5].startswith("USAID-BBB"),
        "ended award flagged ended, not funded": aw["72066025CA00001"][2] == "ended" and not aw["72066025CA00001"][3],
        "country names standardized": aw["72066025CA00001"][8] == "DR Congo",
        "USAID contract linked": aw["72049224C00001"][4] == "USAID-CCC",
        "early end flagged on de-obligated award": aw["72066025CA00001"][6] is True,
        "MOU rows parsed, total row dropped": sorted(m[0] for m in mou) == ["Kenya", "Philippines"],
        "grant details parsed": gr and gr[0][0] == 4.5e9 and gr[0][1].startswith("Supports"),
    }
    print("\nSELF-TEST")
    for k, v in tests.items():
        print(f"  [{'ok' if v else 'FAIL'}] {k}")
    good = all(tests.values())
    print("SELF-TEST PASSED" if good else "SELF-TEST FAILED")
    keep = os.environ.get("STATE_SELFTEST_KEEP")   # e.g. for testing the explorer on synthetic data
    if keep:
        shutil.copytree(OUT, keep, dirs_exist_ok=True)
    shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(0 if good else 1)


if __name__ == "__main__":
    main()
