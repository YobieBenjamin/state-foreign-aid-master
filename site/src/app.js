// State Foreign Aid Explorer — runs DuckDB (WASM) in the browser over the published Parquet files.
import * as duckdb from "@duckdb/duckdb-wasm";

// The engine is served from this site (site/duckdb), not a third-party CDN.
const CDN = new URL("site/duckdb/", location.href).href;
const params = new URLSearchParams(location.search);
// Data always comes from this site's own results/ folder. (An earlier "?data=" link option was
// removed: it let anyone craft a link on this domain that displayed someone else's files.)
const DATA = new URL("./results/", location.href).href;
const USAID_SITE = "https://yobiebenjamin.github.io/usaid-project-master/";
const PAGE = 50;

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v) => (typeof v === "bigint" ? Number(v) : v);
const usd = (v) => {
  v = num(v);
  if (!v) return "—";
  const s = v < 0 ? "−$" : "$";
  const a = Math.abs(v);
  if (a >= 1e9) return s + (a / 1e9).toFixed(2) + "B";
  if (a >= 1e6) return s + (a / 1e6).toFixed(1) + "M";
  if (a >= 1e3) return s + Math.round(a / 1e3) + "K";
  return s + Math.round(a);
};
const split = (s) => String(s || "").split("|").filter(Boolean);
const day = (v) => {
  if (v === null || v === undefined || v === "") return "";
  if (v instanceof Date) return v.toISOString().slice(0, 10);
  if (typeof v === "number" || typeof v === "bigint") return new Date(Number(v)).toISOString().slice(0, 10);
  return String(v).slice(0, 10);
};

let db, conn;
const state = { tab: "awards", a: {}, apage: 0 };

// ------------------------------------------------------------------ boot
const BUILD_STATUS = "https://github.com/YobieBenjamin/state-foreign-aid-master/actions";

// Thrown when the data files have not been published yet (first build still running).
class NotPublished extends Error {}

async function boot() {
  // Check that the data exists before loading the engine, so a fresh deployment whose first
  // build has not published results/ yet shows a friendly notice instead of a raw HTTP 404.
  setStatus("Checking for published data…");
  let probe;
  try { probe = await fetch(DATA + "state_awards_search.parquet", { method: "HEAD", cache: "no-store" }); }
  catch { probe = null; /* network hiccup: let the normal load report it */ }
  if (probe && probe.status === 404) throw new NotPublished();

  setStatus("Loading the database engine…");
  const bundles = {
    mvp: { mainModule: CDN + "duckdb-mvp.wasm", mainWorker: CDN + "duckdb-browser-mvp.worker.js" },
    eh: { mainModule: CDN + "duckdb-eh.wasm", mainWorker: CDN + "duckdb-browser-eh.worker.js" },
  };
  const bundle = await duckdb.selectBundle(bundles);
  const workerUrl = URL.createObjectURL(new Blob([`importScripts("${bundle.mainWorker}");`], { type: "text/javascript" }));
  db = new duckdb.AsyncDuckDB(new duckdb.ConsoleLogger(duckdb.LogLevel.WARNING), new Worker(workerUrl));
  await db.instantiate(bundle.mainModule, bundle.pthreadWorker);
  URL.revokeObjectURL(workerUrl);
  conn = await db.connect();
  try {
    const [{ v }] = (await conn.query("SELECT version() AS v")).toArray().map((r) => r.toJSON());
    const plat = bundle.mainModule.includes("-eh") ? "wasm_eh" : "wasm_mvp";
    const ext = new URL("site/ext", location.href).href;
    const head = await fetch(`${ext}/${v}/${plat}/parquet.duckdb_extension.wasm`, { method: "HEAD" });
    if (head.ok) await conn.query(`SET custom_extension_repository = '${ext}'`);
  } catch { /* default repository */ }

  setStatus("Downloading the data…");
  const progress = {};
  const tick = () => {
    const got = Object.values(progress).reduce((a, p) => a + p.got, 0);
    const tot = Object.values(progress).reduce((a, p) => a + (p.total || 0), 0);
    setStatus(`Downloading the data… ${(got / 1e6).toFixed(1)}${tot ? " of " + (tot / 1e6).toFixed(1) : ""} MB`);
  };
  await Promise.all(["state_awards_search", "state_by_country", "health_compacts", "funding_opportunities"]
    .map((f) => loadFile(f, progress, tick)));
  await conn.query(`CREATE TABLE awards AS SELECT *,
      lower(concat_ws(' ', award_key, award_id, title, description, recipient, countries, iso3, sector,
                      usaid_project_uid, usaid_project_title)) AS _q
    FROM read_parquet('state_awards_search.parquet')`);
  await conn.query(`CREATE TABLE countries AS SELECT * FROM read_parquet('state_by_country.parquet')`);
  await conn.query(`CREATE TABLE compacts AS SELECT * FROM read_parquet('health_compacts.parquet')`);
  await conn.query(`CREATE TABLE opportunities AS SELECT * FROM read_parquet('funding_opportunities.parquet')`);

  await fillFilters();
  await loadStats();
  readHash();
  setStatus("");
  $("#app").classList.remove("loading");
  show(state.tab);
}

