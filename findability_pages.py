#!/usr/bin/env python3
"""Static pages for search engines and AI assistants, generated from the published, validated results.

  python3 findability_pages.py [--root DIR]     DIR holds results/ and index.html (default: this repository)

Pages (under aid/): the hub, one per country (3 awards or more), administering agency, awarding office (bureau,
3 awards or more), program area (sector, 3 awards or more), and the methodology. Each page has a JSON twin
under api/. Until the first data build is published only the hub and the methodology exist. Every sentence comes
from the TEMPLATES below (the lint rejects judgment words). See findability.py for the shared renderer, sitemaps,
robots.txt, llms.txt and IndexNow. Needs duckdb (in requirements.txt) to read the parquet files."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import findability as F  # noqa: E402
import places  # noqa: E402

DEFAULTS = {
    "base_url": "https://yobiebenjamin.github.io/state-foreign-aid-master/",
    "name": "State Foreign Aid Explorer",
    "repo_url": "https://github.com/YobieBenjamin/state-foreign-aid-master",
    "byline": "Yobie Benjamin | yobie AT ieee DOT org | linkedin.com/in/yobie",
    "disclaimer": "An independent research database, not an official source: check figures against the linked records.",
    "license": "https://opensource.org/licenses/MIT",
    "google_site_verification": "", "bing_msvalidate": "", "indexnow_key": "",
}
MIN_AWARDS = 3
TEMPLATES = {
    "hub": "The {name} lists {awards} foreign-aid awards funded or administered by the Department of State in {window}, {usaid} of them former USAID awards, with {obl} obligated in that period.",
    "hub_empty": "The {name} lists the foreign-aid awards funded or administered by the Department of State since USAID's programs moved to State; the first data build has not been published yet, so this page describes the method and sources.",
    "country": "{awards} State Department foreign-aid {awards?award covers:awards cover} {name} ({window}); {funded} {funded?is:are} currently funded and {usaid} {usaid?is a former USAID award:are former USAID awards}. Awards for {name} alone add to {obl} obligated in the period{deob}.",
    "country_deob": ", net of {d} in deobligations",
    "country_multi": "{m} of these awards {m?also covers:also cover} other countries; {m?it is:they are} listed below but not in the total for {name}.",
    "agency": "{awards} foreign-aid {awards?award in the database is:awards in the database are} administered by {name} ({window}), with {obl} obligated in the period; {funded} {funded?is:are} currently funded.",
    "office": "The awarding office {name} made {awards} of the foreign-aid awards in the database ({window}), with {obl} obligated in the period; {funded} {funded?is:are} currently funded.",
    "sector": "{awards} State Department foreign-aid {awards?award is:awards are} classified under {name}, a USAspending product/service category or assistance listing ({window}), with {obl} obligated in the period; {funded} {funded?is:are} currently funded.",
    "method": "How the database is built: awards are taken from the USAspending.gov award archive, kept when they are funded from foreign-aid accounts, merged across agencies and linked to the USAID project database.",
    "loc_skip": "Location values without a page: {u} unrecognized or unassigned {u?value:values} ({ex}) are counted in the totals and in the app but get no country page; {z} {z?location has:locations have} no obligations in the period from awards for that location alone.",
    "country_index": "{n} {n?country:countries} with three or more State Department foreign-aid awards in the database; awards cover {all} countries and territories in all.",
    "agency_index": "{n} {n?agency administers:agencies administer} the foreign-aid awards in the database.",
    "office_index": "{n} awarding {n?office:offices} with three or more foreign-aid awards in the database.",
    "sector_index": "{n} program {n?area:areas} (USAspending product/service categories and assistance listings) with three or more foreign-aid awards and obligations in the database.",
}


def T(key, **kw):
    return F.tfmt(TEMPLATES[key], **kw)


def build(root: Path):
    site = F.load_config(root, DEFAULTS)
    res = root / "results"
    have = (res / "state_awards.parquet").exists() and (res / "stats.json").exists()
    st = json.loads((res / "stats.json").read_text()) if have else {}
    updated = (st.get("built_utc") or "")[:10] or "1970-01-01"
    if not have:
        # no data yet: the date of the last change to the generator keeps the output deterministic
        updated = "2026-12-02"
    site.update({
        "css": "findability.css", "share_image": "share.png",
        "share_lines": [("State Foreign Aid Explorer", 10), ("U.S. foreign aid after USAID", 4), ("Every State Department award, by country", 4)],
        "nav": [("State aid data", "aid/"), ("Countries", "aid/country/"), ("Agencies", "aid/agency/"), ("Offices", "aid/office/"),
                ("Program areas", "aid/sector/"), ("Methodology", "aid/methodology/"), ("Search app", "index.html")] if have else
               [("State aid data", "aid/"), ("Methodology", "aid/methodology/"), ("Search app", "index.html")],
        "creator": {"@type": "Person", "name": "Yobie Benjamin", "url": "https://www.linkedin.com/in/yobie"},
        "based_on": [{"@type": "Dataset", "name": "USAspending.gov award data archive", "url": "https://www.usaspending.gov/download_center/award_data_archive"},
                     {"@type": "Dataset", "name": "USAID Project Master Database", "url": "https://yobiebenjamin.github.io/usaid-project-master/"},
                     {"@type": "Dataset", "name": "Grants.gov", "url": "https://www.grants.gov/"}],
        "distributions": [("text/csv", "results/state_awards.csv.gz"), ("application/vnd.apache.parquet", "results/state_awards.parquet"),
                          ("text/csv", "results/state_by_country.csv")] if have else [],
        "downloads": [("all awards (CSV)", "results/state_awards.csv.gz"), ("by country (CSV)", "results/state_by_country.csv")] if have else [],
    })
    src = [("USAspending.gov", "https://www.usaspending.gov/"), ("USAID Project Explorer", "https://yobiebenjamin.github.io/usaid-project-master/"),
           ("Grants.gov", "https://www.grants.gov/")] + ([("Build report (REPORT.md)", site["base_url"] + "results/REPORT.md")] if have else [])
    window = st.get("window", "since FY2025").split(" (")[0]

    def cite(h1, path):
        return (f"Yobie Benjamin, State Foreign Aid Explorer, “{h1}” (data of {updated}), {site['base_url']}{path}. "
                "Built from the USAspending.gov award data archive, linked to the USAID Project Master Database.")

    def ds(place=None):
        d = {"temporalCoverage": re.sub(r"FY(\d{4})-FY(\d{4})", r"\1/\2", window) if "FY" in window else "2025/..",
             "variableMeasured": ["Obligations (USD)", "Number of awards"], "keywords": ["Department of State", "foreign aid", "USAID", "awards"]}
        if place:
            d["spatialCoverage"] = {"@type": "Place", "name": place}
        return d

    pages = []
    counts = {}
    loc_skip = {"unrecognized": [], "no_obligations": []}
    if have:
        import duckdb
        c = duckdb.connect()
        A = f"read_parquet('{res / 'state_awards.parquet'}')"
        q = lambda s, *a: c.execute(s, list(a)).fetchall()  # noqa: E731
        cols = [r[0] for r in q(f"DESCRIBE SELECT * FROM {A}")]
        fy = sorted(int(m.group(1)) for x in cols for m in [re.fullmatch(r"obligated_fy(\d{4})_usd", x)] if m)
        fysum = ", ".join(f"round(coalesce(sum(obligated_fy{y}_usd), 0), 2)" for y in fy) or "0"
        c.execute(f"""CREATE TEMP TABLE a AS SELECT *, coalesce(obligated_since_fy_from_usd, 0) AS obl
                      {'' if 'deobligated_usd' in cols else ', 0.0 AS deobligated_usd'} FROM {A}""")
        c.execute("CREATE TEMP TABLE ac AS SELECT award_key, trim(unnest(string_split(CASE WHEN countries = '' THEN 'Unspecified' ELSE countries END, '|'))) AS k FROM a")

        def dim(kind, sql_key, min_n, title_word):
            """rows: (key, awards, funded, usaid, obligated)"""
            if kind == "country":
                return q(f"""SELECT x.k, count(*), count(*) FILTER (WHERE a.currently_funded), count(*) FILTER (WHERE a.origin = 'Former USAID award'),
                             round(sum(a.obl) FILTER (WHERE a.n_countries = 1), 2),
                             round(sum(coalesce(a.deobligated_usd, 0)) FILTER (WHERE a.n_countries = 1), 2),
                             count(*) FILTER (WHERE a.n_countries > 1) FROM ac x JOIN a USING (award_key)
                             WHERE x.k <> 'Unspecified' GROUP BY 1 HAVING count(*) >= ? ORDER BY 1""", min_n)
            return q(f"""SELECT {sql_key}, count(*), count(*) FILTER (WHERE currently_funded), count(*) FILTER (WHERE origin = 'Former USAID award'),
                         round(sum(obl), 2), 0, 0 FROM a WHERE coalesce({sql_key}, '') <> '' GROUP BY 1 HAVING count(*) >= ? ORDER BY 1""", min_n)

        def detail(kind, sql_key, key):
            # country pages: single-country awards, so the yearly rows add up to the page's own amount
            w = "award_key IN (SELECT award_key FROM ac WHERE k = ?) AND n_countries = 1" if kind == "country" else f"{sql_key} = ?"
            top = q(f"""SELECT title, recipient, obl, status, origin, award_id FROM a WHERE {w} ORDER BY obl DESC, award_id LIMIT 10""", key)
            by = q(f"SELECT {fysum} FROM a WHERE {w}", key)[0] if fy else []
            multi = q("""SELECT title, recipient, obl, n_countries, award_id FROM a WHERE award_key IN (SELECT award_key FROM ac WHERE k = ?)
                         AND n_countries > 1 ORDER BY obl DESC, award_id LIMIT 10""", key) if kind == "country" else []
            return top, by, multi

        specs = [("country", None, "aid/country/", "countries"), ("agency", "administered_by", "aid/agency/", "agencies"),
                 ("office", "awarding_office", "aid/office/", "offices"), ("sector", "sector", "aid/sector/", "program areas")]
        paths = {}
        rows_by = {}
        for kind, key, base, _ in specs:
            rows = dim(kind, key, 1 if kind == "agency" else MIN_AWARDS, kind)
            if kind == "sector":
                rows = [r for r in rows if (r[4] or 0) > 0]      # categories with no obligations are left out
            if kind == "country":
                # pages only for countries, territories, former countries and named regions (places.py) with obligations
                unrec = [r for r in dim(kind, key, 1, kind) if not places.classify(r[0])]
                zero = [r for r in rows if places.classify(r[0]) and not (r[4] or 0)]     # the page's own total is $0
                rows = [r for r in rows if r not in unrec and r not in zero]
                loc_skip = {"unrecognized": [r[0] for r in unrec], "no_obligations": [r[0] for r in zero]}
            rows_by[kind] = rows
            used = set()
            for r in rows:
                s = F.slug(r[0])
                while s in used:
                    s += "-x"
                used.add(s)
                paths[(kind, r[0])] = base + s + "/"
        labels = {"country": ("State Department foreign aid in {}", "Countries", "country"), "agency": ("Foreign-aid awards administered by {}", "Agencies", "agency"),
                  "office": ("Foreign-aid awards of the office {}", "Offices", "office"), "sector": ("State Department foreign aid: {} (USAspending category)", "Program areas", "sector")}
        for kind, key, base, plural in specs:
            h1f, crumb, tmpl = labels[kind]
            for name, n, funded, usaid, obl, deob, n_multi in rows_by[kind]:
                path = paths[(kind, name)]
                top, by, multi = detail(kind, key, name)
                tables = [{"title": "Summary", "columns": ["Measure", "Value"], "numeric": False, "rows": [
                    ["Awards", F.count(n)], ["Currently funded", F.count(funded)], ["Former USAID awards", F.count(usaid)],
                    [("Obligated, awards for this country only" if kind == "country" else "Obligated") + f" ({window})", F.money(obl)]]
                    + ([["Deobligated in the period, awards for this country only (included above)", F.money(abs(deob))]] if kind == "country" and deob else [])
                    + ([["Awards that also cover other countries (listed, not in the total)", F.count(n_multi)]] if kind == "country" else [])}]
                if top:
                    tables.append({"title": "Largest awards by obligations in the period", "columns": ["Award", "Recipient", "Obligated (USD)", "Status", "Origin"],
                                   "numeric": False, "rows": [[f"{t or ''} ({aid})"[:150], rc or "", F.money(o), s_ or "", og or ""] for t, rc, o, s_, og, aid in top]})
                if fy:
                    tables.append({"title": "Obligations by fiscal year" + (" (awards for this country only)" if kind == "country" else ""),
                                   "columns": ["Fiscal year", "Obligated (USD)"], "rows": [[f"FY{y}", F.money(v)] for y, v in zip(fy, by)]})
                if multi:
                    tables.append({"title": "Largest awards that also cover other countries (not in the total above)",
                                   "columns": ["Award", "Recipient", "Obligated, whole award (USD)", "Countries covered"], "numeric": False,
                                   "rows": [[f"{t or ''} ({aid})"[:150], rc or "", F.money(o), F.count(nc)] for t, rc, o, nc, aid in multi]})
                rel = []
                if kind == "country":
                    secs = q("SELECT a.sector, count(*) FROM ac x JOIN a USING (award_key) WHERE x.k = ? AND a.sector <> '' GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 8", name)
                    rel = [(s_, paths[("sector", s_)]) for s_, _ in secs if ("sector", s_) in paths]
                else:
                    cs = q(f"SELECT x.k, count(*) FROM ac x JOIN a USING (award_key) WHERE a.{key} = ? AND x.k <> 'Unspecified' GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 10", name)
                    rel = [(cc, paths[("country", cc)]) for cc, _ in cs if ("country", cc) in paths]
                h1 = h1f.format(name)
                pages.append({
                    "path": path, "title": f"{h1}: awards, obligations, status", "h1": h1,
                    "description": f"{h1}: {F.count(n)} awards, {F.count(funded)} currently funded, {F.money(obl)} obligated ({window}); largest awards and obligations by year.",
                    "summary": T(tmpl, awards=F.count(n), name=name, window=window, funded=F.count(funded), usaid=F.count(usaid), obl=F.money(obl),
                                 deob=T("country_deob", d=F.money(abs(deob))) if deob else "")
                               + (" " + T("country_multi", m=F.count(n_multi), name=name) if kind == "country" and n_multi else ""),
                    "updated": updated, "breadcrumbs": [("State aid data", "aid/"), (crumb, base)],
                    "tables": tables, "chart": F.svg_chart([{"label": "Obligated", "points": list(zip(fy, by))}], f"{h1}: obligations by fiscal year") if len(fy) > 1 else "",
                    "chart_caption": "Obligations by fiscal year, nominal dollars.",
                    "sources": src, "related": rel + [(f"All {plural}", base)], "citation": cite(h1, path),
                    "app": "index.html#tab=awards&" + {"country": "country", "sector": "sector"}.get(kind, "q") + "=" + name.replace(" ", "%20")[:80],
                    "api": f"api/{kind}/{path.split('/')[2]}.json",
                    "api_data": {kind: name, "awards": n, **({"deobligated_single_country_usd": deob, "awards_covering_other_countries": n_multi} if kind == "country" else {}), "currently_funded": funded, "former_usaid": usaid, "obligated_usd": obl, "window": window,
                                 "obligated_by_fy_usd": {str(y): v for y, v in zip(fy, by)},
                                 "largest_awards": [{"title": t, "recipient": rc, "obligated_usd": o, "status": s_, "origin": og, "award_id": aid} for t, rc, o, s_, og, aid in top],
                                 "page": site["base_url"] + path, "data_date": updated},
                    "dataset": ds(name if kind == "country" else None),
                })
            counts[kind] = len(rows_by[kind])
            pages.append({"path": base, "title": f"State Department foreign aid by {crumb.lower()}", "h1": crumb,
                          "description": f"Every {kind if kind != 'sector' else 'program area'} in the State Department foreign-aid database with awards, funding status and obligations ({window}).",
                          "summary": T(f"{kind}_index", n=F.count(len(rows_by[kind])), all=F.count(st.get("countries", 0))), "updated": updated, "breadcrumbs": [("State aid data", "aid/")],
                          "tables": [{"title": crumb, "columns": [crumb[:-1] if crumb.endswith("s") else crumb, "Awards", "Currently funded", "Obligated (USD)"],
                                      "rows": [[(r[0], paths[(kind, r[0])]), F.count(r[1]), F.count(r[2]), F.money(r[4])] for r in sorted(rows_by[kind], key=lambda r: -(r[4] or 0))]}],
                          "citation": cite(crumb, base), "app": "index.html"})
    pages.append({
        "path": "aid/methodology/", "title": "How the State Department foreign-aid database is built", "h1": "Methodology",
        "description": "Sources, the foreign-aid test, merging across agencies, links to former USAID projects and the checks behind the State Foreign Aid Explorer.",
        "summary": T("method"),
        "paragraphs": ["An award is kept when it is funded from a foreign-assistance account of the Department of State or of USAID (after the transfer of USAID's programs to State), as listed in federal_accounts.csv.",
                       "Transactions of one award reported by several agencies are merged into one row; the latest administering agency is shown.",
                       "Former USAID awards are linked to the USAID Project Master Database by award number; new State awards can carry an inferred USAID predecessor, marked as inferred.",
                       "Amounts are obligations in nominal U.S. dollars from USAspending.gov, net of deobligations in the period. Country totals add only awards for that country alone; awards that cover several countries are listed and counted on each country page but are not in its total.",
                       "Every build is checked before publishing; REPORT.md lists the checks."]
                      + ([T("loc_skip", u=F.count(len(loc_skip["unrecognized"])), z=F.count(len(loc_skip["no_obligations"])),
                            ex=", ".join(f"“{x}”" for x in loc_skip["unrecognized"][:5]) or "none")] if have else []),
        "updated": updated, "breadcrumbs": [("State aid data", "aid/")],
        "tables": [{"title": "Current build", "columns": ["Measure", "Value"], "numeric": False,
                    "rows": [[k.replace("_", " "), F.money(v) if k.endswith("_usd") else (F.count(v) if isinstance(v, (int, float)) else v)] for k, v in st.items()]}] if st else [],
        "sources": src, "citation": cite("Methodology", "aid/methodology/"), "app": "index.html",
        "api": "api/methodology.json", "api_data": {"stats": st, "locations_without_a_page": loc_skip, "page": site["base_url"] + "aid/methodology/", "data_date": updated},
    })
    browse = [("Countries with pages (three or more awards)", "aid/country/", str(counts.get("country", ""))), ("Agencies", "aid/agency/", str(counts.get("agency", ""))),
              ("Awarding offices", "aid/office/", str(counts.get("office", ""))), ("Program areas", "aid/sector/", str(counts.get("sector", "")))] if have else []
    pages.append({
        "path": "aid/", "title": (f"State Department database: {F.count(st.get('awards', 0))} foreign-aid awards since FY{fy[0]}" if have and fy
                                  else "State Department foreign-aid database: awards after USAID, by country"),
        "h1": "U.S. foreign aid after USAID, award by award",
        "description": "Free, open database of the foreign-aid awards the U.S. Department of State funds and administers, including former USAID awards, by country, agency and program area.",
        "summary": T("hub", name=site["name"], awards=F.count(st.get("awards", 0)), window=window, usaid=F.count(st.get("former_usaid_awards", 0)),
                     obl=F.money(st.get("obligated_in_window_usd"))) if have else T("hub_empty", name=site["name"]),
        "updated": updated, "breadcrumbs": [],
        "tables": [{"title": "Key figures", "columns": ["Figure", "Value"], "numeric": False, "rows": [
            ["Awards", F.count(st.get("awards", 0))], ["Currently funded", F.count(st.get("currently_funded_awards", 0))],
            ["Former USAID awards", F.count(st.get("former_usaid_awards", 0))], [f"Obligated ({window})", F.money(st.get("obligated_in_window_usd"))],
            ["Countries and territories with awards", F.count(st.get("countries", 0))],
            ["Countries with pages (three or more awards)", F.count(counts.get("country", 0))]]}] if have else [],
        "lists": [{"title": "Browse", "items": browse + [("Methodology", "aid/methodology/", "")]}],
        "sources": src, "citation": cite("State Department foreign-aid database", "aid/"), "app": "index.html",
        "api": "api/index.json", "api_data": {"data_date": updated, "base_url": site["base_url"], "patterns": API_PATTERNS, "stats": st, "data_published": have},
        "dataset": ds() if have else None,
    })
    if not have:
        pages[-1].pop("dataset")
    return site, pages, st, updated, counts, have


API_PATTERNS = {
    "country": "aid/country/<country>/  ·  api/country/<country>.json",
    "agency": "aid/agency/<agency>/  ·  api/agency/<agency>.json",
    "office": "aid/office/<office>/  ·  api/office/<office>.json",
    "program area": "aid/sector/<sector>/  ·  api/sector/<sector>.json",
    "methodology": "aid/methodology/  ·  api/methodology.json",
}


def llms_texts(site, st, updated, counts, have, pages):
    base = site["base_url"]
    figs = (f"""- Awards: {F.count(st.get('awards', 0))}; currently funded: {F.count(st.get('currently_funded_awards', 0))}; former USAID awards: {F.count(st.get('former_usaid_awards', 0))}
