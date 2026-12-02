#!/usr/bin/env python3
"""Findability layer tests (blocking): generate the static pages from the published results into a scratch copy,
then check them (findability.py check_site: one H1, canonical, parsable JSON-LD with breadcrumbs, no executable
script, no style attribute, no broken links, no orphan pages, no duplicate titles or descriptions, every page in a
sitemap and every sitemap URL a page, robots.txt allows every listed crawler), that the sentence templates carry no
judgment words, that a second run is byte-identical, and that a stale page is removed.

  python3 tests/findability_test.py [--keep DIR] [--results DIR]"""
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import findability as F  # noqa: E402
import findability_pages as FP  # noqa: E402

# what this site's generator must produce
EXPECT_TYPES = ("country", "agency", "office", "sector", "methodology")
SAMPLE_JSON = "api/country/kenya.json"
SAMPLE_OK = lambda d: d.get("awards", 0) > 0 and d.get("obligated_by_fy_usd")  # noqa: E731
LLMS_PATTERN = "api/country/<country>.json"


def FIXTURE(res):
    """Synthetic results in the real layout of state_pipeline.write_outputs (no data is published yet)."""
    import duckdb
    res.mkdir(parents=True)
    rows = []
    for i in range(40):
        c = ["Kenya", "Ethiopia", "Ukraine", "Kenya|Uganda", "Uganda", "1000", "Uganda"][i % 7]   # "1000": a junk value
        rows.append((f"K{i}", f"AWD{i:03d}", f"Award {i} for health and governance", f"Recipient {i % 7}", c, c.count("|") + 1,
                     ["Former USAID award", "State award"][i % 2], ["active", "ended"][i % 3 == 0], i % 3 != 0,
                     ["Department of State", "Agency for International Development"][i % 4 == 0],
                     ["BUREAU OF GLOBAL HEALTH SECURITY", "USAID/KENYA", "BUREAU OF POPULATION, REFUGEES, AND MIGRATION"][i % 3],
                     ["Health", "Humanitarian Assistance", "Democracy, Human Rights, and Governance"][i % 3],
                     1e6 * (i + 1), 4e5 * (i + 1), 6e5 * (i + 1), -5e4 * (i % 4 == 1)))
    con = duckdb.connect()
    con.execute("""CREATE TABLE t (award_key VARCHAR, award_id VARCHAR, title VARCHAR, recipient VARCHAR, countries VARCHAR, n_countries INT,
                   origin VARCHAR, status VARCHAR, currently_funded BOOLEAN, administered_by VARCHAR, awarding_office VARCHAR, sector VARCHAR,
                   obligated_since_fy_from_usd DOUBLE, obligated_fy2025_usd DOUBLE, obligated_fy2026_usd DOUBLE, deobligated_usd DOUBLE)""")
    con.executemany("INSERT INTO t VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    con.execute(f"COPY t TO '{res / 'state_awards.parquet'}' (FORMAT parquet)")
    (res / "stats.json").write_text(json.dumps({"built_utc": "2026-12-01 09:00", "window": "FY2025-FY2026 (transactions from 2024-10-01)",
                                                "awards": 40, "currently_funded_awards": 26, "former_usaid_awards": 20, "obligated_in_window_usd": 8.2e8, "countries": 4}))
    (res / "REPORT.md").write_text("PASSED\n")
    con.execute(f"COPY (SELECT * FROM t) TO '{res / 'state_by_country.csv'}' (HEADER)")
    import gzip
    (res / "state_awards.csv.gz").write_bytes(gzip.compress(b"award_key\n", mtime=0))

fails = 0


def ok(name, cond, extra=""):
    global fails
    fails += 0 if cond else 1
    print(f"  [{'ok' if cond else 'FAIL'}] {name}{'' if cond or not extra else ' — ' + str(extra)[:400]}")


keep = sys.argv[sys.argv.index("--keep") + 1] if "--keep" in sys.argv else None
tmp = Path(keep) if keep else Path(tempfile.mkdtemp(prefix="findability_"))
if tmp.exists():
    shutil.rmtree(tmp)
tmp.mkdir(parents=True)
for f in ("index.html", "site.config.json"):
    shutil.copy(ROOT / f, tmp / f)
if "--results" in sys.argv:     # published results from elsewhere (e.g. a copy of the live site's results/)
    shutil.copytree(sys.argv[sys.argv.index("--results") + 1], tmp / "results")
elif FIXTURE:
    FIXTURE(tmp / "results")       # synthetic results in the real layout (no data published yet)
else:
    shutil.copytree(ROOT / "results", tmp / "results")
print(f"FINDABILITY TESTS (scratch: {tmp})")
gen = [sys.executable, str(ROOT / "findability_pages.py"), "--root", str(tmp)]
r = subprocess.run(gen, capture_output=True, text=True)
ok("pages generated", r.returncode == 0, r.stderr[-800:])
print("  " + r.stdout.strip())
base = json.loads((tmp / "site.config.json").read_text())["base_url"]
probs = F.check_site(tmp, base)
ok(f"structural checks ({len(probs)} problems)", not probs, "; ".join(probs[:8]))
ok("sentence templates carry no judgment words", not any(F.lint(re.sub(r"\{\w+\}", " ", t)) for t in FP.TEMPLATES.values()))
man1 = (tmp / F.MANIFEST).read_text()
idx1 = (tmp / "index.html").read_text()
r = subprocess.run(gen, capture_output=True, text=True)
ok("a second run is byte-identical (deterministic)", r.returncode == 0 and (tmp / F.MANIFEST).read_text() == man1 and (tmp / "index.html").read_text() == idx1)
man = F.read_manifest(tmp)
stale = "budget/account/zzz-stale/index.html"
(tmp / stale).parent.mkdir(parents=True)
(tmp / stale).write_text("stale")
(tmp / F.MANIFEST).write_text(man1 + f"{hashlib.sha256(b'stale').hexdigest()}  {stale}\n")
subprocess.run(gen, capture_output=True, text=True)
ok("a page no longer produced is removed", not (tmp / stale).exists() and not (tmp / stale).parent.exists())
pages = [f for f in man if f.endswith("index.html")]
kinds = {}
for f in pages:
    k = f.split("/")[1] if f.count("/") > 1 else "hub"
    kinds[k] = kinds.get(k, 0) + 1
ok("every page type present", all(kinds.get(k) for k in EXPECT_TYPES), kinds)
api = [f for f in man if f.startswith("api/")]
ok("a JSON file for every data page (section index pages excepted)", len(api) >= len(pages) - 20, f"{len(api)} JSON, {len(pages)} pages")
sample = json.loads((tmp / SAMPLE_JSON).read_text()) if (tmp / SAMPLE_JSON).exists() else {}
ok(f"sample JSON ({SAMPLE_JSON}) carries figures", SAMPLE_OK(sample), str(sample)[:200])
sm = (tmp / "sitemap.xml").read_text()
ok("sitemap index and llms files present", "<sitemapindex" in sm and (tmp / "llms.txt").exists() and (tmp / "llms-full.txt").exists())
llms = (tmp / "llms.txt").read_text()
ok("llms.txt has key figures, citation and URL patterns", "## Key figures" in llms and "## How to cite" in llms and LLMS_PATTERN in llms)
robots = (tmp / "robots.txt").read_text()
ok("robots.txt allows the AI crawlers", all(f"User-agent: {a}\nAllow: /" in robots for a in F.AI_CRAWLERS))
key = json.loads((tmp / "site.config.json").read_text())["indexnow_key"]
ok("IndexNow key file served", re.fullmatch(r"[0-9a-f]{32}", key) and (tmp / f"{key}.txt").read_text().strip() == key)
cfg = json.loads((tmp / "site.config.json").read_text())
gf = cfg.get("google_verification_file")
ok("Google verification file at the site root, exact content",
   not gf or (tmp / gf).read_bytes() == f"google-site-verification: {gf}".encode() and gf in man)
bk = cfg.get("bing_msvalidate")
ok("BingSiteAuth.xml at the site root, exact content",
   not bk or (tmp / "BingSiteAuth.xml").read_bytes() == f'<?xml version="1.0"?>\n<users>\n\t<user>{bk}</user>\n</users>'.encode())
ok("verification meta tags on the home page",
   (not cfg.get("google_site_verification") or f'<meta name="google-site-verification" content="{cfg["google_site_verification"]}">' in idx1)
   and (not bk or f'<meta name="msvalidate.01" content="{bk}">' in idx1))
ok("verification files match the committed copies (served before the first generated publish)",
   all((ROOT / f).read_bytes() == (tmp / f).read_bytes() for f in ([gf] if gf else []) + (["BingSiteAuth.xml"] if bk else [])))
png = (tmp / "share.png").read_bytes()
ok("share image is a 1200x630 PNG", png[:8] == b"\x89PNG\r\n\x1a\n" and png[16:24] == (1200).to_bytes(4, "big") + (630).to_bytes(4, "big"))
head = idx1[idx1.index("<!-- GENERATED: head"):idx1.index("<!-- END GENERATED: head -->")]
ok("app home: canonical, Open Graph, Dataset JSON-LD", '<link rel="canonical"' in head and 'og:image' in head and '"@type":"Dataset"' in head)
old = man1
new = old.replace(old.splitlines()[5][:64], "0" * 64)
ok("IndexNow: changed pages are listed", len(F.changed_urls(old, new, base)) <= 1 and F.changed_urls(old, old, base) == [])
size = sum((tmp / f).stat().st_size for f in man)
print(f"  generated: {len(pages)} pages, {len(api)} JSON files, {len(man)} files, {size / 1e6:.1f} MB")
ok("generated files well under GitHub Pages' 1 GB", size < 300e6)
# a country's amount equals the sum of its yearly rows (awards for that country only)
bad = []
for f in sorted((tmp / "api" / "country").glob("*.json")):
    cd_ = json.loads(f.read_text())
    if abs(sum(cd_["obligated_by_fy_usd"].values()) - (cd_["obligated_usd"] or 0)) > 1:
        bad.append(f"{f.name}: {cd_['obligated_usd']} vs {sum(cd_['obligated_by_fy_usd'].values())}")
ok("country pages: amount = sum of its yearly rows", not bad, bad[:5])
# deobligations named in the sentence; awards covering other countries listed but not in the total
bad, seen = [], 0
for f in sorted((tmp / "api" / "country").glob("*.json")):
    cd_ = json.loads(f.read_text())
    html = (tmp / cd_["page"][len(base):] / "index.html").read_text()
    d = cd_["deobligated_single_country_usd"]
    if d and f"net of {F.money(abs(d))} in deobligations" not in html:
        bad.append(f"{f.name}: deobligations not stated")
    if cd_["awards_covering_other_countries"]:
        seen += 1
        if "Largest awards that also cover other countries (not in the total above)" not in html:
            bad.append(f"{f.name}: multi-country awards not listed")
ok(f"country pages: deobligations stated, multi-country awards listed ({seen} pages with them)", not bad and seen, bad[:5])
hub = (tmp / "aid" / "index.html").read_text()
st_ = json.loads((tmp / "results" / "stats.json").read_text())
ok("hub title gives the award count; both country numbers are labelled",
   f"{F.count(st_['awards'])} foreign-aid awards since FY" in hub and "Countries and territories with awards" in hub
   and "Countries with pages (three or more awards)" in hub)
txt = " ".join(re.sub(r"<[^>]+>", " ", (tmp / f).read_text()) for f in pages)
plur = sorted(set(re.findall(r"(?<![\d.,$])\b1 (?:are|awards|countries|years|agencies|offices|areas)\b", txt)))
ok("number agreement: no '1 are' / '1 awards'", not plur, plur)
# before the first data build is published: hub and methodology only, and the checks still pass
empty = Path(tempfile.mkdtemp(prefix="findability_empty_"))
for f in ("index.html", "site.config.json"):
    shutil.copy(ROOT / f, empty / f)
(empty / "results").mkdir()
r = subprocess.run([sys.executable, str(ROOT / "findability_pages.py"), "--root", str(empty)], capture_output=True, text=True)
ep = [f for f in F.read_manifest(empty) if f.endswith("index.html")]
ok("no data yet: hub and methodology only, structural checks pass",
   r.returncode == 0 and sorted(ep) == ["aid/index.html", "aid/methodology/index.html"] and not F.check_site(empty, base), r.stderr[-300:] + str(ep))
shutil.rmtree(empty)
# cache-busting: index.html loads site/app.js and site/style.css with the hash site/build.sh stamps (sha1, 10 hex)
idx_now = (ROOT / "index.html").read_text()
stale = [f for f in ("site/app.js", "site/style.css")
         if f'{f}?v={hashlib.sha1((ROOT / f).read_bytes()).hexdigest()[:10]}"' not in idx_now]
ok("index.html carries the current hash of site/app.js and site/style.css (run site/build.sh)", not stale, stale)

# the app's home title and description give computed counts, not "every"/"all" claims
_t = re.search(r"<title>([^<]*)</title>", idx1).group(1)
_d = re.search(r'<meta name="description" content="([^"]*)"', idx1).group(1)
ok("home title and description: no 'every'/'all', a computed count in the title",
   not re.search(r"\b(every|all)\b", _t + " " + _d, re.I) and re.search(r"\b\d[\d,]*\b", _t), f"{_t} | {_d}")

# country pages only for recognized locations with obligations; skipped values are counted on the methodology page
import places  # noqa: E402
cj = [json.loads(f.read_text()) for f in sorted((tmp / "api" / "country").glob("*.json"))]
ok(f"country pages only for countries, former countries and named regions ({len(cj)} pages)",
   cj and all(places.classify(j["country"]) for j in cj), [j["country"] for j in cj if not places.classify(j["country"])][:10])
ok("no country page whose own total is $0", all(j["obligated_usd"] for j in cj), [j["country"] for j in cj if not j["obligated_usd"]])
mj = json.loads((tmp / "api" / "methodology.json").read_text())
ok("skipped location values are counted on the methodology page", "locations_without_a_page" in mj
   and "Location values without a page" in (tmp / "aid" / "methodology" / "index.html").read_text())

# the page-load counter image (hits.sh): on the app home and every static page, image origin only, no script added
site_cfg = F.load_config(tmp, FP.DEFAULTS)
hp = F.hits_problems(tmp, site_cfg, pages)
ok(f"hits image on the app home and all {len(pages)} static pages; policy img-src https://hits.sh only", F.hits_key(site_cfg) and not hp, hp[:5])
off = dict(site_cfg, hits="")
ok("hits off: no image, the static policy without hits.sh", F.hits_img(off) == "" and "hits.sh" not in F.page_csp(off))
ok("hits image: fixed size (no layout shift), eager, no referrer, no label text",
   all(x in F.hits_img(site_cfg) for x in ('width="80"', 'height="14"', 'loading="eager"', 'decoding="async"', 'referrerpolicy="no-referrer"', "label=%20")))

if not keep:
    shutil.rmtree(tmp)
print(f"\nFINDABILITY TESTS {'FAILED (' + str(fails) + ')' if fails else 'PASSED'}")
sys.exit(1 if fails else 0)