async function loadFile(name, progress = {}, tick = () => {}) {
  const r = await fetch(DATA + name + ".parquet");
  if (r.status === 404 && name === "state_awards_search") throw new NotPublished();
  if (!r.ok) throw new Error(`${name}.parquet: HTTP ${r.status}`);
  const total = +r.headers.get("content-length") || 0;
  progress[name] = { got: 0, total };
  const reader = r.body.getReader(), parts = [];
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parts.push(value);
    progress[name].got += value.length;
    tick();
  }
  const buf = new Uint8Array(progress[name].got);
  let o = 0;
  for (const p of parts) { buf.set(p, o); o += p.length; }
  await db.registerFileBuffer(name + ".parquet", buf);
}

const FULL = { awards_full: "state_awards", federal_accounts: "federal_accounts" };
const loaded = {};
async function ensure(view) {
  if (!loaded[view]) {
    loaded[view] = (async () => {
      const progress = {};
      await loadFile(FULL[view], progress, () =>
        setStatus(`Loading ${view.replace("_", " ")}… ${(progress[FULL[view]].got / 1e6).toFixed(1)} MB`));
      await conn.query(`CREATE OR REPLACE VIEW ${view} AS SELECT * FROM read_parquet('${FULL[view]}.parquet')`);
      setStatus("");
    })().catch((e) => { delete loaded[view]; throw e; });
  }
  return loaded[view];
}

function setStatus(msg, err = false) {
  const el = $("#status");
  el.textContent = msg;
  el.className = err ? "status error" : "status";
  el.hidden = !msg;
}

async function q(sql, args = []) {
  if (!args.length) return (await conn.query(sql)).toArray().map((r) => r.toJSON());
  const st = await conn.prepare(sql);
  try {
    return (await st.query(...args)).toArray().map((r) => r.toJSON());
  } finally {
    await st.close();
  }
}

async function loadStats() {
  const [a] = await q(`SELECT count(*) n, count(*) FILTER (WHERE currently_funded) cf,
      sum(obligated_since_fy_from_usd) FILTER (WHERE currently_funded) cf_amt,
      count(*) FILTER (WHERE origin = 'Former USAID award') fu,
      count(*) FILTER (WHERE usaid_project_uid <> '' OR has_inferred_predecessor) linked FROM awards`);
  const [c] = await q(`SELECT count(*) n FROM countries WHERE country <> 'Unspecified'`);
  $("#stats").innerHTML = `
    <div><b>${num(a.cf).toLocaleString()}</b><span>currently funded awards</span></div>
    <div><b>${usd(a.cf_amt)}</b><span>obligated to them since FY2025</span></div>
    <div><b>${num(a.fu).toLocaleString()}</b><span>former USAID awards</span></div>
    <div><b>${num(a.linked).toLocaleString()}</b><span>tied to USAID projects</span></div>
    <div><b>${num(c.n).toLocaleString()}</b><span>countries</span></div>`;
  try {
    const s = await (await fetch(DATA + "stats.json")).json();
    $("#built").textContent = s.built_utc ? s.built_utc + " UTC" : "";
    $("#window").textContent = s.window || "";
  } catch { /* optional */ }
}