- Obligated ({st.get('window', '')}): {F.money(st.get('obligated_in_window_usd'))}
- Pages: {counts.get('country', 0)} countries, {counts.get('agency', 0)} agencies, {counts.get('office', 0)} awarding offices, {counts.get('sector', 0)} program areas"""
            if have else "- The first data build has not been published yet; figures appear here after it.")
    head = f"""# {site['name']}

> Free, open database of the foreign-aid awards funded or administered by the U.S. Department of State, including
> the former USAID awards State took over, built from the USAspending.gov award archive and linked to the USAID
> Project Master Database. Data of {updated}.

## Key figures (generated from the data)

{figs}

## How to cite

Yobie Benjamin, State Foreign Aid Explorer (data of {updated}), {base}. Each page carries its own citation line.
Cite USAspending.gov as the underlying source (see {base}aid/methodology/).

## Read before quoting a number

- Amounts are obligations in nominal U.S. dollars from USAspending.gov, in the window shown.
- Country totals add only awards for that country alone; awards that cover several countries are listed and counted on each country page but are not in its total.
- Page-load count: each page loads one image from hits.sh (open source) that counts page loads (not people;
  bots included) and shows the site total; the image request sends hits.sh the visitor's IP address. The site sets
  no cookies. Per-day counts: https://hits.sh/yobiebenjamin.github.io/state-foreign-aid-master/

## Pages and JSON (static, no JavaScript needed)

- Hub: {base}aid/   ·  machine index: {base}api/index.json
""" + "".join(f"- {k}: {base}{v.split('  ·  ')[0]}  ·  {base}{v.split('  ·  ')[1]}\n" for k, v in API_PATTERNS.items()) + f"""- Full data: {base}results/state_awards.csv.gz, {base}results/state_awards.parquet, {base}results/state_by_country.csv
- Sitemap: {base}sitemap.xml
- Interactive app (search, filters): {base}
"""
    full = head + "\n## All pages\n\n" + "".join(f"- {p['h1']}: {base}{p['path']}\n" for p in sorted(pages, key=lambda x: x["path"]))
    return head, full


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(ROOT))
    root = Path(ap.parse_args().root)
    for k, t in TEMPLATES.items():
        bad = F.lint(re.sub(r"\{\w+\}", " ", t))
        if bad:
            raise SystemExit(f"template {k}: judgment word(s) {bad}")
    site, pages, st, updated, counts, have = build(root)
    head, full = llms_texts(site, st, updated, counts, have, pages)
    hub = next(p for p in pages if p["path"] == "aid/")
    F.update_marked(root / "index.html", "<!-- GENERATED: head (findability_pages.py) -->", "<!-- END GENERATED: head -->",
                    # the award count comes from the data, as on the hub (no "every award" claim)
                    F.home_head(site, "State Foreign Aid Explorer: " + (f"{F.count(st.get('awards', 0))} State Department foreign-aid awards since "
                                f"{st.get('window', 'FY2025').split('-')[0].split(' ')[0]}" if have else "State Department foreign-aid awards after USAID"),
                                "Free, open, searchable database of the foreign-aid awards the U.S. Department of State funds and administers, "
                                "including the former USAID awards, linked to the USAID project database.",
                                {**hub, "path": "", "dataset": hub.get("dataset") or {"temporalCoverage": "2025/..", "keywords": ["Department of State", "foreign aid"]}}))
    F.update_hits(root / "index.html", site)     # the page-load counter image at the bottom of the footer
    sums = F.write_site(root, site, pages, head, full)
    kinds = {}
    for p in pages:
        parts = p["path"].split("/")
        k = parts[1] if len(parts) > 2 and parts[1] else "hub"
        kinds[k] = kinds.get(k, 0) + 1
    print(f"findability: {len(pages)} pages, {len(sums)} files; by type: {json.dumps(kinds, sort_keys=True)}"
          + ("" if have else " (no data published yet: hub and methodology only)"))


if __name__ == "__main__":
    main()