async function fillFilters() {
  const cs = await q(`SELECT country, awards FROM countries ORDER BY country = 'Unspecified', country`);
  $("#a-country").innerHTML = `<option value="">All countries</option>` +
    cs.map((c) => `<option value="${esc(c.country)}">${esc(c.country)} (${num(c.awards).toLocaleString()})</option>`).join("");
  const ss = await q(`SELECT s, count(*) n FROM (SELECT unnest(string_split(sector, '|')) s FROM awards) WHERE s <> ''
                      GROUP BY 1 ORDER BY 2 DESC LIMIT 80`);
  $("#a-sector").innerHTML = `<option value="">Any sector / listing</option>` +
    ss.map((r) => `<option value="${esc(r.s)}">${esc(r.s)} (${num(r.n).toLocaleString()})</option>`).join("");
}

// ------------------------------------------------------------------ awards
function awardWhere() {
  const f = state.a, w = [], a = [];
  for (const t of (f.q || "").toLowerCase().split(/\s+/).filter(Boolean)) { w.push("_q LIKE ?"); a.push("%" + t + "%"); }
  if (f.country) { w.push("list_contains(string_split(countries, '|'), ?)"); a.push(f.country); }
  if (f.origin) { w.push("origin = ?"); a.push(f.origin); }
  if (f.sector) { w.push("list_contains(string_split(sector, '|'), ?)"); a.push(f.sector); }
  if (f.instr) { w.push("instrument = ?"); a.push(f.instr); }
  if (f.status === "funded") w.push("currently_funded");
  else if (f.status) { w.push("status = ?"); a.push(f.status); }
  if (f.link === "direct") w.push("usaid_project_uid <> ''");
  if (f.link === "inferred") w.push("has_inferred_predecessor");
  if (f.link === "any") w.push("(usaid_project_uid <> '' OR has_inferred_predecessor)");
  if (f.link === "none") w.push("usaid_project_uid = '' AND NOT has_inferred_predecessor");
  if (f.min) { w.push("obligated_since_fy_from_usd >= ?"); a.push(+f.min); }
  return { where: w.length ? "WHERE " + w.join(" AND ") : "", args: a };
}
const ORDERS = {
  amount: "obligated_since_fy_from_usd DESC NULLS LAST", total: "total_obligated_usd DESC NULLS LAST",
  ending: "end_date NULLS LAST", newest: "start_date DESC NULLS LAST", title: "title",
};

async function runAwards() {
  readForm();
  writeHash();
  const { where, args } = awardWhere();
  const order = ORDERS[state.a.sort] || ORDERS.amount;
  const [tot] = await q(`SELECT count(*) n, sum(obligated_since_fy_from_usd) amt,
      count(*) FILTER (WHERE currently_funded) cf FROM awards ${where}`, args);
  const rows = await q(`SELECT award_key, award_id, title, origin, status, currently_funded, instrument, recipient,
      countries, start_date, end_date, obligated_since_fy_from_usd, total_obligated_usd, usaid_project_uid,
      usaid_project_title, has_inferred_predecessor FROM awards ${where}
      ORDER BY ${order} LIMIT ${PAGE} OFFSET ${state.apage * PAGE}`, args);
  const n = num(tot.n);
  $("#a-summary").innerHTML = `${n.toLocaleString()} awards · ${num(tot.cf).toLocaleString()} currently funded · ` +
    `${usd(tot.amt)} obligated since FY2025`;
  $("#a-results").innerHTML = rows.length ? `
    <table><thead><tr><th>Award</th><th>Country</th><th>Period</th><th class="r" title="Net obligations since the start of FY2025">Obligated</th><th>Status</th></tr></thead>
    <tbody>${rows.map((r) => `
      <tr data-k="${esc(r.award_key)}" tabindex="0">
        <td><div class="t">${esc(r.title || r.award_id)}</div>
            <div class="sub">${esc(r.recipient)} · ${esc(r.award_id)}</div>
            <div class="chips"><span class="chip ${r.origin === "State award" ? "" : "alt"}">${esc(r.origin)}</span>
              ${r.usaid_project_uid ? `<span class="chip" title="${esc(r.usaid_project_title)}">USAID project linked</span>` : ""}
              ${r.has_inferred_predecessor ? `<span class="chip" title="Inferred from partner and country — not official">possible USAID predecessor</span>` : ""}</div></td>
        <td>${esc(split(r.countries).slice(0, 3).join(", "))}${split(r.countries).length > 3 ? "…" : ""}</td>
        <td class="nw small">${esc(day(r.start_date))}<br>→ ${esc(day(r.end_date))}</td>
        <td class="r nw">${usd(r.obligated_since_fy_from_usd)}</td>
        <td class="small">${r.currently_funded ? "<b>funded</b>" : esc(r.status)}</td>
      </tr>`).join("")}</tbody></table>` : `<p class="empty">No awards match. Try fewer words or wider filters.</p>`;
  pager("#a-pager", n, state.apage, (p) => { state.apage = p; runAwards(); });
  $$("#a-results tr[data-k]").forEach((tr) => {
    tr.onclick = () => openAward(tr.dataset.k);
    tr.onkeydown = (e) => e.key === "Enter" && openAward(tr.dataset.k);
  });
}

async function openAward(key) {
  const dlg = $("#detail");
  $("#detail-body").innerHTML = `<p class="muted">Loading award details…</p>`;
  dlg.showModal();
  await ensure("awards_full");
  const [p] = await q(`SELECT * FROM awards_full WHERE award_key = ?`, [key]);
  if (!p) { $("#detail-body").innerHTML = `<p>Not found.</p>`; return; }
  const amounts = Object.keys(p).filter((k) => k.endsWith("_usd") && num(p[k]))
    .map((k) => `<tr><td>${esc(k.replace(/_usd$/, "").replace(/_/g, " "))}</td><td class="r">${usd(p[k])}</td></tr>`).join("");
  const field = (label, v) => (v || v === 0) && String(v) !== "" ? `<dt>${label}</dt><dd>${v}</dd>` : "";
  const preds = split(p.possible_usaid_predecessors).map((x) => {
    const [uid, ...t] = x.split(": ");
    return `<li><a href="${USAID_SITE}#project=${encodeURIComponent(uid)}" target="_blank" rel="noopener">${esc(t.join(": ") || uid)}</a> <span class="muted small">${esc(uid)}</span></li>`;
  }).join("");
  $("#detail-body").innerHTML = `
    <h2>${esc(p.title || p.award_id)}</h2>
    <p class="muted">${esc(p.award_id)} · ${esc(p.instrument)}${p.award_type ? " · " + esc(p.award_type) : ""} ·
      <a href="${esc(p.usaspending_url)}" target="_blank" rel="noopener">USAspending.gov</a> · <a href="#" id="d-link">copy link</a></p>
    <div class="big">${usd(p.obligated_since_fy_from_usd)} <span class="muted small">net obligations since FY2025</span></div>
    ${amounts ? `<table class="mini">${amounts}</table>` : ""}
    <dl>
      ${field("Origin", esc(p.origin))}
      ${field("Administered by", esc(p.administered_by))}
      ${field("Status", esc(p.status) + (p.currently_funded ? " · currently funded" : "") + (p.ended_early_signal ? " · <b>ended since Jan 2025 with funds de-obligated</b>" : ""))}
      ${field("Period", esc([day(p.start_date), day(p.end_date)].filter(Boolean).join(" → ")) + (p.potential_end_date ? ` <span class="muted small">(planned end ${esc(day(p.potential_end_date))})</span>` : ""))}
      ${field("Last action", esc(day(p.last_action_date)))}
      ${field("Recipient", esc(p.recipient) + (p.recipient_country ? ` <span class="muted small">(${esc(p.recipient_country)})</span>` : ""))}
      ${field("Countries", esc(split(p.countries).join(", ")))}
      ${field("Sector / listing", esc(split(p.sector).join("; ")) + (p.assistance_listing ? ` <span class="muted small">${esc(p.assistance_listing)}</span>` : ""))}
      ${field("Awarding office", esc(split(p.awarding_office).join("; ")))}
      ${field("Funding office", esc(split(p.funding_office).join("; ")))}
      ${field("Federal accounts", esc(split(p.federal_accounts).join(", ")))}
      ${field("Counted as aid because", esc(p.fa_basis))}
      ${field("USAID project", p.usaid_project_uid ? `<a href="${USAID_SITE}#project=${encodeURIComponent(p.usaid_project_uid)}" target="_blank" rel="noopener">${esc(p.usaid_project_title || p.usaid_project_uid)}</a> <span class="muted small">(${esc(p.usaid_link)})</span>` : "")}
      ${field("Description", esc(p.description))}
    </dl>
    ${preds ? `<h3>Possible USAID predecessors</h3><ul class="docs">${preds}</ul><p class="note">${esc(p.predecessor_basis)}.</p>` : ""}`;
  $("#d-link").onclick = (e) => {
    e.preventDefault();
    navigator.clipboard?.writeText(location.href.split("#")[0] + "#award=" + encodeURIComponent(key));
    e.target.textContent = "copied";
  };
}

// ------------------------------------------------------------------ compacts, notices, countries
async function runCompacts() {
  const rows = await q(`SELECT * FROM compacts`);
  const cols = rows.length ? Object.keys(rows[0]).filter((c) => !["sheet", "country_iso3"].includes(c)) : [];
  $("#h-results").innerHTML = rows.length ? `<div class="scroll"><table><thead><tr>${cols.map((c) => `<th>${esc(c.replace(/_/g, " "))}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((r) => `<tr>${cols.map((c) => `<td class="${c === "country" ? "t" : "small"}">${esc(moneyish(c, r[c]))}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`
    : `<p class="empty">The agreements table was not available in this build.</p>`;
}
const moneyish = (c, v) => (/date|signed/i.test(c) && (typeof v === "number" || typeof v === "bigint" || v instanceof Date) ? day(v)
  : /(\$|usd|amount|commitment|investment|funding)/i.test(c) && /^-?\d+(\.\d+)?$/.test(String(v ?? "")) ? usd(Number(v)) : fmtCell(v));

async function runOpps() {
  const f = ($("#o-q").value || "").toLowerCase().split(/\s+/).filter(Boolean);
  const st = $("#o-status").value;
  const w = [], a = [];
  for (const t of f) { w.push("lower(concat_ws(' ', title, opportunity_number, agency, description)) LIKE ?"); a.push("%" + t + "%"); }
  if (st) { w.push("status = ?"); a.push(st); }
  const rows = await q(`SELECT * FROM opportunities ${w.length ? "WHERE " + w.join(" AND ") : ""}
                        ORDER BY open_date DESC NULLS LAST LIMIT 500`, a);
  $("#o-summary").textContent = `${rows.length.toLocaleString()} notices${rows.length === 500 ? " (first 500)" : ""}`;
  $("#o-results").innerHTML = rows.length ? `<table><thead><tr><th>Notice</th><th>Bureau</th><th>Opens</th><th>Closes</th>
    <th class="r">Est. total</th><th class="r">Ceiling</th><th>Status</th></tr></thead><tbody>
    ${rows.map((r) => `<tr><td><div class="t"><a href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.title)}</a></div>
      <div class="sub">${esc(r.opportunity_number)}${r.assistance_listings ? " · " + esc(r.assistance_listings) : ""}</div></td>
      <td class="small">${esc(r.agency)}</td><td class="nw small">${esc(day(r.open_date))}</td><td class="nw small">${esc(day(r.close_date))}</td>
      <td class="r">${usd(r.estimated_total_funding_usd)}</td><td class="r">${usd(r.award_ceiling_usd)}</td>
      <td class="small">${esc(r.status)}</td></tr>`).join("")}</tbody></table>` : `<p class="empty">No notices match.</p>`;
}

async function runCountries() {
  const rows = await q(`SELECT * FROM countries ORDER BY obligated_single_country_awards_usd DESC NULLS LAST`);
  $("#c-results").innerHTML = `<table><thead><tr><th>Country</th><th class="r">Awards</th><th class="r">Currently funded</th>
    <th class="r">Former USAID</th><th class="r">New State</th><th class="r">Obligated (single-country awards)</th>
    <th class="r">Multi-country awards (full value)</th></tr></thead><tbody>
    ${rows.map((r) => `<tr data-c="${esc(r.country)}" tabindex="0"><td class="t">${esc(r.country)}</td>
      <td class="r">${num(r.awards).toLocaleString()}</td><td class="r">${num(r.currently_funded_awards).toLocaleString()}</td>
      <td class="r">${num(r.former_usaid_awards).toLocaleString()}</td><td class="r">${num(r.state_awards).toLocaleString()}</td>
      <td class="r">${usd(r.obligated_single_country_awards_usd)}</td><td class="r">${usd(r.obligated_multi_country_awards_usd)}</td></tr>`).join("")}
    </tbody></table>`;
  $$("#c-results tr[data-c]").forEach((tr) => (tr.onclick = () => {
    $("#a-country").value = tr.dataset.c;
    state.apage = 0;
    show("awards");
  }));
}

// ------------------------------------------------------------------ SQL + CSV
async function runSQL() {
  const sql = $("#sql").value.trim();
  if (!sql) return;
  $("#sql-out").innerHTML = `<p class="muted">Running…</p>`;
  try {
    for (const v of Object.keys(FULL)) if (new RegExp(`\\b${v}\\b`, "i").test(sql)) await ensure(v);
    const t0 = performance.now();
    const rows = await q(sql);
    const cols = rows.length ? Object.keys(rows[0]) : [];
    $("#sql-out").innerHTML = `<p class="muted">${rows.length.toLocaleString()} rows · ${Math.round(performance.now() - t0)} ms
      ${rows.length ? `· <a href="#" id="sql-csv">download CSV</a>` : ""}</p>
      <div class="scroll"><table><thead><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>
      ${rows.slice(0, 500).map((r) => `<tr>${cols.map((c) => `<td>${esc(DATE_COLS.test(c) && typeof r[c] === "number" ? day(r[c]) : fmtCell(r[c]))}</td>`).join("")}</tr>`).join("")}
      </tbody></table></div>${rows.length > 500 ? `<p class="muted">Showing the first 500 rows; the CSV has all of them.</p>` : ""}`;
    $("#sql-csv")?.addEventListener("click", (e) => { e.preventDefault(); saveCSV(rows, "state_aid_query.csv"); });
  } catch (e) {
    $("#sql-out").innerHTML = `<p class="error">${esc(e.message)}</p>`;
  }
}
const fmtCell = (v) => (typeof v === "bigint" ? v.toString() : v instanceof Date ? v.toISOString().slice(0, 10) : v);
const DATE_COLS = /(_start|_end|_date)$/;

function saveCSV(rows, name) {
  const cols = rows.length ? Object.keys(rows[0]).filter((c) => c !== "_q") : [];
  const cell = (v, c) => {
    v = DATE_COLS.test(c) && typeof v === "number" ? day(v) : fmtCell(v);
    if (v === null || v === undefined) return "";
    v = String(v);
    return /[",\n\r]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v;
  };
  const csv = [cols.join(","), ...rows.map((r) => cols.map((c) => cell(r[c], c)).join(","))].join("\r\n");
  const a = Object.assign(document.createElement("a"), {
    href: URL.createObjectURL(new Blob(["﻿" + csv], { type: "text/csv" })), download: name,
  });
  document.body.appendChild(a);
  a.click();
  a.remove();
}

async function exportAwards(full) {
  const { where, args } = awardWhere();
  const btn = full ? $("#a-csv-full") : $("#a-csv");
  const label = btn.textContent;
  btn.textContent = "Preparing…";
  try {
    if (full) await ensure("awards_full");
    const rows = full
      ? await q(`SELECT f.* FROM awards_full f SEMI JOIN (SELECT award_key FROM awards ${where}) s USING (award_key)
                 ORDER BY f.obligated_since_fy_from_usd DESC NULLS LAST`, args)
      : await q(`SELECT * EXCLUDE (_q) FROM awards ${where} ORDER BY ${ORDERS[state.a.sort] || ORDERS.amount}`, args);
    saveCSV(rows, full ? "state_awards_full.csv" : "state_awards.csv");
  } finally {
    btn.textContent = label;
  }
}

// ------------------------------------------------------------------ UI plumbing
function pager(sel, n, page, go) {
  const pages = Math.ceil(n / PAGE);
  $(sel).innerHTML = pages > 1 ? `<button ${page ? "" : "disabled"} data-p="${page - 1}">← Prev</button>
    <span>Page ${(page + 1).toLocaleString()} of ${pages.toLocaleString()}</span>
    <button ${page + 1 < pages ? "" : "disabled"} data-p="${page + 1}">Next →</button>` : "";
  $$(`${sel} button`).forEach((b) => (b.onclick = () => { go(+b.dataset.p); window.scrollTo({ top: 0, behavior: "smooth" }); }));
}

function readForm() {
  const f = {};
  $$('[data-f^="a."]').forEach((el) => {
    const k = el.dataset.f.split(".")[1];
    f[k] = el.type === "checkbox" ? (el.checked ? "1" : "") : el.value.trim();
  });
  state.a = f;
}

function writeHash() {
  const h = new URLSearchParams({ tab: state.tab });
  for (const [k, v] of Object.entries(state.a)) if (v && !(k === "status" && v === "funded")) h.set(k, v);
  if (state.a.status !== "funded") h.set("status", state.a.status || "all");
  history.replaceState(null, "", "#" + h.toString());
}

function readHash() {
  const h = new URLSearchParams(location.hash.slice(1));
  if (h.get("award")) setTimeout(() => openAward(h.get("award")), 0);
  state.tab = h.get("tab") || "awards";
  for (const [k, v] of h) {
    const el = $(`[data-f="a.${k}"]`);
    if (el) el.value = k === "status" && v === "all" ? "" : v;
  }
}

function show(tab) {
  state.tab = tab;
  $$("nav button").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === tab));
  $$("section[data-tab]").forEach((s) => (s.hidden = s.dataset.tab !== tab));
  if (tab === "awards") runAwards();
  else history.replaceState(null, "", "#tab=" + tab);
  if (tab === "compacts") runCompacts();
  if (tab === "notices") runOpps();
  if (tab === "countries") runCountries();
}

function debounce(fn, ms = 250) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

function wire() {
  $$("nav button").forEach((b) => (b.onclick = () => show(b.dataset.tab)));
  const ra = debounce(() => { state.apage = 0; runAwards(); });
  $$('[data-f^="a."]').forEach((el) => el.addEventListener(el.tagName === "INPUT" ? "input" : "change", ra));
  $("#a-reset").onclick = () => { $$('[data-f^="a."]').forEach((el) => (el.value = el.dataset.default || "")); ra(); };
  $("#a-csv").onclick = () => exportAwards(false);
  $("#a-csv-full").onclick = () => exportAwards(true);
  const ro = debounce(runOpps);
  $("#o-q").addEventListener("input", ro);
  $("#o-status").addEventListener("change", ro);
  $("#sql-run").onclick = runSQL;
  $("#sql").addEventListener("keydown", (e) => { if ((e.metaKey || e.ctrlKey) && e.key === "Enter") runSQL(); });
  $$(".example").forEach((a) => (a.onclick = (e) => { e.preventDefault(); $("#sql").value = a.dataset.sql; runSQL(); }));
  $("#detail-close").onclick = () => $("#detail").close();
  $("#detail").addEventListener("click", (e) => { if (e.target.id === "detail") $("#detail").close(); });
  $$(".dl").forEach((a) => (a.href = DATA + a.dataset.file));
}

wire();
function showNotPublished() {
  const el = $("#status");
  el.className = "status";
  el.hidden = false;
  el.innerHTML = `The first data build is still running — check back soon (build status: ` +
    `<a href="${BUILD_STATUS}" target="_blank" rel="noopener">${BUILD_STATUS}</a>).`;
}

boot().catch((e) => {
  if (e instanceof NotPublished) return showNotPublished();
  console.error(e);
  setStatus("Could not load the database: " + e.message, true);
});
