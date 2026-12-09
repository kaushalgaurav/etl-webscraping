/* Local test portal: a plain-JS stand-in for the nimbli portal screens.
 * It calls the same FastAPI endpoints the portal calls, from the same origin.
 * Screens: Workspace -> Fetch Data -> Fetched Data (Jobs, Quality, Clean)
 *          -> Website search + Save -> Merge Data -> KPIs
 *          -> Dashboard (/dashboards: findings, cards, ApexCharts + Leaflet, Configure)
 *          -> Report (PDFs per place) -> Auto refresh (scheduled runs, reports) -> Assistant (chat).
 * Nothing here is stored on the server except through those endpoints; the
 * survey list and "my fetches" list live in this browser's localStorage. */
"use strict";

/* ---------- small helpers ---------- */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const main = () => $("#main");

function cap(t) { t = String(t ?? ""); return t.charAt(0).toUpperCase() + t.slice(1); }
function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function fmt(v, digits = 2) {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "number") {
    if (Number.isInteger(v)) return v.toLocaleString("en-IN");
    return v.toLocaleString("en-IN", { maximumFractionDigits: digits });
  }
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}
function when(ts) {
  if (!ts) return "—";
  const raw = String(ts);
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(raw) ? raw : raw + "Z");
  if (isNaN(d)) return raw.replace("T", " ").slice(0, 19);
  return d.toLocaleString("sv-SE", { timeZone: "Asia/Kolkata", hour12: false }) + " IST";
}
function jsonBlock(obj) { return `<pre class="json">${esc(JSON.stringify(obj, null, 2))}</pre>`; }
function load(key, fallback) {
  try { const v = localStorage.getItem(key); return v === null ? fallback : JSON.parse(v); } catch { return fallback; }
}
function save(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* private mode */ } }

let toastTimer;
function toast(msg, bad = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (bad ? " bad" : "");
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, bad ? 9000 : 4000);
}

/* ---------- API ---------- */

class ApiError extends Error {
  constructor(status, message, body) { super(message); this.status = status; this.body = body; }
}

function detailText(body) {
  const d = body && body.detail;
  if (!d) return typeof body === "string" ? body : JSON.stringify(body);
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map(e => `${(e.loc || []).slice(1).join(".") || "body"}: ${e.msg}`).join("\n");
  return JSON.stringify(d);
}

async function api(method, path, { query, body } = {}) {
  const url = new URL(path, location.origin);
  for (const [k, v] of Object.entries(query || {})) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) v.forEach(x => url.searchParams.append(k, x));
    else url.searchParams.set(k, v);
  }
  const opts = { method, headers: {} };
  if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
  const res = await fetch(url, opts);
  const text = await res.text();
  let data = text;
  try { data = text ? JSON.parse(text) : null; } catch { /* not JSON */ }
  if (!res.ok) throw new ApiError(res.status, `${res.status}: ${detailText(data)}`, data);
  return data;
}

const DONE = new Set(["succeeded", "failed"]);
let pollToken = 0;  // bumped on every page change so old polls stop
const pageCleanup = [];  // run on every page change (e.g. destroy the Dashboard's charts and maps)

async function pollJob(id, onUpdate, everyMs = 2000) {
  const token = pollToken;
  for (;;) {
    const job = await api("GET", `/jobs/${id}`);
    if (token !== pollToken) return job;
    onUpdate && onUpdate(job);
    if (DONE.has(job.status)) return job;
    await new Promise(r => setTimeout(r, everyMs));
    if (token !== pollToken) return job;
  }
}

function statusBadge(status) {
  const cls = { succeeded: "ok", done: "ok", cleaned: "ok", enabled: "ok", approved: "ok", failed: "bad", interrupted: "bad",
    running: "run", queued: "run", applying: "run", saved: "warn", partial: "warn", pending: "warn" }[status] || "";
  return `<span class="badge ${cls}">${esc(status || "—")}</span>`;
}

function errorBox(e) { return `<div class="notice bad">${esc(e.message || e)}</div>`; }

/* ---------- survey + local records ---------- */

function surveys() { return load("ui.surveys", [{ id: 1, label: "Test survey" }]); }
function currentSurvey() { return Number(load("ui.survey", surveys()[0]?.id ?? 1)); }
function setSurvey(id) { save("ui.survey", Number(id)); renderSurveySelect(); route(); }
function fetchesKey() { return `ui.fetches.${currentSurvey()}`; }
function myFetches() { return load(fetchesKey(), []); }
function addFetch(rec) { const all = myFetches(); all.unshift({ at: new Date().toISOString(), ...rec }); save(fetchesKey(), all.slice(0, 200)); }

function renderSurveySelect() {
  const sel = $("#survey-select");
  const cur = currentSurvey();
  const list = surveys();
  if (!list.some(s => s.id === cur)) list.push({ id: cur, label: "" });
  sel.innerHTML = list.map(s => `<option value="${s.id}" ${s.id === cur ? "selected" : ""}>${s.id}${s.label ? " · " + esc(s.label) : ""}</option>`).join("");
}

/* Census 2011 state codes (from constants/district_crosswalk.tsv). Telangana is part of
 * Andhra Pradesh in Census 2011, so it has no code of its own here. */
const CENSUS_STATES = [[35, "Andaman & Nicobar Islands"], [28, "Andhra Pradesh"], [12, "Arunachal Pradesh"], [18, "Assam"], [10, "Bihar"], [4, "Chandigarh"], [22, "Chhattisgarh"], [26, "Dadra & Nagar Haveli"], [25, "Daman & Diu"], [7, "Delhi"], [30, "Goa"], [24, "Gujarat"], [6, "Haryana"], [2, "Himachal Pradesh"], [1, "Jammu & Kashmir"], [20, "Jharkhand"], [29, "Karnataka"], [32, "Kerala"], [31, "Lakshadweep"], [23, "Madhya Pradesh"], [27, "Maharashtra"], [14, "Manipur"], [17, "Meghalaya"], [15, "Mizoram"], [13, "Nagaland"], [21, "Odisha"], [34, "Pondicherry"], [3, "Punjab"], [8, "Rajasthan"], [11, "Sikkim"], [33, "Tamil Nadu"], [16, "Tripura"], [9, "Uttar Pradesh"], [5, "Uttarakhand"], [19, "West Bengal"]];
function censusStateName(code) { return (CENSUS_STATES.find(([c]) => c === Number(code)) || [])[1] || `state ${code}`; }

/* ---------- reusable widgets ---------- */

function dataTable(rows, columns, { numeric = true } = {}) {
  if (!rows || !rows.length) return `<p class="muted">No rows.</p>`;
  columns = columns || Object.keys(rows[0]);
  const head = columns.map(c => `<th>${esc(c)}</th>`).join("");
  const body = rows.map(r => `<tr>${columns.map(c => {
    const v = r[c];
    return `<td class="${numeric && typeof v === "number" ? "num" : ""}">${esc(fmt(v, 4))}</td>`;
  }).join("")}</tr>`).join("");
  return `<div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

function arrayTable(columns, rows) {  // rows are arrays (scan previews)
  return dataTable(rows.map(r => Object.fromEntries(columns.map((c, i) => [c, r[i]]))), columns);
}

function modal(html) {
  const bg = document.createElement("div");
  bg.className = "modal-bg";
  bg.innerHTML = `<div class="modal">${html}</div>`;
  bg.addEventListener("click", e => { if (e.target === bg || e.target.matches("[data-close]")) bg.remove(); });
  document.body.appendChild(bg);
  return bg;
}

function jobLine(job) {
  const bits = [statusBadge(job.status)];
  if (job.progress) bits.push(esc(job.progress));
  if (job.error) bits.push(`<span class="badge bad">${esc(job.error)}</span>`);
  return bits.join(" ");
}

/* ---------- pages ---------- */

const pages = {};

/* 1. My Workspace */
pages.workspace = async () => {
  const list = surveys();
  main().innerHTML = `
    <h1>My workspace</h1>
    <p class="muted">A survey ties its sources together: official data, website tables and live dashboards are
      merged per survey, and its dashboard, reports and assistant read from that merge.</p>
    <div class="card">
      <h2>Continue with survey ${currentSurvey()}${(list.find(x => x.id === currentSurvey()) || {}).label ? ` <span class="muted">${esc(list.find(x => x.id === currentSurvey()).label)}</span>` : ""}</h2>
      <div class="row">
        <a href="#/scans"><button>Read a website</button></a>
        <a href="#/data"><button>See fetched data</button></a>
        <a href="#/merge"><button>Merge</button></a>
        <a href="#/dashboard"><button class="primary">Open dashboard</button></a>
        <a href="#/assistant"><button>Ask Nima</button></a>
      </div>
    </div>
    <div class="card">
      <h2>Surveys</h2>
      <div class="table-wrap"><table>
        <thead><tr><th>Survey id</th><th>Label</th><th></th></tr></thead>
        <tbody>${list.map(s => `<tr>
          <td>${s.id}</td><td>${esc(s.label)}</td>
          <td><button data-open="${s.id}" class="primary">Open</button>
              <button data-remove="${s.id}" class="danger">Remove from list</button></td></tr>`).join("")}</tbody>
      </table></div>
      <h3>Add a survey</h3>
      <form id="add-survey" class="row">
        <label class="field"><span>Survey id (number)</span><input name="id" type="number" min="1" required></label>
        <label class="field wide"><span>Label</span><input name="label" placeholder="e.g. NFHS + HMIS test"></label>
        <button class="primary">Add</button>
      </form>
      <p class="small muted">Tip: use a fresh survey id for each test so runs don't replace each other's rows. Removing a survey here only hides it from this list; no data is deleted.</p>
    </div>`;
  $("#add-survey").onsubmit = e => {
    e.preventDefault();
    const f = new FormData(e.target);
    const id = Number(f.get("id"));
    const all = surveys().filter(s => s.id !== id);
    all.push({ id, label: String(f.get("label") || "") });
    save("ui.surveys", all.sort((a, b) => a.id - b.id));
    setSurvey(id);
  };
  main().onclick = e => {
    const open = e.target.dataset.open, rm = e.target.dataset.remove;
    if (open) { setSurvey(open); location.hash = "#/data"; }
    if (rm) { save("ui.surveys", surveys().filter(s => s.id !== Number(rm))); renderSurveySelect(); route(); }
  };
};

/* 2. Fetch Data */
const HMIS_F1 = "9~F.1. Performance of Key HMIS Indicators(upto District Level)";
pages.fetch = async (params) => {
  const src = params.get("source") || "census";
  main().innerHTML = `
    <h1>Fetch data</h1>
    <p class="muted">Survey <b>${currentSurvey()}</b>. Same choices as the portal's "Data Dashboard", plus the new Website option.</p>
    <div class="card">
      <div class="row" style="margin-bottom:12px">
        ${["census", "hmis", "website"].map(s => `<label class="check"><input type="radio" name="src" value="${s}" ${s === src ? "checked" : ""}>
          ${{ census: "Census India", hmis: "HMIS", website: "Website (new)" }[s]}</label>`).join("")}
      </div>
      <div id="src-form"></div>
    </div>
    <div id="fetch-out"></div>`;
  $$("input[name=src]").forEach(r => r.onchange = () => { location.hash = `#/fetch?source=${r.value}`; });
  const form = $("#src-form");

  if (src === "census") {
    form.innerHTML = `
      <form id="f" class="grid">
        <label class="field"><span>Url</span><input name="url" value="https://censusindia.gov.in/nada/index.php/api/"></label>
        <label class="field"><span>Type</span><select name="type"><option>api</option><option>csv</option><option>html</option></select></label>
        <label class="field"><span>Level</span><select name="level">
          <option>district</option><option>subdistrict</option><option>village_town</option><option>ward</option></select></label>
        <label class="field"><span>State</span><select name="state"><option value="">All India</option>
          ${CENSUS_STATES.map(([c, n]) => `<option value="${c}">${esc(n)}</option>`).join("")}</select></label>
        <label class="field"><span>Area</span><select name="urbrur"><option value="0">Total</option><option value="1">Rural</option><option value="2">Urban</option></select></label>
        <div class="field"><span>&nbsp;</span><button class="primary">Save &amp; fetch</button></div>
      </form>
      <p class="small muted">All-India districts is about 33 calls, around a minute. Village level for all India takes hours; test with one state.</p>`;
  } else if (src === "hmis") {
    form.innerHTML = `
      <form id="f" class="grid">
        <label class="field"><span>Url</span><input name="url" value="https://hmis.mohfw.gov.in/"></label>
        <label class="field"><span>Batch By</span><select name="batch_by"><option>year</option><option>report_type</option><option>period</option></select></label>
        <label class="field"><span>File Pattern</span><input name="file_pattern" value="ALL.xls"></label>
        <label class="field"><span>Last N years (blank = all)</span><input name="last_years" type="number" value="2"></label>
        <label class="field wide"><span>Report folder</span><input name="report_type" value="${esc(HMIS_F1)}"></label>
        <label class="field wide"><span>Path (optional: one small folder, for a quick test)</span>
          <input name="path" placeholder="Standard Reports/9~F.1. …/2008-2009/MonthUpToDecember/A &amp; N Islands"></label>
        <label class="field"><span>Max files per folder (optional)</span><input name="max_files_per_chunk" type="number"></label>
        <label class="check"><input type="checkbox" name="refresh"> Re-fetch branches already ingested</label>
        <div class="field"><span>&nbsp;</span><button class="primary">Save &amp; fetch</button></div>
      </form>
      <p class="small muted">Without a path this starts a planning job that queues one child job per year (or report/period). Watch them under Jobs.</p>`;
  } else {
    form.innerHTML = `
      <form id="f" class="row">
        <label class="field wide"><span>Web page or file link</span><input name="url" required placeholder="https://…"></label>
        <label class="field"><span>Open in a browser</span><select name="render">
          <option value="auto">auto (only if needed)</option><option value="always">always</option><option value="never">never</option></select></label>
        <button class="primary">Search</button>
      </form>
      <p class="small muted">Search reads the page (obeying robots.txt, 1 request a second) and lists the tables it found. Nothing is saved until you tick tables and press Save.</p>`;
  }

  $("#f").onsubmit = async e => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    const out = $("#fetch-out");
    const btn = $("button.primary", e.target);
    btn.disabled = true;
    try {
      if (src === "website") {
        const job = await api("POST", "/scrape/scan", { body: { url: f.url, render: f.render } });
        const scanId = job.result?.request?.scan_id || job.payload?.scan_id;
        addFetch({ kind: "website", job_id: job.id, scan_id: scanId, params: { url: f.url, render: f.render } });
        location.hash = `#/scan?id=${encodeURIComponent(scanId)}`;
        return;
      }
      const body = { survey_id: currentSurvey(), type: f.type || "api", url: f.url };
      if (src === "census") {
        body.level = f.level;
        if (f.state) body.state = Number(f.state);
        body.urbrur = Number(f.urbrur);
      } else {
        body.batch_by = f.batch_by;
        body.file_pattern = f.file_pattern || undefined;
        body.report_type = f.report_type || undefined;
        body.last_years = f.last_years ? Number(f.last_years) : null;
        if (f.path) body.path = f.path;
        if (f.max_files_per_chunk) body.max_files_per_chunk = Number(f.max_files_per_chunk);
        if (f.refresh) body.refresh = true;
      }
      const job = await api("POST", "/ingest/fetch", { body });
      addFetch({ kind: src, job_id: job.id, params: body });
      toast("Fetch queued. Opening Fetched Data.");
      location.hash = "#/data";
    } catch (err) {
      out.innerHTML = errorBox(err);
    } finally { btn.disabled = false; }
  };
};

/* 3. Fetched Data */
const CLEAN_OPS = [
  ["standardize_columns", "Standardize Columns", true], ["trim_whitespace", "Trim Whitespace", true],
  ["normalize_nulls", "Normalize Nulls", true], ["drop_empty_columns", "Drop Empty Columns", true],
  ["drop_empty_rows", "Drop Empty Rows", true], ["coerce_numeric", "Coerce Numeric", true],
  ["drop_duplicates", "Drop Duplicates", true], ["standardize_case", "Standardize Case", false],
  ["standardize_states", "Standardize States", false],
];

function summaryText(sum) {
  if (!sum || typeof sum !== "object") return esc(fmt(sum));
  return Object.entries(sum).map(([k, v]) => {
    const n = v && typeof v === "object" ? v.rows : v;
    return `<span class="badge">${esc(k)}: ${esc(fmt(n))}</span>`;
  }).join(" ");
}

/* A search's counts in words: "74 tables, 1 page text · 23 worth keeping · read in a browser". */
function scanFound(sum) {
  if (!sum || typeof sum !== "object") return esc(fmt(sum));
  const n = k => Number(sum[k] || 0), plural = (k, one, many) => `${n(k)} ${n(k) === 1 ? one : many}`;
  const found = [["tables", "table", "tables"], ["files", "file", "files"], ["feeds", "data feed", "data feeds"], ["text", "page text", "page texts"]]
    .filter(([k]) => n(k)).map(([k, one, many]) => plural(k, one, many));
  const parts = [found.join(", ") || "nothing readable"];
  if (n("suggested_keep")) parts.push(`<b>${n("suggested_keep")} worth keeping</b>`);
  if (n("blocked")) parts.push(`<span style="color:var(--bad)">${plural("blocked", "blocked", "blocked")}</span>`);
  if (sum.rendered_in_browser) parts.push("read in a browser");
  const known = new Set(["tables", "files", "feeds", "text", "suggested_keep", "blocked", "rendered_in_browser"]);
  const rest = Object.entries(sum).filter(([k]) => !known.has(k)).map(([k, v]) => `<span class="badge">${esc(k)}: ${esc(fmt(v && typeof v === "object" ? v.rows : v))}</span>`);
  return parts.join(" · ") + (rest.length ? " " + rest.join(" ") : "");
}

/* Data quality score before → after a Clean (quality block from the Clean reply or GET …/quality) */
function qualityLine(q) {
  if (!q || (q.before == null && q.after == null)) return '<span class="muted">—</span>';
  const ch = q.change;
  const cls = ch > 0 ? "ok" : ch < 0 ? "bad" : "";
  const sign = ch > 0 ? "+" : "";
  return `<b>${q.before ?? "—"} → ${q.after ?? "—"}</b>${ch != null ? ` <span class="badge ${cls}">${sign}${ch}</span>` : ""}`;
}

function qualityBox(q, title = "Data quality") {
  if (!q) return `<p class="muted small">${esc(title)}: nothing new to clean, the last score stays.</p>`;
  const pct = v => v == null ? "—" : `${fmt(v, 1)}%`;
  const extra = (k, c) => k === "unique" && c.removed ? ` (${fmt(c.removed)} copies removed)` :
    k === "places" && c.unrecognised ? ` (${fmt(c.unrecognised)} not recognised)` : "";
  return `<div class="quality-box"><div><b>${esc(title)}</b> ${qualityLine(q)}
      <span class="muted small">· rows ${fmt(q.rows_before)} → ${fmt(q.rows_after)}${q.cleaned_at ? ` · cleaned ${esc(when(q.cleaned_at))}` : ""}</span></div>
    <table class="quality-checks"><tbody>${Object.entries(q.checks || {}).map(([k, c]) =>
      `<tr><td>${esc(c.label)}</td><td class="num">${pct(c.before)} → ${pct(c.after)}</td><td class="muted small">${c.before == null || c.after == null ? "not counted" : esc(extra(k, c))}</td></tr>`).join("")}</tbody></table></div>`;
}

pages.data = async () => {
  const sid = currentSurvey();
  const recs = myFetches();
  main().innerHTML = `
    <h1>Fetched data</h1>
    <p class="muted">Survey <b>${sid}</b>. <a href="#/merge">Merge Data</a> · <a href="#/dashboard">Dashboard</a> · <a href="#/fetch">Fetch Data</a></p>
    <div class="card"><h2>Extractions <span class="muted small">(started from this browser)</span></h2><div id="ext">${recs.length ? "Loading…" : '<p class="muted">Nothing fetched from this browser yet for this survey. Use Fetch Data, or see every job under Jobs.</p>'}</div></div>
    <div class="card"><h2>Census and HMIS data <span class="muted small">(raw → clean → master)</span></h2><div id="wh">Loading…</div></div>
    <div class="card"><h2>Website tables</h2><div id="web">Loading…</div></div>`;

  // Extractions (live status)
  if (recs.length) {
    const jobs = await Promise.all(recs.map(r => api("GET", `/jobs/${r.job_id}`).catch(e => ({ status: "unknown", error: e.message }))));
    $("#ext").innerHTML = `<div class="table-wrap"><table>
      <thead><tr><th>Source</th><th>Parameters</th><th>Extraction</th><th>Started</th><th>Actions</th></tr></thead>
      <tbody>${recs.map((r, i) => {
        const p = r.params || {};
        const what = r.kind === "website" ? p.url : r.kind === "census" ? `level ${p.level}${p.state ? ", " + censusStateName(p.state) : ", all India"}` :
          (p.path ? p.path : `${p.batch_by || "year"} · ${p.file_pattern || "all files"} · last ${p.last_years ?? "all"} yrs`);
        const acts = [`<a href="#/jobs?id=${esc(r.job_id)}">Jobs</a>`];
        if (r.kind === "website") acts.push(`<a href="#/scan?id=${esc(r.scan_id)}">Search results</a>`);
        else acts.push(`<a href="#/quality?c=${r.kind}&job_id=${esc(r.job_id)}">Quality</a>`);
        return `<tr><td>${esc({ census: "Census India", hmis: "HMIS", website: "Website" }[r.kind])}</td>
          <td class="wrap">${esc(what)}</td><td class="wrap">${jobLine(jobs[i])}</td><td>${when(r.at)}</td><td>${acts.join(" · ")}</td></tr>`;
      }).join("")}</tbody></table></div>
      <p class="small"><button class="link" id="forget">Clear this list</button> <span class="muted">(only forgets it here; the data stays)</span></p>`;
    $("#forget").onclick = () => { save(fetchesKey(), []); route(); };
  }

  // Census / HMIS warehouse
  const wh = await Promise.all(["census", "hmis"].map(c => api("GET", `/warehouse/${c}`, { query: { survey_id: sid } }).catch(e => ({ __error: e.message }))));
  const scores = await Promise.all(["census", "hmis"].map(c => api("GET", `/warehouse/${c}/quality`, { query: { survey_id: sid } }).catch(() => null)));
  $("#wh").innerHTML = `<div class="table-wrap"><table>
    <thead><tr><th>Source</th><th>Rows per layer</th><th>Data quality (last Clean)</th><th>Actions</th></tr></thead>
    <tbody>${["census", "hmis"].map((c, i) => `<tr><td>${c === "census" ? "Census India" : "HMIS"}</td>
      <td class="wrap">${wh[i].__error ? `<span class="badge bad">${esc(wh[i].__error)}</span>` : summaryText(wh[i])}</td>
      <td>${scores[i] && scores[i].latest ? `${qualityLine(scores[i].latest)} <span class="muted small">${esc(when(scores[i].latest.cleaned_at))}</span> <button class="link" data-qdetails="${c}">details</button>` : '<span class="muted">not scored yet</span>'}</td>
      <td><a href="#/quality?c=${c}">Quality</a> ·
        <button class="link" data-clean="${c}">Clean…</button> ·
        <button class="link" data-master="${c}">Build master</button> ·
        <button class="link" data-rebuild="${c}">Rebuild (clean + master)</button></td></tr>`).join("")}</tbody></table></div>
    <div id="wh-out"></div>`;

  $("#wh").onclick = async e => {
    const qd = e.target.dataset.qdetails;
    if (qd) {
      const s = scores[["census", "hmis"].indexOf(qd)];
      modal(`<h2>${qd === "census" ? "Census India" : "HMIS"}: data quality</h2>${qualityBox(s.latest, "Last Clean")}
        ${s.history.length > 1 ? `<h3>Earlier Cleans</h3>${s.history.slice(1).map(h => qualityBox(h, "Clean")).join("")}` : ""}
        <button data-close>Close</button>`);
      return;
    }
    const c = e.target.dataset.clean || e.target.dataset.master || e.target.dataset.rebuild;
    if (!c) return;
    const out = $("#wh-out");
    if (e.target.dataset.clean) return openCleanModal(c);
    const step = e.target.dataset.master ? "master" : "rebuild";
    out.innerHTML = `<div class="notice info">Running ${step} for ${c}…</div>`;
    try {
      const r = await api("POST", `/warehouse/${c}/${step}`, { query: { survey_id: sid } });
      out.innerHTML = `<div class="notice ok">${esc(c)} ${step} done.</div>${r.clean && r.clean.quality ? qualityBox(r.clean.quality) : ""}<details><summary>Reply</summary>${jsonBlock(r)}</details>`;
      toast(`${c} ${step} done`);
    } catch (err) { out.innerHTML = errorBox(err); }
  };

  // Website tables
  await renderWebTables($("#web"), sid);
};

function openCleanModal(connector) {
  const m = modal(`
    <h2>Clean ${connector === "census" ? "Census India" : "HMIS"} · survey ${currentSurvey()}</h2>
    <p class="muted small">Rebuilds the clean table from raw with these steps, in order. Then build master to use it in a merge.</p>
    <form id="clean-f">${CLEAN_OPS.map(([k, label, on]) => `<div><label class="check"><input type="checkbox" name="${k}" ${on ? "checked" : ""}> ${label}</label></div>`).join("")}
      <div class="row" style="margin-top:12px"><button class="primary">Clean</button><button type="button" data-close>Cancel</button></div>
      <div id="clean-out"></div></form>`);
  $("#clean-f", m).onsubmit = async e => {
    e.preventDefault();
    const ops = CLEAN_OPS.map(o => o[0]).filter(k => e.target.elements[k].checked);
    $("#clean-out", m).innerHTML = `<div class="notice info">Cleaning…</div>`;
    try {
      const r = await api("POST", `/warehouse/${connector}/clean`, { query: { survey_id: currentSurvey() }, body: { operations: ops } });
      $("#clean-out", m).innerHTML = `<div class="notice ok">Clean done.</div>${qualityBox(r.quality)}<details><summary>Reply</summary>${jsonBlock(r)}</details>`;
    } catch (err) { $("#clean-out", m).innerHTML = errorBox(err); }
  };
}

async function webTables(sid) {
  const r = await api("GET", "/warehouse/web/tables", { query: { survey_id: sid } });
  return Array.isArray(r) ? r : (r.tables || []);
}

async function renderWebTables(box, sid) {
  let tables;
  try { tables = await webTables(sid); } catch (e) { box.innerHTML = errorBox(e); return; }
  if (!tables.length) {
    box.innerHTML = `<p class="muted">No Website tables saved for this survey yet. Start one from <a href="#/fetch?source=website">Fetch Data → Website</a>.</p>`;
    return;
  }
  box.innerHTML = `<div class="table-wrap"><table>
    <thead><tr><th>Name</th><th>Page</th><th>Year · or latest copy (live)</th><th>State · or level (live)</th><th>Values</th><th>Status</th><th>Places matched</th><th>Data quality</th><th>Ready to merge</th><th>Actions</th></tr></thead>
    <tbody>${tables.map(t => {
      const ms = t.match_summary || {};
      const matched = ms.total ? `${fmt(ms.matched)} of ${fmt(ms.total)}` : "—";
      return `<tr>
        <td>${esc(t.name)}</td>
        <td class="wrap"><a href="${esc(t.page_url)}" target="_blank" rel="noopener">${esc((t.page_url || "").slice(0, 60))}</a></td>
        <td>${t.kind === "feed" ? `latest copy ${esc(when(t.latest_as_of))}` : esc(t.year || (t.year_column ? `column “${t.year_column}”` : "—"))}</td>
        <td>${t.kind === "feed" ? esc((t.levels || []).join(" + ") || "—") : esc(t.state_name || (t.state_column ? `column “${t.state_column}”` : "—"))}</td>
        <td class="num">${fmt(t.values)}</td>
        <td>${statusBadge(t.status)}</td>
        <td>${matched} ${ms.total ? `<button class="link" data-details="${esc(t.web_table_id)}">details</button>` : ""}</td>
        <td>${t.quality ? `${qualityLine(t.quality)} <button class="link" data-qdetails="${esc(t.web_table_id)}">details</button>` : '<span class="muted">—</span>'}</td>
        <td>${t.mergeable ? '<span class="badge ok">yes</span>' : `<span class="badge warn">${esc(t.reason || "no")}</span>`}</td>
        <td><button class="link" data-rename="${esc(t.web_table_id)}">Rename</button> ·
            <button class="link" data-wclean="${esc(t.web_table_id)}">Clean</button> ·
            <a href="#/quality?c=web&table=${esc(t.web_table_id)}">Quality</a></td></tr>`;
    }).join("")}</tbody></table></div>
    <div class="row" style="margin-top:8px"><button data-wclean-all="1">Clean + master all Website tables</button>
      ${tables.some(t => t.kind === "feed") ? '<button data-state-values="1">State values (live feeds)</button>' : ""}</div>
    <div id="web-out"></div>`;

  box.onclick = async e => {
    const out = $("#web-out", box);
    if (e.target.dataset.stateValues) {
      try {
        const r = await api("GET", "/warehouse/web/state-values", { query: { survey_id: sid } });
        out.innerHTML = `<h3>State values · the sources' own state figures (latest per year)</h3>` +
          dataTable(r.values.map(v => ({ table: v.table, figure: v.indicator, kind: v.kind, state: v.state_name,
                                        year: v.year, value: v.value, as_of: when(v.as_of) })));
      } catch (err) { out.innerHTML = errorBox(err); }
      return;
    }
    const ren = e.target.dataset.rename;
    if (ren) { renameTable(tables.find(x => x.web_table_id === ren), () => renderWebTables(box, sid)); return; }
    const qd = e.target.dataset.qdetails;
    if (qd) {
      const t = tables.find(x => x.web_table_id === qd);
      modal(`<h2>${esc(t.name)}: data quality</h2>${qualityBox(t.quality, "Last Clean")}<button data-close>Close</button>`);
      return;
    }
    const det = e.target.dataset.details;
    if (det) {
      const t = tables.find(x => x.web_table_id === det);
      modal(`<h2>${esc(t.name)}: district matching</h2>${jsonBlock(t.match_summary)}<button data-close>Close</button>`);
      return;
    }
    const one = e.target.dataset.wclean;
    const all = e.target.dataset.wcleanAll;
    if (!one && !all) return;
    out.innerHTML = `<div class="notice info">Cleaning, then building master…</div>`;
    try {
      const q = { survey_id: sid, table: one || undefined };
      const c = await api("POST", "/warehouse/web/clean", { query: q });
      const m = await api("POST", "/warehouse/web/master", { query: q });
      toast("Website clean + master done");
      await renderWebTables(box, sid);
      $("#web-out", box).innerHTML = `<div class="notice ok">Clean: ${fmt(c.rows)} rows. Master: ${fmt(m.rows)} values.</div>
        ${(c.tables || []).map(t => qualityBox(t.quality, `${t.name}: data quality`)).join("")}
        <details><summary>Replies</summary>${jsonBlock({ clean: c, master: m })}</details>`;
    } catch (err) { out.innerHTML = errorBox(err); }
  };
}

function renameTable(t, done) {
  const kinds = ["count", "rate", "unknown"];
  const figures = t.kind === "feed" ? Object.entries(t.indicators || {}) : [];
  const box = modal(`<h2>Rename “${esc(t.name)}”</h2>
    <form id="rename-f">
      <label class="field"><span>Table name</span><input name="name" value="${esc(t.name)}" required></label>
      ${figures.length ? `<div class="field" style="margin-top:8px"><span>Figures (name as it should appear · kind: only counts are added up)</span>
        ${figures.map(([field, m]) => `<div class="row fig-row" data-field="${esc(field)}">
          <input class="fig-name" value="${esc(m.name || field)}" style="min-width:260px">
          <select class="fig-kind">${kinds.map(k => `<option ${k === m.kind ? "selected" : ""}>${k}</option>`).join("")}</select>
          <span class="small muted">field “${esc(field)}”</span></div>`).join("")}</div>` : ""}
      <p class="small muted">The saved values are renamed too. Merge again afterwards so the dashboard columns use the new names.</p>
      <div class="row"><button type="submit">Save names</button><button type="button" data-close>Cancel</button></div>
      <div id="rename-out"></div>
    </form>`);
  const form = $("#rename-f", box);
  form.onsubmit = async e => {
    e.preventDefault();
    const indicators = {};
    form.querySelectorAll(".fig-row").forEach(row => {
      indicators[row.dataset.field] = { name: row.querySelector(".fig-name").value, kind: row.querySelector(".fig-kind").value };
    });
    try {
      const r = await api("PATCH", `/warehouse/web/tables/${t.web_table_id}`,
        { body: { name: form.name.value, indicators: figures.length ? indicators : undefined } });
      toast(r.note);
      box.remove();
      done();
    } catch (err) { $("#rename-out", form).innerHTML = errorBox(err); }
  };
}

/* Quality: rows of one layer, a page at a time */
pages.quality = async (params) => {
  const c = params.get("c") || "census";
  const layer = params.get("layer") || (c === "merge" ? "merged" : "raw");
  const per = Number(params.get("per") || 50);
  const page = Number(params.get("page") || 1);
  const jobId = params.get("job_id") || "";
  const table = params.get("table") || "";
  const filters = params.get("filters") || "";
  const sid = currentSurvey();
  const layers = c === "merge" ? [["merged", "Merged data"], ["clean", "Re-cleaned"]] : [["raw", "Raw Data"], ["clean", "Clean Data"], ["master", "Master Data"]];
  const link = (over) => {
    const p = new URLSearchParams({ c, layer, per, page, job_id: jobId, table, filters, ...over });
    for (const [k, v] of [...p]) if (!v) p.delete(k);
    return `#/quality?${p}`;
  };
  const title = { census: "Census India", hmis: "HMIS", web: "Website", merge: "Merged data" }[c];
  main().innerHTML = `
    <h1>Quality · ${esc(title)}</h1>
    <p class="muted">Survey <b>${sid}</b>${jobId ? ` · only rows from job <code>${esc(jobId)}</code> <a href="${link({ job_id: "", page: 1 })}">(show all)</a>` : ""}
      ${table ? ` · Website table <code>${esc(table)}</code>` : ""}</p>
    <div class="tabs">${layers.map(([k, label]) => `<button class="${k === layer ? "active" : ""}" data-href="${link({ layer: k, page: 1 })}">${label}</button>`).join("")}</div>
    <form id="qf" class="row" style="margin-bottom:10px">
      <label class="field"><span>Rows per page</span><select name="per">${[25, 50, 100, 250].map(n => `<option ${n === per ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      <label class="field wide"><span>Filters (column=value, separated by &amp;)</span><input name="filters" value="${esc(filters)}" placeholder="state_name=Bihar&level=district"></label>
      <button>Apply</button>
    </form>
    <div id="q-out">Loading…</div>`;
  $$("[data-href]").forEach(b => b.onclick = () => { location.hash = b.dataset.href; });
  $("#qf").onsubmit = e => { e.preventDefault(); const f = new FormData(e.target); location.hash = link({ per: f.get("per"), filters: f.get("filters"), page: 1 }); };

  const query = { survey_id: sid, limit: per, offset: (page - 1) * per };
  for (const pair of filters.split("&")) { const [k, v] = pair.split("="); if (k && v !== undefined) query[k.trim()] = v.trim(); }
  let path;
  if (c === "merge") path = layer === "clean" ? "/datasets/merge/clean" : "/datasets/merge";
  else {
    path = `/warehouse/${c}/rows`;
    query.layer = `${c}_${layer}`;
    if (jobId) query.job_id = jobId;
  }
  try {
    const r = await api("GET", path, { query });
    const rows = r.rows || (Array.isArray(r) ? r : []);
    const total = r.total ?? rows.length;
    const cols = r.columns || (rows[0] ? Object.keys(rows[0]) : []);
    const from = total ? (page - 1) * per + 1 : 0;
    const to = Math.min(page * per, total ?? 0);
    const pages = total ? Math.ceil(total / per) : 1;
    $("#q-out").innerHTML = `
      <p><b>${esc(r.layer || query.layer || path)}</b> · Showing ${fmt(from)}–${fmt(to)} of ${fmt(total)} rows · ${fmt(cols.length)} columns</p>
      ${table && c === "web" ? '<p class="small muted">Showing every Website table of this survey; add a filter above to narrow it to one table.</p>' : ""}
      ${dataTable(rows, cols)}
      <div class="row" style="margin-top:8px">
        <button ${page <= 1 ? "disabled" : ""} data-href="${link({ page: page - 1 })}">‹ Previous</button>
        <span>Page ${page} of ${fmt(pages)}</span>
        <button ${page >= pages ? "disabled" : ""} data-href="${link({ page: page + 1 })}">Next ›</button>
      </div>`;
    $$("#q-out [data-href]").forEach(b => b.onclick = () => { location.hash = b.dataset.href; });
  } catch (err) { $("#q-out").innerHTML = errorBox(err); }
};

/* Jobs */
function childIds(job) {
  const res = job.result || {};
  for (const k of ["child_jobs", "children", "child_job_ids", "jobs", "queued_jobs"]) {
    const v = res[k];
    if (Array.isArray(v) && v.length) return v.map(x => (typeof x === "string" ? x : x.id || x.job_id)).filter(Boolean);
  }
  return [];
}

pages.jobs = async (params) => {
  const id = params.get("id");
  if (id) return jobDetail(id);
  const status = params.get("status") || "";
  main().innerHTML = `
    <h1>Jobs</h1>
    <div class="row" style="margin-bottom:10px">
      <label class="field"><span>Show</span><select id="js">${["", "queued", "running", "succeeded", "failed"].map(s => `<option value="${s}" ${s === status ? "selected" : ""}>${s || "all"}</option>`).join("")}</select></label>
      <button id="jr">Refresh</button></div>
    <div id="jl">Loading…</div>`;
  $("#js").onchange = e => { location.hash = `#/jobs${e.target.value ? "?status=" + e.target.value : ""}`; };
  $("#jr").onclick = () => route();
  try {
    const jobs = await api("GET", "/jobs", { query: { status, limit: 100 } });
    $("#jl").innerHTML = `<div class="table-wrap"><table>
      <thead><tr><th>Job</th><th>Type</th><th>Status</th><th>Progress</th><th>Dataset</th><th>Created</th><th>Finished</th></tr></thead>
      <tbody>${jobs.map(j => `<tr><td><a href="#/jobs?id=${esc(j.id)}">${esc(j.id)}</a></td><td>${esc(j.job_type)}</td>
        <td>${statusBadge(j.status)}</td><td class="wrap">${esc(j.progress || j.error || "")}</td><td>${esc(j.dataset_id || "")}</td>
        <td>${when(j.created_at)}</td><td>${when(j.finished_at)}</td></tr>`).join("")}</tbody></table></div>`;
  } catch (err) { $("#jl").innerHTML = errorBox(err); }
};

async function jobDetail(id) {
  main().innerHTML = `<h1>Job <code>${esc(id)}</code></h1><p><a href="#/jobs">← all jobs</a></p><div id="jd">Loading…</div>`;
  const draw = async (job) => {
    const kids = childIds(job);
    let kidJobs = [];
    if (kids.length) kidJobs = await Promise.all(kids.map(k => api("GET", `/jobs/${k}`).catch(() => ({ id: k, status: "unknown" }))));
    const counts = { queued: 0, running: 0, succeeded: 0, failed: 0 };
    kidJobs.forEach(k => { if (k.status in counts) counts[k.status]++; });
    const pct = kidJobs.length ? Math.round(100 * (counts.succeeded + counts.failed) / kidJobs.length) : (DONE.has(job.status) ? 100 : 0);
    $("#jd").innerHTML = `
      <div class="card">
        <p>${jobLine(job)}</p>
        <p class="small muted">Type ${esc(job.job_type)} · created ${when(job.created_at)} · started ${when(job.started_at)} · finished ${when(job.finished_at)}
          ${job.dataset_id ? ` · dataset <code>${esc(job.dataset_id)}</code>` : ""}</p>
        ${kidJobs.length ? `<p>Total ${kidJobs.length} · Queued ${counts.queued} · Running ${counts.running} · Succeeded ${counts.succeeded} · Failed ${counts.failed}</p>` : ""}
        <div class="progress"><div style="width:${pct}%"></div></div>
        ${["hmis", "census"].includes(job.job_type) || /fetch|hmis|census/.test(job.job_type || "") ? `<p><a href="#/quality?c=${/hmis/.test(JSON.stringify(job.result || job.payload || "")) ? "hmis" : "census"}&job_id=${esc(job.id)}">Quality (rows from this job)</a></p>` : ""}
      </div>
      ${kidJobs.length ? `<div class="card"><h2>Child jobs</h2><div class="table-wrap"><table>
        <thead><tr><th>#</th><th>Job</th><th>Status</th><th>Progress</th><th>Dataset</th><th>Started</th><th>Finished</th></tr></thead>
        <tbody>${kidJobs.map((k, i) => `<tr><td>${i + 1}</td><td><a href="#/jobs?id=${esc(k.id)}">${esc(k.id)}</a></td><td>${statusBadge(k.status)}</td>
          <td class="wrap">${esc(k.progress || k.error || "")}</td><td>${esc(k.dataset_id || "")}</td><td>${when(k.started_at)}</td><td>${when(k.finished_at)}</td></tr>`).join("")}</tbody>
        </table></div></div>` : ""}
      <details><summary>Full job reply</summary>${jsonBlock(job)}</details>`;
  };
  try {
    await pollJob(id, job => { draw(job); }, 3000);
  } catch (err) { $("#jd").innerHTML = errorBox(err); }
}

/* Website searches */
pages.scans = async () => {
  main().innerHTML = `
    <h1>Website searches</h1>
    <p class="muted">Recent searches. Unsaved searches expire on their own. <a href="#/fetch?source=website">New search</a></p>
    <div id="sl">Loading…</div>`;
  try {
    const list = await api("GET", "/scrape/scans", { query: { limit: 50 } });
    $("#sl").innerHTML = `<div class="table-wrap"><table>
      <thead><tr><th>Page</th><th>Status</th><th>Found</th><th>Started</th><th>Expires</th><th></th></tr></thead>
      <tbody>${list.map(s => `<tr><td class="wrap">${esc(s.url)}</td><td>${statusBadge(s.status)}</td>
        <td class="wrap small">${scanFound(s.summary)}</td><td>${when(s.created_at)}</td><td>${when(s.expires_at)}</td>
        <td><a href="#/scan?id=${esc(s.scan_id)}">Open</a></td></tr>`).join("")}</tbody></table></div>`;
  } catch (err) { $("#sl").innerHTML = errorBox(err); }
};

const STATES = ["Andaman & Nicobar Islands", "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chandigarh", "Chhattisgarh",
  "Dadra & Nagar Haveli", "Daman & Diu", "Delhi", "Goa", "Gujarat", "Haryana", "Himachal Pradesh", "Jammu & Kashmir", "Jharkhand",
  "Karnataka", "Kerala", "Lakshadweep", "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya", "Mizoram", "Nagaland", "Odisha",
  "Puducherry", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana", "Tripura", "Uttar Pradesh", "Uttarakhand", "West Bengal"];

pages.scan = async (params) => {
  const id = params.get("id");
  main().innerHTML = `<h1>Search results</h1><p><a href="#/scans">← all searches</a></p><div id="sc">Loading…</div>`;
  let m;
  try { m = await api("GET", `/scrape/scans/${encodeURIComponent(id)}`); } catch (err) { $("#sc").innerHTML = errorBox(err); return; }
  if (m.job_id && !["done", "failed", "imported", "saved", "expired"].includes(m.status)) {
    const job = await api("GET", `/jobs/${m.job_id}`).catch(() => null);
    if (job && !DONE.has(job.status)) {
      $("#sc").innerHTML = `<div class="card"><p>Searching <b>${esc(m.url)}</b>…</p><p id="sp">${jobLine(job)}</p><div class="progress"><div style="width:30%"></div></div></div>`;
      const fin = await pollJob(m.job_id, j => { const p = $("#sp"); if (p) p.innerHTML = jobLine(j); });
      if (!fin || !$("#sp")) return;
      m = await api("GET", `/scrape/scans/${encodeURIComponent(id)}`);
    }
  }
  drawScan(m);
};

function drawScan(m) {
  const tables = m.tables || [];
  const isLive = t => !!(t.signals || {}).live;
  const liveCount = tables.filter(isLive).length;
  const hasLive = liveCount > 0;
  const ordered = hasLive ? [...tables.filter(isLive), ...tables.filter(t => !isLive(t) && t.kind !== "feed"),
                             ...tables.filter(t => !isLive(t) && t.kind === "feed")] : tables;
  const firstQuiet = ordered.find(t => hasLive && !isLive(t) && t.kind === "feed");
  $("#sc").innerHTML = `
    <div class="card">
      <p><b>${esc(m.final_url || m.url)}</b> ${statusBadge(m.status)}
        ${m.rendered_in_browser ? '<span class="badge run">opened in a browser</span>' : ""}</p>
      <p class="small muted">Started ${when(m.created_at)} · finished ${when(m.finished_at)} · expires ${when(m.expires_at)}</p>
      ${m.error ? `<div class="notice bad">${esc(m.error)}</div>` : ""}
      ${(m.blocked || []).map(b => `<div class="notice warn"><b>${esc(b.code)}</b>: ${esc(b.message)} <span class="small">(${esc(b.what)})</span>${b.suggestion ? `<br><span class="small">${esc(b.suggestion)}</span>` : ""}</div>`).join("")}
    </div>
    <div class="card">
      <h2>Tables found (${tables.length})</h2>
      ${tables.length ? "" : '<p class="muted">No tables found.</p>'}
      ${hasLive ? `<p class="small muted">${liveCount} live feed(s) found on this page. Feeds with no places in them
        (monthly trends, filter lists) are listed under "Other data feeds" and not ticked.</p>` : ""}
      ${ordered.map(t => {
        const j = (t.signals || {}).joinable || {};
        const quiet = hasLive && !(t.signals || {}).live && t.kind === "feed";
        const sug = t.suggested === "keep" ? "ok" : t.suggested === "skip" ? "bad" : "";
        return `<div class="save-item">
          ${quiet && t === firstQuiet ? '<h3>Other data feeds (no places found)</h3>' : ""}
          <label class="check"><input type="checkbox" class="pick" value="${esc(t.finding_id)}" ${t.suggested === "keep" && !t.imported_dataset_id && !quiet ? "checked" : ""} ${t.imported_dataset_id ? "disabled" : ""}>
            <b>${esc(t.title || t.default_name)}</b></label>
          <span class="badge ${sug}">suggested: ${esc(t.suggested || "—")}</span>
          ${t.imported_dataset_id ? '<span class="badge ok">already saved</span>' : ""}
          ${liveLine(t)}
          <span class="small muted">${fmt(t.rows)} rows × ${fmt(t.columns)} columns${!(t.signals || {}).live && j.total ? ` · ${fmt(j.matched)} of ${fmt(j.total)} places match a district (column “${esc(j.place_column)}”)` : ""}</span>
          <details><summary>Preview</summary>${t.preview && t.column_names ? arrayTable(t.column_names, t.preview.slice(0, 8)) : "<p class='muted'>No preview.</p>"}
            <p><button class="link" data-rows="${esc(t.finding_id)}">See all rows</button> ·
               <a href="/scrape/scans/${esc(m.scan_id)}/findings/${esc(t.finding_id)}/download">Download CSV</a></p></details>
        </div>`;
      }).join("")}
      ${tables.length ? `<div class="row"><button class="primary" id="to-save">Save ticked tables…</button></div>` : ""}
      <div id="save-box"></div>
    </div>
    ${(m.files || []).length ? `<div class="card"><h2>Files (${m.files.length})</h2>${dataTable(m.files.map(f => ({ name: f.name, type: f.content_type, bytes: f.bytes, read_as: f.extracted, flags: (f.flags || []).join(", "), url: f.url })))}</div>` : ""}
    ${(m.text || []).length ? `<div class="card"><h2>Text (${m.text.length})</h2>${m.text.map(t => `<details><summary>${esc(t.title)} (${fmt(t.characters)} characters)</summary><p class="small">${esc(t.snippet)}</p></details>`).join("")}</div>` : ""}
    <details><summary>Full search reply</summary>${jsonBlock(m)}</details>`;

  $("#sc").onclick = async e => {
    const fid = e.target.dataset.rows;
    if (fid) {
      const r = await api("GET", `/scrape/scans/${m.scan_id}/findings/${fid}/rows`, { query: { limit: 200 } }).catch(err => ({ __e: err }));
      modal(r.__e ? errorBox(r.__e) : `<h2>${fmt(r.total)} rows</h2>${dataTable(r.rows, r.columns)}<p class="small muted">First 200 shown.</p><button data-close>Close</button>`);
    }
    if (e.target.id === "to-save") {
      const picked = $$(".pick:checked").map(x => tables.find(t => t.finding_id === x.value));
      if (!picked.length) return toast("Tick at least one table first.", true);
      drawSaveForm(m, picked);
    }
  };
}

function liveLine(t) {
  const live = (t.signals || {}).live;
  if (!live) return "";
  return `<span class="badge ok">live feed</span> ${live.suggested_name ? `<b>${esc(live.suggested_name)}</b> · ` : ""}<span class="small">${esc(live.summary)}</span>
    ${live.code_list ? '<span class="badge warn">looks like a list of place codes (the page’s drop-down), not figures</span>' : ""}
    ${live.replay === "browser" ? '<span class="badge warn">read through the browser</span>' : ""}
    ${live.needs_token ? '<span class="badge">uses the page’s public token</span>' : ""}<br>`;
}

function nameSource(label) {
  if (!label) return '<span class="badge">no name found on the page — type one</span>';
  if (label.how === "page") return `<span class="badge ok" title="The figure's total matches this number on the page">from the page · ${esc(label.evidence || "")}</span>`;
  return '<span class="badge warn" title="Picked by the assistant from the page’s chart titles">assistant’s guess — check</span>';
}

function liveSaveItem(t, live, i) {
  const kinds = ["count", "rate", "unknown"];
  return `<div class="save-item" data-i="${i}" data-live="1">
    <b>${esc(live.name || t.title)}</b> <span class="badge ok">live feed</span>
    <p class="small">${esc(live.summary)}. Place, level and date come from the feed itself — nothing to choose.
      Each refresh adds a dated snapshot.</p>
    <label class="field"><span>Name</span><input name="name" value="${esc(live.suggested_name || live.name || t.default_name)}"></label>
    <div class="field" style="margin-top:8px"><span>Figures (rename them as they should appear; only counts are ever added up)</span>
      ${Object.entries(live.indicators || {}).map(([field, kind]) => `<div class="row ind-row" data-field="${esc(field)}">
        <label class="check"><input type="checkbox" class="ind-keep" checked> keep</label>
        <input class="ind-name" value="${esc(((live.labels || {})[field] || {}).name || field)}" style="min-width:240px">
        ${nameSource((live.labels || {})[field])}
        <select class="ind-kind">${kinds.map(k => `<option ${k === kind ? "selected" : ""}>${k}</option>`).join("")}</select>
        <span class="small muted">field “${esc(field)}” · e.g. ${(live.sample || []).map(x => `${esc(x.place)} ${fmt((x.values || {})[field])}`).join(" · ") || "—"}</span></div>`).join("")}
    </div>
    ${(live.dropped || []).length ? `<p class="small muted">Not recognised as a place, left out: ${(live.dropped || []).slice(0, 8).map(esc).join(", ")}</p>` : ""}
  </div>`;
}

async function drawSaveForm(m, picked) {
  const years = await api("GET", "/warehouse/web/years").catch(() => []);
  const yearList = Array.isArray(years) ? years : (years.years || []);
  const box = $("#save-box");
  const opt = (cols, sel, blank) => `${blank ? `<option value="">${blank}</option>` : ""}${cols.map(c => `<option ${c === sel ? "selected" : ""}>${esc(c)}</option>`).join("")}`;
  box.innerHTML = `
    <h2 style="margin-top:16px">Save to survey ${currentSurvey()}</h2>
    ${picked.every(t => ((t.signals || {}).live || {}).level) ? "" : `<p class="small muted">For each table: which column holds the district, where the state and year come from, and which columns to keep.
      For a "long" table (one row per district per indicator), pick the indicator column.</p>`}
    <form id="save-f">${picked.map((t, i) => {
      const live = (t.signals || {}).live;
      if (live && live.level) return liveSaveItem(t, live, i);
      const j = (t.signals || {}).joinable || {};
      const cols = t.column_names || [];
      return `<div class="save-item" data-i="${i}">
        <b>${esc(t.title || t.default_name)}</b>
        <div class="grid" style="margin-top:8px">
          <label class="field"><span>Name</span><input name="name" value="${esc(t.default_name || t.title)}"></label>
          <label class="field"><span>District column</span><select name="place_column">${opt(cols, j.place_column, "— choose —")}</select></label>
          <div class="field"><span>State</span>
            <label class="check"><input type="radio" name="state_mode_${i}" value="column" ${j.state_column ? "checked" : ""}> from a column</label>
            <select name="state_column">${opt(cols, j.state_column, "— column —")}</select>
            <label class="check"><input type="radio" name="state_mode_${i}" value="name" ${j.state_column ? "" : "checked"}> one state for all rows</label>
            <select name="state_name">${opt(STATES, "", "— state —")}</select></div>
          <div class="field"><span>Year</span>
            <label class="check"><input type="radio" name="year_mode_${i}" value="year" checked> one year for all rows</label>
            <select name="year">${opt(yearList, "", "— year —")}</select>
            <label class="check"><input type="radio" name="year_mode_${i}" value="column"> from a column</label>
            <select name="year_column">${opt(cols, "", "— column —")}</select></div>
          <label class="field"><span>Indicator column (long tables only)</span><select name="indicator_column">${opt(cols, "", "— none —")}</select></label>
        </div>
        <div class="field" style="margin-top:8px"><span>Columns to keep (values). Leave all unticked to keep every other column.</span>
          <div class="cols-pick">${cols.map(c => `<label class="check"><input type="checkbox" name="col" value="${esc(c)}"> ${esc(c)}</label>`).join("")}</div></div>
      </div>`;
    }).join("")}
      <div class="row"><button class="primary" id="save-btn">Save</button></div>
      <div id="save-out"></div></form>`;

  $("#save-f").onsubmit = async e => {
    e.preventDefault();
    const items = picked.map((t, i) => {
      const el = $(`.save-item[data-i="${i}"]`, box);
      const v = n => $(`[name="${n}"]`, el).value;
      if (el.dataset.live === "1") {
        const indicators = {};
        el.querySelectorAll(".ind-row").forEach(row => {
          indicators[row.dataset.field] = { keep: row.querySelector(".ind-keep").checked,
            name: row.querySelector(".ind-name").value.trim() || row.dataset.field,
            kind: row.querySelector(".ind-kind").value };
        });
        return { finding_id: t.finding_id, name: v("name") || undefined, indicators };
      }
      const item = { finding_id: t.finding_id, name: v("name") || undefined, place_column: v("place_column") || undefined };
      const sm = $(`input[name="state_mode_${i}"]:checked`, el).value;
      if (sm === "column") item.state_column = v("state_column") || undefined; else item.state_name = v("state_name") || undefined;
      const ym = $(`input[name="year_mode_${i}"]:checked`, el).value;
      if (ym === "column") item.year_column = v("year_column") || undefined; else item.year = v("year") || undefined;
      if (v("indicator_column")) item.indicator_column = v("indicator_column");
      const cols = $$('input[name="col"]:checked', el).map(x => x.value);
      if (cols.length) item.columns = cols;
      return item;
    });
    const out = $("#save-out");
    const saveBtn = $("#save-btn");
    if (saveBtn.disabled) return;
    saveBtn.disabled = true;  // a Save takes a while; a second click would send it again
    saveBtn.textContent = "Saving…";
    const again = () => { saveBtn.disabled = false; saveBtn.textContent = "Save"; };
    out.innerHTML = `<div class="notice info">Saving…</div>`;
    try {
      const job = await api("POST", `/scrape/scans/${m.scan_id}/import`, { body: { survey_id: currentSurvey(), items } });
      const fin = await pollJob(job.id, j => { out.innerHTML = `<div class="notice info">Saving… ${jobLine(j)}</div>`; });
      if (fin.status === "failed") { out.innerHTML = errorBox(fin.error || "Save failed"); again(); return; }
      saveBtn.textContent = "Saved";
      const res = (fin.result || {}).items || [];
      out.innerHTML = `<div class="notice ok">Saved ${res.length} table(s): ${res.map(r => `${fmt(r.values)} values${r.states_failed && r.states_failed.length ? ` (${r.states_failed.length} state(s) not read)` : ""}${r.replaced ? " (replaced / added a snapshot)" : ""}`).join("; ")}.
        Next: <a href="#/data">Fetched Data → Clean</a>. To save fresh numbers later, run a new Search.</div><details><summary>Reply</summary>${jsonBlock(fin.result)}</details>`;
    } catch (err) { out.innerHTML = errorBox(err); again(); }
  };
}

/* 4. Merge Data */
pages.merge = async () => {
  const sid = currentSurvey();
  main().innerHTML = `
    <h1>Merge data</h1>
    <p class="muted">Joins this survey's sources on shared geography (district, and year for HMIS and Website data). Uses each source's master data.</p>
    <div class="card"><h2>Sources · survey ${sid}</h2><form id="mf"><div id="msrc">Loading…</div>
      <div class="row" style="margin-top:10px">
        <label class="field wide"><span>Merged data name</span><input name="name" placeholder="e.g. HMIS + NFHS-5"></label></div>
      <p><label class="check"><input type="checkbox" name="rebuild" checked> Rebuild master data from clean data before merging</label></p>
      <button class="primary">Merge Sources</button><div id="mout"></div></form></div>
    <div class="card"><h2>Merged Data</h2><div id="mruns">Loading…</div></div>`;

  const [census, hmis, web] = await Promise.all([
    api("GET", "/warehouse/census", { query: { survey_id: sid } }).catch(() => null),
    api("GET", "/warehouse/hmis", { query: { survey_id: sid } }).catch(() => null),
    webTables(sid).catch(() => []),
  ]);
  const rowsOf = (sum, layer) => { const v = sum && (sum[layer] ?? sum.layers?.[layer]); return v && typeof v === "object" ? v.rows : v; };
  const conn = [["census", "Census India", rowsOf(census, "census_clean"), rowsOf(census, "census_master")],
                ["hmis", "HMIS", rowsOf(hmis, "hmis_clean"), rowsOf(hmis, "hmis_master")]];
  $("#msrc").innerHTML = `
    ${conn.map(([k, label, clean, master]) => `<div><label class="check"><input type="checkbox" name="conn" value="${k}" ${clean || master ? "checked" : "disabled"}>
      ${label} · ${clean ? `cleaned (${fmt(clean)} rows)` : "<span class='muted'>no clean data for this survey</span>"}${master ? ` · master ${fmt(master)} rows` : ""}</label></div>`).join("")}
    <h3>Website tables</h3>
    ${web.length ? web.map(t => {
      // A live feed's clean step has no choices: Merge cleans it first, so it can be ticked now.
      const autoClean = !t.mergeable && t.kind === "feed" && t.reason === "not cleaned";
      return `<div><label class="check"><input type="checkbox" name="web" value="${esc(t.web_table_id)}" data-auto="${autoClean ? 1 : 0}" ${t.mergeable || autoClean ? "checked" : "disabled"}>
      ${esc(t.name)} · ${esc(t.year || t.year_column || "")} · ${t.mergeable ? '<span class="badge ok">ready</span>' : autoClean ? '<span class="badge ok">ready · cleaned on merge</span>' : `<span class="badge warn">${esc(t.reason)}</span>`}</label></div>`; }).join("")
      : '<p class="muted small">No Website tables for this survey.</p>'}`;

  $("#mf").onsubmit = async e => {
    e.preventDefault();
    const f = e.target;
    const connectors = $$('input[name="conn"]:checked', f).map(x => x.value);
    const webIds = $$('input[name="web"]:checked', f).map(x => x.value);
    const out = $("#mout");
    if (!connectors.length && !webIds.length) { out.innerHTML = errorBox("Tick at least one source."); return; }
    try {
      if (f.rebuild.checked) {
        out.innerHTML = `<div class="notice info">Rebuilding master data…</div>`;
        for (const c of connectors) await api("POST", `/warehouse/${c}/master`, { query: { survey_id: sid } });
        if (webIds.length) await api("POST", "/warehouse/web/master", { query: { survey_id: sid } });
      } else if ($$('input[name="web"]:checked', f).some(x => x.dataset.auto === "1")) {
        out.innerHTML = `<div class="notice info">Cleaning newly saved live feeds…</div>`;
        await api("POST", "/warehouse/web/master", { query: { survey_id: sid } });
      }
      const body = { survey_id: sid, connectors, web_tables: webIds, name: f.name.value || undefined };
      const job = await api("POST", "/datasets/merge", { body });
      const fin = await pollJob(job.id, j => { out.innerHTML = `<div class="notice info">Merging… ${jobLine(j)}</div>`; });
      if (fin.status === "failed") out.innerHTML = errorBox(fin.error || "Merge failed");
      else { out.innerHTML = `<div class="notice ok">${esc(fin.progress || "Merged")}.</div><details><summary>Reply</summary>${jsonBlock(fin.result)}</details>`; drawRuns(sid); }
    } catch (err) { out.innerHTML = errorBox(err); }
  };
  drawRuns(sid);
};

async function drawRuns(sid) {
  try {
    const r = await api("GET", "/datasets/merge", { query: { survey_id: sid, limit: 1 } });
    const runs = r.runs || [];
    $("#mruns").innerHTML = runs.length ? `<p class="small muted">The merged table now has ${fmt(r.total)} rows × ${fmt((r.columns || []).length)} columns (the latest merge replaces the earlier one).</p>
      <div class="table-wrap"><table><thead><tr><th>Name</th><th>Result</th><th>Date</th><th>Actions</th></tr></thead>
      <tbody>${runs.map(x => `<tr><td>${esc(x.name)}</td><td class="wrap">${fmt(x.rows)} rows · ${fmt(x.columns)} columns<br><span class="small muted">${esc(x.notes || "")}</span></td>
        <td>${when(x.created_at)}</td><td><a href="#/quality?c=merge">Data</a> · <a href="#/kpi">KPIs</a> · <a href="#/dashboard">Dashboard</a></td></tr>`).join("")}</tbody></table></div>`
      : '<p class="muted">No merge yet for this survey.</p>';
  } catch (err) {
    $("#mruns").innerHTML = err.status === 404 ? '<p class="muted">No merge yet for this survey.</p>' : errorBox(err);
  }
}

/* 5. KPIs */
const THEMES = ["Demographic", "RMNCH", "NCDs", "Socio-economic", "Communicable diseases", "HRH", "Infrastructire", "Nutrition"];

pages.kpi = async (params) => {
  const tab = params.get("tab") || "dashboard";
  const tabs = [["dashboard", "Dashboard KPIs"], ["template", "Template Indicators"], ["compute", "Compute Indicators"], ["ai", "Generate / Ask (uses Claude)"]];
  main().innerHTML = `
    <h1>Indicators</h1><p class="muted">Survey <b>${currentSurvey()}</b>. Everything here reads the merged table, so merge first. <a href="#/dashboard">Show Dashboard</a></p>
    <div class="tabs">${tabs.map(([k, l]) => `<button class="${k === tab ? "active" : ""}" data-href="#/kpi?tab=${k}">${l}</button>`).join("")}</div>
    <div id="kt">Loading…</div>`;
  $$("[data-href]").forEach(b => b.onclick = () => { location.hash = b.dataset.href; });
  const box = $("#kt");
  try { await kpiTabs[tab](box, params); } catch (err) { box.innerHTML = errorBox(err); }
};

function kpiValue(k) {
  for (const v of [k.value, k.latest_snapshot, k.result, k.total]) {
    if (typeof v === "number") return v;
    if (v && typeof v === "object" && typeof v.value === "number") return v.value;
  }
  return null;
}

const kpiTabs = {
  async dashboard(box) {
    const r = await api("GET", "/kpi/dashboard", { query: { survey_id: currentSurvey() } });
    const s = r.summary || {};
    box.innerHTML = `<p>${fmt(s.available)} of ${fmt(s.total)} cards can be computed · ${fmt(r.places)} rows in the merged table.</p>
      <p class="small muted">Heads-up (known issue): sum-type cards add up every HMIS cumulative snapshot, so counts like Live Births come out too high. The portal's dashboard picks one time slice.</p>
      <div class="kpi-cards">${(r.kpis || []).map(k => `<div class="kpi-card ${k.available ? "" : "off"}">
        <div class="small muted">${esc(k.id)} · ${esc(k.domain)}</div><b>${esc(k.name)}</b>
        <div class="val">${k.available ? esc(fmt(kpiValue(k))) : "—"}</div>
        <div class="small muted">${esc(k.unit || "")} · ${esc(k.aggregation || "")}</div>
        <div class="small" title="${esc(k.source_formula)}">${esc((k.source_formula || "").slice(0, 90))}</div>
        ${k.available ? "" : `<div class="small" style="color:var(--warn)">${esc((k.reason || "").slice(0, 140))}</div>`}
      </div>`).join("")}</div>
      <details><summary>Full reply</summary>${jsonBlock(r)}</details>`;
  },
  async template(box, params) {
    const theme = params.get("theme") || "", status = params.get("status") || "";
    const r = await api("GET", "/kpi/catalog", { query: { theme, status } });
    const list = Array.isArray(r) ? r : (r.indicators || r.items || []);
    const counts = {};
    list.forEach(x => { counts[x.status] = (counts[x.status] || 0) + 1; });
    box.innerHTML = `<form id="tf" class="row" style="margin-bottom:8px">
        <label class="field"><span>Theme</span><select name="theme"><option value="">all</option>${THEMES.map(t => `<option ${t === theme ? "selected" : ""}>${t}</option>`).join("")}</select></label>
        <label class="field"><span>Status</span><select name="status">${["", "computed", "proxy", "unavailable"].map(s => `<option value="${s}" ${s === status ? "selected" : ""}>${s || "all"}</option>`).join("")}</select></label>
        <button>Filter</button></form>
      <p>${fmt(list.length)} indicators · ${Object.entries(counts).map(([k, v]) => `${statusBadge(k)} ${v}`).join(" ")}</p>
      ${dataTable(list)}`;
    $("#tf").onsubmit = e => { e.preventDefault(); const f = new FormData(e.target); location.hash = `#/kpi?tab=template&theme=${encodeURIComponent(f.get("theme"))}&status=${f.get("status")}`; };
  },
  async compute(box) {
    box.innerHTML = `<form id="cf"><p>${THEMES.map(t => `<label class="check"><input type="checkbox" name="theme" value="${t}"> ${t}</label>`).join("")}</p>
      <div class="row"><label class="field"><span>Shape</span><select name="shape"><option value="wide">wide (one row per district)</option><option value="long">long</option></select></label>
      <button class="primary">Compute</button></div></form><div id="cout"></div>`;
    $("#cf").onsubmit = async e => {
      e.preventDefault();
      const themes = $$('input[name="theme"]:checked').map(x => x.value);
      const out = $("#cout");
      out.innerHTML = `<div class="notice info">Computing…</div>`;
      try {
        const r = await api("POST", "/kpi/compute", { body: { survey_id: currentSurvey(), themes: themes.length ? themes : undefined, shape: e.target.shape.value } });
        const rows = Array.isArray(r) ? r : (r.rows || r.indicators || r.results || []);
        out.innerHTML = `${rows.length ? `<p>${fmt(rows.length)} rows (first 300 shown)</p>${dataTable(rows.slice(0, 300))}` : ""}<details><summary>Full reply</summary>${jsonBlock(r)}</details>`;
      } catch (err) { out.innerHTML = errorBox(err); }
    };
  },
  async ai(box) {
    box.innerHTML = `<div class="notice warn">These two call Claude through the server's ANTHROPIC_API_KEY, so each press costs money.</div>
      <form id="gf" class="row"><label class="field"><span>How many</span><input name="max" type="number" value="8" min="3" max="20"></label>
        <label class="field wide"><span>Focus</span><input name="focus" placeholder="e.g. maternal health"></label><button>Auto-generate</button></form>
      <form id="af" class="row" style="margin-top:10px"><label class="field wide"><span>Ask with a prompt</span><input name="prompt" placeholder="Which 10 districts have the lowest female literacy?"></label><button>Run Prompt</button></form>
      <div id="aout"></div>`;
    const run = async (path, body) => {
      $("#aout").innerHTML = `<div class="notice info">Waiting for Claude…</div>`;
      try {
        const r = await api("POST", path, { body });
        $("#aout").innerHTML = path === "/kpi/generate" ? generatedKpis(r) : askedKpis(r);
      } catch (err) { $("#aout").innerHTML = errorBox(err); }
    };
    $("#gf").onsubmit = e => { e.preventDefault(); run("/kpi/generate", { survey_id: currentSurvey(), max_kpis: Number(e.target.max.value), focus: e.target.focus.value || undefined }); };
    $("#af").onsubmit = e => { e.preventDefault(); run("/kpi", { survey_id: currentSurvey(), prompt: e.target.prompt.value }); };
  },
};

// Column names in Claude's formulas, shown with their readable name when known.
function withLabels(text, labels) {
  let out = esc(text || "");
  for (const [col, label] of Object.entries(labels || {}).sort((x, y) => y[0].length - x[0].length)) {
    out = out.split(esc(col)).join(`<b title="${esc(col)}">${esc(label)}</b>`);
  }
  return out;
}

function generatedKpis(r) {
  const s = r.summary || {}, labels = r.column_labels || {};
  const card = k => `<div class="kpi-card">
      <div class="small muted">#${esc(k.rank)} · ${esc(k.visualisation || "")} · ${esc(k.aggregation || "")}</div>
      <b>${esc(k.name)}</b>
      <div class="val">${k.value === null || k.value === undefined ? "—" : esc(fmt(k.value))} <span class="small muted">${esc(k.unit || "")}</span></div>
      <div class="small">${esc(k.definition || "")}</div>
      <div class="small muted" style="margin-top:4px">Formula: ${withLabels(k.formula, labels)}</div>
      ${k.value === null || k.value === undefined ? `<div class="small" style="color:var(--warn)">${esc(k.computation_note || "")}</div>` : ""}
      ${(k.data_quality_flags || []).length ? `<details><summary class="small">${k.data_quality_flags.length} data note(s)</summary><ul class="small">${k.data_quality_flags.map(f => `<li>${withLabels(f, labels)}</li>`).join("")}</ul></details>` : ""}
    </div>`;
  return `<p>${fmt(s.accepted)} of ${fmt(s.proposed)} proposed KPIs computed · ${fmt(r.rows_analysed)} rows read.
      Claude chose the formulas; every number below was calculated by our code.</p>
    ${r.dataset_understanding ? `<details><summary>What Claude understood about the data</summary><p class="small">${withLabels(r.dataset_understanding, labels)}</p></details>` : ""}
    <div class="kpi-cards">${(r.kpis || []).map(card).join("")}</div>
    ${(r.rejected || []).length ? `<h3>Rejected (${r.rejected.length})</h3><ul class="small">${r.rejected.map(k => `<li><b>${esc(k.name)}</b>: ${withLabels(k.rejected_because, labels)}</li>`).join("")}</ul>` : ""}
    ${(r.unavailable || []).length ? `<h3>Not possible with this data (${r.unavailable.length})</h3><ul class="small">${r.unavailable.map(k => `<li><b>${esc(k.name)}</b>: ${withLabels(k.reason, labels)}</li>`).join("")}</ul>` : ""}
    <details><summary>Full reply</summary>${jsonBlock(r)}</details>`;
}

function askedKpis(r) {
  const labels = r.column_labels || {};
  const result = v => {
    if (Array.isArray(v)) return dataTable(v.slice(0, 100));
    if (v && typeof v === "object") return dataTable(Object.entries(v).map(([k, x]) => ({ item: k, value: x })));
    return `<div class="val">${esc(fmt(v))}</div>`;
  };
  return `${r.narrative ? `<p>${withLabels(r.narrative, labels)}</p>` : ""}
    ${(r.kpis || []).map(k => `<div class="card"><h2>${esc(k.name)}</h2><p class="small muted">${withLabels(k.description, labels)}</p>
      ${k.error ? errorBox(k.error) : result(k.result)}</div>`).join("")}
    <details><summary>Full reply</summary>${jsonBlock(r)}</details>`;
}

/* 6. Dashboard: pick indicators, a time slice and a level; bars per state or district */
async function mergedColumns(sid) {
  const r = await api("GET", "/datasets/merge", { query: { survey_id: sid, limit: 200 } });
  const cols = r.columns || [];
  const numeric = cols.filter(c => (r.rows || []).some(row => typeof row[c] === "number"));
  return { cols, numeric };
}

function aggConfig(cols) {
  const has = c => cols.includes(c);
  const sources = [];
  if (cols.some(c => c.endsWith("_census"))) sources.push({ suffix: "_census", place_key: ["unique_id"], time: [] });
  if (cols.some(c => c.endsWith("_hmis"))) sources.push({ suffix: "_hmis", place_key: ["unique_id"], time: ["report_year_hmis", "period_hmis"].filter(has) });
  const dim = names => ({ columns: names.filter(has) });
  const dimensions = {
    state: dim(["state_name_census", "state_name_hmis", "web_state_name"]),
    district: dim(["district_name_census", "district_name_hmis", "web_district_name"]),
  };
  const timeColumns = ["report_year_hmis", "period_hmis"].filter(has);
  if (!timeColumns.length && has("year")) timeColumns.push("year");
  return { sources, dimensions, timeColumns };
}

/* 6. Dashboard: the dynamic dashboard from /dashboards. The backend decides figures, panels,
 * chart types, findings and every number; this page only draws them, the way
 * docs/dashboard-frontend-guide.md tells the portal to (ApexCharts box, Leaflet map, table). */
const DASH_FILTERS = ["period", "state", "district", "level", "theme", "indicator"];
const CHART_LIBS = [
  ["css", "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"],
  ["js", "https://cdn.jsdelivr.net/npm/apexcharts@3.54.1/dist/apexcharts.min.js"],
  ["js", "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"],
];
let chartLibs = null;
function loadChartLibs() {
  chartLibs = chartLibs || Promise.all(CHART_LIBS.map(([kind, url]) => new Promise((ok, fail) => {
    const el = document.createElement(kind === "css" ? "link" : "script");
    if (kind === "css") { el.rel = "stylesheet"; el.href = url; } else el.src = url;
    el.onload = ok;
    el.onerror = () => fail(new Error(`Could not load ${url} (the chart libraries come from a CDN).`));
    document.head.appendChild(el);
  }))).then(() => {
    // Guide §7.2: text, fonts and grid lines are the portal's theme; mark colours come in the option.
    window.Apex = { chart: { fontFamily: '"Public Sans", sans-serif', foreColor: "#4d625f" }, grid: { borderColor: "#e6ecea" } };
  }).catch(err => { chartLibs = null; throw err; });
  return chartLibs;
}

const dashGeoCache = new Map();
function dashGeo(name) {  // map outlines, fetched once per name (guide §8)
  if (!dashGeoCache.has(name)) {
    dashGeoCache.set(name, api("GET", `/dashboards/maps/${name}.geojson`).catch(err => { dashGeoCache.delete(name); throw err; }));
  }
  return dashGeoCache.get(name);
}

const cleanFilters = f => Object.fromEntries(DASH_FILTERS.filter(k => f[k] !== undefined && f[k] !== null && f[k] !== "").map(k => [k, f[k]]));

function mergeFilter(current, f) {  // guide §5.3
  const next = { ...current, ...f };
  if ("state" in f && !("district" in f)) delete next.district;  // a new state drops the old district
  if ("state" in f || "district" in f) delete next.level;         // the backend picks the level
  return cleanFilters(next);
}

/* The one generic ApexCharts box (guide §7.1): no chart-specific code. */
function apexOptions(panel, onFilter) {
  const o = JSON.parse(JSON.stringify(panel.option));
  const n = o.nimbli || {};
  delete o.nimbli;
  const pt = (w, s, i) => ((w.config.series[s] || {}).data || [])[i] || {};
  if (n.tips) {
    o.tooltip = { ...o.tooltip, custom: ({ seriesIndex, dataPointIndex, w }) => {
      const p = pt(w, seriesIndex, dataPointIndex);
      return p.tip ? `<div class="nimbli-tip">${esc(p.tip)}</div>` : "";
    } };
  }
  if (n.labels) {
    o.dataLabels = { ...o.dataLabels, formatter: (val, { seriesIndex, dataPointIndex, w }) => {
      const p = pt(w, seriesIndex, dataPointIndex);
      return p.text !== undefined ? p.text : val;
    } };
  }
  if (n.label_colors) {
    o.dataLabels = { ...o.dataLabels, style: { ...(o.dataLabels.style || {}),
      colors: [({ seriesIndex, dataPointIndex, w }) => pt(w, seriesIndex, dataPointIndex).label_color || "#14302e"] } };
  }
  for (const [ax, unit] of Object.entries(n.axes || {})) {
    const key = ax + "axis", axis = o[key] || {};
    o[key] = { ...axis, labels: { ...(axis.labels || {}), formatter: v => fmt(v, Math.abs(v) >= 100 ? 0 : 1) + unit } };
  }
  const click = (e, ctx, { seriesIndex, dataPointIndex, w }) => {
    const p = pt(w, seriesIndex, dataPointIndex);
    if (p.filter) onFilter(p.filter);
  };
  o.chart = { ...o.chart, events: { dataPointSelection: click, markerClick: click } };
  return o;
}

function drawApex(el, panel, onFilter) {
  try {
    const chart = new ApexCharts(el, apexOptions(panel, onFilter));
    chart.render();
    return chart;
  } catch (err) {
    el.innerHTML = `<div class="notice warn">This chart could not be drawn.</div>`;
    return null;
  }
}

/* The one Leaflet map (guide §8): outlines from /dashboards/maps, no background tiles. */
async function drawLeaflet(el, panel, onFilter) {
  el.style.height = `${panel.height}px`;
  const m = panel.map;
  const by = Object.fromEntries(m.areas.map(a => [a.name, a]));
  const colour = f => (by[f.properties.name] || {}).color || m.empty_color;
  let geo;
  try { geo = await dashGeo(m.name); } catch (err) {
    el.style.height = ""; el.innerHTML = `<div class="notice warn">This map could not be drawn: ${esc(err.message)}</div>`; return null;
  }
  const map = L.map(el, { scrollWheelZoom: false, zoomSnap: 0.25 });
  map.attributionControl.setPrefix(false).addAttribution("Boundaries: Census 2011 (DataMeet)");
  const layer = L.geoJSON(geo, {
    style: f => ({ fillColor: colour(f), fillOpacity: 1, color: m.borders === "areas" ? "#ffffff" : colour(f),
                   weight: m.borders === "areas" ? 0.8 : 1.2 }),
    onEachFeature: (f, l) => {
      const a = by[f.properties.name];
      l.bindTooltip(esc(a ? a.tip : f.properties.name), { sticky: true });
      if (a && a.filter) l.on("click", () => onFilter(a.filter));
    },
  }).addTo(map);
  map.fitBounds(layer.getBounds());
  const legend = L.control({ position: "bottomleft" });
  legend.onAdd = () => {
    const d = L.DomUtil.create("div", "nimbli-legend");
    d.innerHTML = m.legend.map(s => `<div><i style="background:${esc(s.color)}"></i>${esc(s.label)}</div>`).join("");
    return d;
  };
  legend.addTo(map);
  return map;
}

function drawRowsTable(el, panel, onFilter) {  // guide §7.4: rows come sorted; never recomputed
  el.innerHTML = `<div class="table-wrap"><table class="clickable"><thead><tr><th>Place</th><th class="num">Value</th><th class="num">Change</th><th class="num">Rank</th><th>Flags</th></tr></thead><tbody>${
    panel.rows.map((r, i) => `<tr data-i="${i}"><td>${esc(r.place)}</td><td class="num">${esc(r.value_text ?? "—")}</td>
      <td class="num">${esc(r.change_text || "—")}</td><td class="num">${r.rank || ""}</td><td class="small">${esc((r.flags || []).join(", "))}</td></tr>`).join("")}</tbody></table></div>`;
  $$("tbody tr", el).forEach(tr => tr.onclick = () => { const f = panel.rows[+tr.dataset.i].filter; if (f) onFilter(f); });
}

pages.dashboard = async (params) => {
  const sid = currentSurvey();
  main().innerHTML = `<h1>Dashboard</h1>
    <p class="muted">Survey <b>${sid}</b>. Built by the backend from whatever this survey merged (Census, HMIS, Website tables,
      live feeds): it picks the figures, charts and findings and works out every number. No model runs here.
      Click a bar, a map area or a table row to filter by it.</p>
    <div id="dbar" class="dash-filters">Loading filters…</div><div id="dmsg"></div><div id="dbody"></div>
    <details class="card" id="dcheck" style="margin-top:28px"><summary><b>Explore any column</b> <span class="muted small">for checking the merged data (/kpi/aggregate)</span></summary>
      <div id="db" style="margin-top:12px">Loading columns…</div></details>`;
  const D = { sid, token: pollToken, live: [], shown: {}, switchable: {},
    filters: cleanFilters(Object.fromEntries(params)) };
  pageCleanup.push(() => dashDestroy(D));
  $("#dcheck").addEventListener("toggle", () => { if ($("#dcheck").open && !D.checking) { D.checking = true; columnExplorer(sid); } });
  try { await loadChartLibs(); } catch (err) { $("#dmsg").innerHTML = errorBox(err); return; }
  await dashLoad(D, D.filters);
};

async function dashLoad(D, next) {
  const body = $("#dbody");
  if (!body) return;
  body.classList.add("dim");
  let opts, view;
  try {
    [opts, view] = await Promise.all([
      api("GET", `/dashboards/${D.sid}/filters`, { query: next }),
      api("POST", `/dashboards/${D.sid}/view`, { body: { filters: next } }),
    ]);
  } catch (err) {
    if (D.token !== pollToken) return;
    body.classList.remove("dim");
    if (err.status === 404) {
      $("#dbar").innerHTML = "";
      body.innerHTML = `<div class="notice warn">This survey has no merged data yet. <a href="#/merge">Merge Data</a> first.</div>`;
    } else if (err.status === 422) {  // guide §9: say why, stay on the previous filters
      $("#dmsg").innerHTML = `<div class="notice warn">${esc(detailText(err.body))}${D.view ? "" : ` <button class="link" id="dreset">Reset filters</button>`}</div>`;
      if (!D.view) $("#dreset").onclick = () => { $("#dmsg").innerHTML = ""; dashLoad(D, {}); };
      else drawDashBar(D);  // put the controls back to what is shown
    } else {
      $("#dmsg").innerHTML = `<div class="notice bad">Couldn't load the dashboard: ${esc(err.message)} <button class="link" id="dretry">Retry</button></div>`;
      $("#dretry").onclick = () => { $("#dmsg").innerHTML = ""; dashLoad(D, next); };
    }
    return;
  }
  if (D.token !== pollToken) return;
  D.opts = opts; D.view = view; D.filters = cleanFilters(view.filters || opts.defaults);
  D.shown = {}; D.switchable = {};
  history.replaceState(null, "", `#/dashboard?${new URLSearchParams(D.filters)}`);
  $("#dmsg").innerHTML = "";
  drawDashBar(D);
  await drawDashView(D);
}

function dashGo(D, f) { return dashLoad(D, mergeFilter(D.filters, f)); }

function drawDashBar(D) {
  const o = D.opts, f = D.filters;
  const opt = (value, label, on) => `<option value="${esc(value)}" ${on ? "selected" : ""}>${esc(label)}</option>`;
  const india = !f.state || f.state === "All India";
  $("#dbar").innerHTML = `
    <label class="field"><span>Period</span><select id="d-period">${o.periods.map(p => opt(p.key, `${p.label} (${p.count})`, p.key === f.period)).join("")}</select></label>
    <label class="field"><span>State</span><select id="d-state">${opt("", "All India", india)}${o.states.map(s => opt(s.name, `${s.name} (${s.count})`, s.name === f.state)).join("")}</select></label>
    <label class="field"><span>District</span><select id="d-district" ${o.districts.length ? "" : "disabled"}>${opt("", o.districts.length ? "All districts" : "—", !f.district)}${o.districts.map(x => opt(x.name, `${x.name} (${x.count})`, x.name === f.district)).join("")}</select></label>
    ${india && o.levels.length > 1 ? `<label class="field"><span>Show</span><select id="d-level">${o.levels.map(l => opt(l, `${cap(l)}s`, l === (f.level || o.defaults.level))).join("")}</select></label>` : ""}
    <label class="field"><span>Theme</span><select id="d-theme">${opt("", "All themes", !f.theme)}${o.themes.map(t => opt(t.name, `${t.name} (${t.count})`, t.name === f.theme)).join("")}</select></label>
    <label class="field"><span>Explore indicator</span><select id="d-indicator">${o.indicators.map(i => opt(i.id, i.label, i.id === f.indicator)).join("")}</select></label>
    <span class="spacer"></span>
    <div class="row"><button id="d-config" type="button">Configure</button>
      <a href="${esc(withQuery(`/dashboards/${D.sid}/export.csv`, D.filters))}"><button type="button">Export CSV</button></a>
      <button id="d-report" type="button" title="Open Reports with these filters">PDF reports</button></div>`;
  $("#d-period").onchange = e => dashGo(D, { period: e.target.value });
  $("#d-state").onchange = e => dashGo(D, { state: e.target.value || undefined });
  $("#d-district").onchange = e => dashGo(D, { state: f.state, district: e.target.value || undefined });
  if ($("#d-level")) $("#d-level").onchange = e => dashGo(D, { level: e.target.value });
  $("#d-theme").onchange = e => dashGo(D, { theme: e.target.value || undefined, indicator: undefined });  // §5.1: clear the indicator
  $("#d-indicator").onchange = e => dashGo(D, { indicator: e.target.value });
  $("#d-config").onclick = () => dashConfigure(D);
  $("#d-report").onclick = () => {
    const key = `ui.report2.${D.sid}`, saved = load(key, {});
    save(key, { ...saved, period: f.period, theme: f.theme || "", indicator: f.indicator || "", level: f.level || "",
      states: f.state && f.state !== "All India" ? [f.state] : saved.states || [] });
    location.hash = "#/report";
  };
}

const FINDING_ICON = { stands_out: "★", change: "↕", behind_on_many: "⚑", people_affected: "👥", gap: "↔",
  concentration: "◎", moves_together: "∿", turning_point: "↺", data_warning: "⚠" };

function dashCard(c, level) {
  const arrow = c.change > 0 ? "▲ " : c.change < 0 ? "▼ " : "";
  const colour = c.verdict === "better" ? "var(--ok)" : c.verdict === "worse" ? "var(--bad)" : "var(--ink-3)";
  const change = c.fixed_reference ? `<span class="muted">Census 2011, fixed reference</span>`
    : c.change === null || c.change === undefined ? `<span class="muted">—</span>`
    : c.verdict === "same" ? `<span class="muted">no change</span>`
    : `<span style="color:${colour};font-weight:600">${arrow}${esc(c.change_text || "")}</span>`;
  return `<div class="dash-card">
    <div class="lbl">${esc(c.label)}${c.definition ? ` <span class="info" title="${esc(c.definition)}">ⓘ</span>` : ""}</div>
    <div class="val">${esc(c.value_text ?? "—")}</div>
    <div class="small">${change}${c.reporting ? ` <span class="muted">· ${fmt(c.reporting)} ${esc(level)}${c.reporting === 1 ? "" : "s"} reporting</span>` : ""}</div>
    ${sparkSvg(c.spark || [], c.verdict === "worse" ? "#b3261e" : "#0e6b66")}
    ${(c.flags || []).map(x => `<div class="flag">⚠ ${esc(x.text)}</div>`).join("")}</div>`;
}

function dashSentence(f) {
  let html = esc(f.sentence);
  for (const n of f.numbers || []) if (n.text) html = html.replace(esc(n.text), `<b>${esc(n.text)}</b>`);
  return html;
}

function dashDestroy(D) {  // charts and maps keep window listeners: destroy them before a redraw or page change
  for (const c of D.live) { try { c.destroy ? c.destroy() : c.remove && c.remove(); } catch { /* already gone */ } }
  D.live = [];
}

async function drawDashView(D) {
  dashDestroy(D);
  const v = D.view, m = v.meta || {}, s = v.sections || {}, body = $("#dbody");
  const ind = (D.opts.indicators.find(i => i.id === v.filters.indicator) || {}).label || v.filters.indicator || "";
  const prev = v.previous_period ? `changes are against ${v.previous_period.label || v.previous_period.key}` : "no earlier period, so no change arrows";
  const section = (title, note, inner) => `<div class="section-title"><h2>${title}</h2>${note ? `<span class="muted small">${note}</span>` : ""}</div>${inner}`;
  body.classList.remove("dim");
  body.innerHTML = `
    <div class="dash-head"><h2>${esc(v.scope.name)} · ${esc(v.period.label)}</h2><span class="muted small">${esc(prev)}</span></div>
    ${m.prepared === false ? `<div class="notice info">Preparing figure details… some figures are shown as neutral for now${(m.meaning_pending || []).length ? ` (${m.meaning_pending.length})` : ""}.</div>` : ""}
    ${v.findings.length ? section("What stands out", `top ${v.findings.length}, best first · worked out from the data`, `<div class="dash-findings" id="dfind"></div>`) : ""}
    ${v.cards.length ? section("Key figures", "", `<div class="dash-cards">${v.cards.map(c => dashCard(c, v.scope.level || "place")).join("")}</div>`) : ""}
    ${(s.act || []).length ? section("Where to act", "", `<div class="dash-grid" id="dact"></div>`) : ""}
    ${(s.explore || []).length ? section(`Explore: ${esc(ind)}`, "pick another figure in <b>Explore indicator</b>", `<div class="dash-grid" id="dexp"></div>`) : ""}
    ${(v.notes || []).length ? section("Data notes", "", `<ul class="dash-notes">${v.notes.map(n => `<li>${esc(n.text)}${(n.places || []).length
      ? ` <details><summary class="small">show ${n.places.length} place${n.places.length === 1 ? "" : "s"}</summary><span class="small muted">${esc(n.places.join(", "))}</span></details>` : ""}</li>`).join("")}</ul>`) : ""}
    <p class="small muted dash-foot">${esc((m.sources || []).join(", "))}${m.merged_at ? ` · merged ${esc(m.merged_at)}` : ""} · generated ${esc(m.generated_at || "")}
      · ApexCharts ${esc((m.charts || {}).apexcharts || "")} · Leaflet ${esc((m.charts || {}).leaflet || "")} · settings version ${esc(m.config_version ?? 0)}</p>
    <details><summary class="small">Full reply</summary>${jsonBlock(v)}</details>`;
  for (const f of v.findings) await dashPanel(D, $("#dfind"), f.panel, { finding: f });
  for (const p of s.act || []) await dashPanel(D, $("#dact"), p);
  for (const p of s.explore || []) await dashPanel(D, $("#dexp"), p);
}

async function dashPanel(D, root, p, { finding, replace } = {}) {
  if (!root) return;
  const onFilter = f => dashGo(D, f);
  const base = p.key.split(".").pop();
  if (!finding && (p.alternatives || []).length && !D.switchable[p.key]) D.switchable[p.key] = [base, ...p.alternatives];
  const kinds = finding ? [] : D.switchable[p.key] || [];
  const showing = D.shown[p.key] || base;
  const box = document.createElement("div");
  box.className = finding ? "dash-tile" : `dash-box ${p.size || "half"}`;
  box.dataset.key = p.key;
  const flags = (p.flags || []).map(x => `<div class="flag">⚠ ${esc(x.text)}</div>`).join("");
  box.innerHTML = finding
    ? `<div class="tile-head"><span class="ftype" title="${esc(finding.type)}">${FINDING_ICON[finding.type] || "•"}</span>
        <button class="link small" data-hide title="Hide this finding for everyone (Configure can bring it back)">Hide</button></div>
      <p>${dashSentence(finding)}</p><div class="c"></div>
      <button class="link" data-explore>Explore this →</button>`
    : `<div class="box-head"><div><h3>${esc(p.title)}</h3><div class="small muted">${esc(p.why || "")}</div></div>
        ${kinds.length ? `<div class="switch">${kinds.map(k => `<button type="button" data-k="${esc(k)}" class="${k === showing ? "on" : ""}">${esc(cap(k.replace(/_/g, " ")))}</button>`).join("")}</div>` : ""}</div>
      <div class="c"></div>${flags}`;
  if (replace) {
    const old = replace._drawn;  // destroy the chart or map being replaced
    try { if (old) old.destroy ? old.destroy() : old.remove(); } catch { /* gone */ }
    D.live = D.live.filter(x => x !== old);
    root.replaceChild(box, replace);
  } else root.appendChild(box);
  // A panel drawn in another's place says which boxes it makes redundant (guide §7.3).
  $$("[data-hidden-by]", root).forEach(x => { if (x.dataset.hiddenBy === p.key) { x.hidden = false; delete x.dataset.hiddenBy; } });
  for (const k of p.replaces || []) {
    const other = root.querySelector(`[data-key="${CSS.escape(k)}"]`);
    if (other) { other.hidden = true; other.dataset.hiddenBy = p.key; }
  }
  const el = $(".c", box);
  if (p.interactions && p.interactions.click === "filter") el.classList.add("clicky");
  if (p.renderer === "apexcharts") box._drawn = drawApex(el, p, onFilter);
  else if (p.renderer === "leaflet") box._drawn = await drawLeaflet(el, p, onFilter);
  else if (p.renderer === "table") drawRowsTable(el, p, onFilter);
  else el.innerHTML = `<div class="notice warn">Unknown renderer ${esc(p.renderer)}.</div>`;
  if (box._drawn) D.live.push(box._drawn);
  if (finding) {
    $("[data-explore]", box).onclick = () => onFilter(finding.filters || {});
    $("[data-hide]", box).onclick = () => dashHideFinding(D, finding);
  }
  $$(".switch button", box).forEach(b => b.onclick = async () => {
    const want = b.dataset.k;
    if (want === (D.shown[p.key] || base)) return;
    try {
      const next = await api("POST", `/dashboards/${D.sid}/panel`, { body: { key: p.key, filters: D.filters, chart: want === base ? null : want } });
      D.shown[p.key] = want;
      await dashPanel(D, root, next, { replace: box });
    } catch (err) { toast(err.message, true); }
  });
}

async function dashHideFinding(D, f) {
  try {
    const conf = await api("GET", `/dashboards/${D.sid}/config`);
    await api("PATCH", `/dashboards/${D.sid}/config`, { body: { based_on_version: conf.version, updated_by: userId(),
      findings: { [f.dismiss_key]: { dismissed: true } } } });
    toast("Finding hidden for everyone. Configure → Hidden findings brings it back.");
    dashLoad(D, D.filters);
  } catch (err) { toast(configHint(err), true); }
}

function configHint(err) {
  return err.status === 500 || /dash_|no such table|does not exist/i.test(err.message)
    ? `${err.message} (the dashboard settings tables may be missing: apply migration c91d2e7a5f30 with "alembic upgrade head")`
    : err.message;
}

/* Configure (guide §10): one configuration per survey, shared by everyone. */
async function dashConfigure(D) {
  let figs, conf;
  try { [figs, conf] = await Promise.all([api("GET", `/dashboards/${D.sid}/figures`), api("GET", `/dashboards/${D.sid}/config`)]); }
  catch (err) { toast(configHint(err), true); return; }
  const HOW = { person: ["Set by a person", "ok"], dictionary: ["From dictionary", "run"], assistant: ["AI guess", "warn"] };
  const how = (f, k) => { const h = HOW[(f.how || {})[k]]; return h ? `<span class="badge ${h[1]}" style="font-size:10.5px">${h[0]}</span>` : ""; };
  const hidden = new Set(conf.hidden_figures || []);
  const panels = [...(D.view.sections.act || []), ...(D.view.sections.explore || [])];
  const panelKeys = [...new Set([...panels.map(p => p.key), ...Object.keys(conf.panels || {})])];
  const chartChoices = k => {
    if (D.switchable[k]) return D.switchable[k];
    const p = panels.find(x => x.key === k);
    return p && (p.alternatives || []).length ? [k.split(".").pop(), ...p.alternatives] : [];
  };
  const sel = (name, value, choices) => `<select data-f="${name}">${choices.map(([v, l]) => `<option value="${esc(v)}" ${v === value ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
  const cardsDefault = conf.cards === null || conf.cards === undefined;
  const bg = modal(`<h2>Configure the dashboard <span class="muted small">survey ${D.sid} · version ${conf.version}${conf.updated_by ? ` · last saved by ${esc(conf.updated_by)}` : ""}</span></h2>
    <p class="small muted">One configuration per survey, shared by everyone who opens it. A person's value beats the dictionary and the assistant; empty a name or theme to go back to theirs.</p>
    <div id="cfgmsg"></div>
    <h3>Figures <input id="cfgq" placeholder="Search…" style="margin-left:8px;font-weight:normal"></h3>
    <div class="table-wrap" style="max-height:340px"><table class="cfg-figs"><thead><tr><th>Name</th><th>Higher is</th><th>Theme</th><th>Kind</th><th>Hidden</th><th>Source</th></tr></thead><tbody>${
      figs.map(f => `<tr data-id="${esc(f.id)}"><td><input data-f="label" value="${esc(f.label)}" maxlength="255" style="width:100%">${how(f, "label")}</td>
        <td>${sel("direction", f.direction, [["up", "better"], ["down", "worse"], ["neutral", "neither"]])}${how(f, "direction")}</td>
        <td><input data-f="theme" value="${esc(f.theme || "")}" maxlength="120" size="14">${how(f, "theme")}</td>
        <td>${sel("kind", f.kind, [["count", "count"], ["rate", "rate"]])}${how(f, "kind")}</td>
        <td><input type="checkbox" data-f="hidden" ${hidden.has(f.id) ? "checked" : ""}></td>
        <td class="small muted">${esc(f.group)}${f.unit ? ` · ${esc(f.unit)}` : ""}</td></tr>`).join("")}</tbody></table></div>
    <div class="grid" style="margin-top:12px">
      <label class="field"><span>Headline figure</span><select id="cfg-headline"><option value="">Backend's choice</option>${
        figs.map(f => `<option value="${esc(f.id)}" ${f.id === conf.headline ? "selected" : ""}>${esc(f.label)}</option>`).join("")}</select></label></div>
    <h3>Cards <span class="muted small">(at most 8)</span></h3>
    <label class="check"><input type="checkbox" id="cfg-cards-default" ${cardsDefault ? "checked" : ""}> Let the backend choose</label>
    <div id="cfg-cards" class="cols-pick" style="${cardsDefault ? "display:none" : ""}">${figs.map(f => `<label class="check"><input type="checkbox" name="cfgcard" value="${esc(f.id)}" ${(conf.cards || []).includes(f.id) ? "checked" : ""}>${esc(f.label)}</label>`).join("")}</div>
    <h3>Panels <span class="muted small">(the ones on screen now, and any saved before)</span></h3>
    <table class="cfg-panels"><thead><tr><th>Panel</th><th>Hidden</th><th>Pinned</th><th>Chart</th></tr></thead><tbody>${panelKeys.map(k => {
      const st = (conf.panels || {})[k] || {}, p = panels.find(x => x.key === k), ch = chartChoices(k);
      return `<tr data-key="${esc(k)}"><td>${esc(p ? p.title : k)} <span class="muted small">${esc(k)}</span></td>
        <td><input type="checkbox" data-f="hidden" ${st.hidden ? "checked" : ""}></td><td><input type="checkbox" data-f="pinned" ${st.pinned ? "checked" : ""}></td>
        <td>${ch.length ? sel("chart", st.chart || "", [["", "default"], ...ch.slice(1).map(c => [c, cap(c)])]) : `<span class="muted small">${esc(st.chart || "—")}</span>`}</td></tr>`;
    }).join("")}</tbody></table>
    <h3>Hidden findings</h3>
    ${(conf.dismissed || []).length ? (conf.dismissed).map(k => `<label class="check"><input type="checkbox" name="unhide" value="${esc(k)}"> Show again: <code>${esc(k)}</code></label>`).join("")
      : `<p class="small muted">None.</p>`}
    <p class="row" style="margin-top:14px"><button class="primary" id="cfg-save">Save for everyone</button>
      <button id="cfg-prepare" title="Ask the assistant again what the figures the dictionary doesn't know mean (never values)">Re-check figure details</button>
      <button data-close>Close</button> <span id="cfg-job" class="small"></span></p>`);
  const m = $(".modal", bg);
  m.classList.add("wide");
  $("#cfgq", m).oninput = e => { const q = e.target.value.toLowerCase(); $$(".cfg-figs tbody tr", m).forEach(tr => tr.hidden = q && !tr.textContent.toLowerCase().includes(q) && !$("[data-f=label]", tr).value.toLowerCase().includes(q)); };
  $("#cfg-cards-default", m).onchange = e => { $("#cfg-cards", m).style.display = e.target.checked ? "none" : ""; };
  let version = conf.version;
  $("#cfg-save", m).onclick = async () => {
    const patch = { based_on_version: version, updated_by: userId() };
    const figures = {};
    for (const tr of $$(".cfg-figs tbody tr", m)) {
      const f = figs.find(x => x.id === tr.dataset.id), ch = {};
      const val = k => $(`[data-f=${k}]`, tr).value.trim();
      if (val("label") !== f.label) ch.label = val("label");
      if (val("theme") !== (f.theme || "")) ch.theme = val("theme");
      if (val("direction") !== f.direction) ch.direction = val("direction");
      if (val("kind") !== f.kind) ch.kind = val("kind");
      const hid = $("[data-f=hidden]", tr).checked;
      if (hid !== hidden.has(f.id)) ch.hidden = hid;
      if (Object.keys(ch).length) figures[f.id] = ch;
    }
    if (Object.keys(figures).length) patch.figures = figures;
    const headline = $("#cfg-headline", m).value || null;
    if (headline !== (conf.headline || null)) patch.headline = headline;
    const cards = $("#cfg-cards-default", m).checked ? null : $$("input[name=cfgcard]:checked", m).map(x => x.value);
    if (cards && cards.length > 8) { toast("At most 8 cards.", true); return; }
    if (JSON.stringify(cards) !== JSON.stringify(cardsDefault ? null : conf.cards)) patch.cards = cards;
    const pch = {};
    for (const tr of $$(".cfg-panels tbody tr", m)) {
      const st = (conf.panels || {})[tr.dataset.key] || {}, ch = {};
      for (const k of ["hidden", "pinned"]) if ($(`[data-f=${k}]`, tr).checked !== !!st[k]) ch[k] = $(`[data-f=${k}]`, tr).checked;
      const c = $("[data-f=chart]", tr);
      if (c && (c.value || null) !== (st.chart || null)) ch.chart = c.value || null;
      if (Object.keys(ch).length) pch[tr.dataset.key] = ch;
    }
    if (Object.keys(pch).length) patch.panels = pch;
    const unhide = $$("input[name=unhide]:checked", m).map(x => x.value);
    if (unhide.length) patch.findings = Object.fromEntries(unhide.map(k => [k, { dismissed: false }]));
    if (Object.keys(patch).length === 2) { toast("Nothing changed."); return; }
    try {
      await api("PATCH", `/dashboards/${D.sid}/config`, { body: patch });
      bg.remove(); toast("Saved for everyone.");
      dashLoad(D, D.filters);
    } catch (err) {
      if (err.status === 409) {  // someone saved meanwhile: keep the edits, take the new version
        version = (err.body || {}).version ?? version;
        $("#cfgmsg", m).innerHTML = `<div class="notice warn">Someone saved in between (now version ${esc(version)}). Your edits are kept: check them and press Save again.</div>`;
      } else $("#cfgmsg", m).innerHTML = errorBox(configHint(err));
    }
  };
  $("#cfg-prepare", m).onclick = async () => {
    try {
      const { job_id } = await api("POST", `/dashboards/${D.sid}/prepare`);
      const job = await pollJob(job_id, j => { $("#cfg-job", m).innerHTML = jobLine(j); });
      if (job.status === "succeeded") { bg.remove(); toast("Figure details re-checked."); dashConfigure(D); }
    } catch (err) { $("#cfg-job", m).innerHTML = errorBox(configHint(err)); }
  };
}

/* The column explorer: any merged column through /kpi/aggregate (for checking the merge). */
async function columnExplorer(sid) {
  let cols, numeric;
  try { ({ cols, numeric } = await mergedColumns(sid)); } catch (err) {
    $("#db").innerHTML = err.status === 404 ? `<div class="notice warn">No merged data for survey ${sid} yet. <a href="#/merge">Merge first</a>.</div>` : errorBox(err);
    return;
  }
  const cfg = aggConfig(cols);
  let dims = {};
  try { dims = await api("POST", "/kpi/dimensions", { body: { survey_id: sid, dimensions: cfg.dimensions, time_columns: cfg.timeColumns } }); } catch { /* optional */ }
  const slices = dims.time_slices || dims.times || [];
  // Prefer the server's column list: it counts every row, so a column that is
  // empty for this survey (left by another survey's merge) is left out.
  const isKey = c => /^_|(^|_)id(_|$)|_ingested_at|^year$/.test(c);  // ids and bookkeeping, not figures
  if (Array.isArray(dims.columns)) numeric = dims.columns.filter(c => c.numeric && c.non_null > 0).map(c => c.name);
  numeric = numeric.filter(c => !isKey(c));
  const labels = dims.column_labels || {};
  const label = c => labels[c] || c;
  const groupOf = c => c.endsWith("_census") ? "Census" : c.endsWith("_hmis") ? "HMIS" : c.startsWith("web_") ? "Website" : "Other";
  const picker = (name, value, optional) => `<select name="${name}">${optional ? `<option value="">— none —</option>` : `<option value="">— choose —</option>`}${
    ["Website", "HMIS", "Census", "Other"].map(g => {
      const cs = numeric.filter(c => groupOf(c) === g).sort((x, y) => label(x).localeCompare(label(y)));
      return cs.length ? `<optgroup label="${g} (${cs.length})">${cs.map(c => `<option value="${esc(c)}" ${c === value ? "selected" : ""}>${esc(label(c))}</option>`).join("")}</optgroup>` : "";
    }).join("")}</select>`;
  // /kpi/dimensions lists places as combos ({state, district}); the state drop-down is their distinct states.
  const stateValues = [...new Set((dims.combos || []).map(c => c.state).filter(Boolean))].sort();
  const saved = load(`ui.dash.${sid}`, {});
  // A slice is remembered by its name, not its place in the list: a new year shifts the list.
  // Default to the latest year (the server lists slices oldest first); year-varying sources
  // can't be summed across years.
  const sliceLabel = s => Object.values(s).join(" · ");
  const latestYear = slices.reduce((m, s) => (Object.values(s)[0] > m ? Object.values(s)[0] : m), "");
  const latest = [...slices].reverse().find(s => Object.values(s)[0] === latestYear);
  const timeChoice = saved.time === "" ? ""
    : slices.some(s => sliceLabel(s) === saved.time) ? saved.time : (latest ? sliceLabel(latest) : "");
  $("#db").innerHTML = `
    <div class="card"><form id="dbf">
      <div class="grid">
        <label class="field"><span>Indicator A</span>${picker("a", saved.a, false)}</label>
        <label class="field"><span>Aggregation A</span><select name="agg_a">${["mean", "sum", "median", "min", "max", "count"].map(a => `<option ${a === (saved.agg_a || "mean") ? "selected" : ""}>${a}</option>`).join("")}</select></label>
        <label class="field"><span>Indicator B (optional, to compare)</span>${picker("b", saved.b, true)}</label>
        <label class="field"><span>Aggregation B</span><select name="agg_b">${["mean", "sum", "median", "min", "max", "count"].map(a => `<option ${a === (saved.agg_b || "mean") ? "selected" : ""}>${a}</option>`).join("")}</select></label>
        <label class="field"><span>Time slice</span><select name="time"><option value="">all rows (no slice)</option>${slices.map(s => `<option value="${esc(sliceLabel(s))}" ${sliceLabel(s) === timeChoice ? "selected" : ""}>${esc(sliceLabel(s))}</option>`).join("")}</select></label>
        <label class="field"><span>Level</span><select name="level"><option value="state">state</option><option value="district" ${saved.level === "district" ? "selected" : ""}>district</option></select></label>
        <label class="field"><span>Only this state (district level)</span>${stateValues.length
          ? `<select name="state"><option value="">all states</option>${stateValues.map(v => `<option ${v === saved.state ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>`
          : `<input name="state" value="${esc(saved.state || "")}" placeholder="e.g. Bihar">`}</label>
      </div>
      <p class="small muted">${fmt(numeric.length)} figures have values in survey ${sid}'s merged data. Pick one as Indicator A; add B to compare. Use <b>sum</b> for counts (e.g. ABHAs created), <b>mean</b> for rates.</p>
      <button class="primary">Show</button></form></div>
    <div id="dbout"></div>`;
  $("#dbf").onsubmit = async e => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    save(`ui.dash.${sid}`, f);
    const out = $("#dbout");
    if (!f.a) { out.innerHTML = errorBox("Choose Indicator A."); return; }
    const kpis = [{ id: "A", aggregation: f.agg_a, numerator: f.a }];
    if (f.b) kpis.push({ id: "B", aggregation: f.agg_b, numerator: f.b });
    const body = { survey_id: sid, kpis, sources: cfg.sources, dimensions: cfg.dimensions, group_by: [f.level] };
    if (f.time !== "") body.time = slices.find(s => sliceLabel(s) === f.time);
    if (f.level === "district" && f.state) body.filters = { state: [f.state] };
    out.innerHTML = `<div class="notice info">Calculating…</div>`;
    try {
      const r = await api("POST", "/kpi/aggregate", { body });
      drawDashboard(out, r, { ...f, a_label: label(f.a), b_label: f.b ? label(f.b) : "" });
      const empty = id => !(r.overall?.[id]?.reporting) && !(r.state_values?.[id]?.groups || []).length;
      const none = [["A", f.a], ["B", f.b]].filter(([id, c]) => c && empty(id)).map(([, c]) => `<b>${esc(label(c))}</b>`);
      if (none.length && f.time !== "") out.insertAdjacentHTML("afterbegin",
        `<div class="notice warn">No values for ${none.join(" or ")} in <b>${esc(f.time)}</b>${f.state && f.level === "district" ? ` for ${esc(f.state)}` : ""}. This figure may belong to another year: try another <b>Time slice</b>.</div>`);
    } catch (err) {
      out.innerHTML = /vary over/.test(String(err.message || err)) && f.time === ""
        ? `<div class="notice warn">These figures change from year to year, so they can't be added up across years. Choose a <b>Time slice</b> and press Show again.</div>`
        : errorBox(err);
    }
  };
};

function drawDashboard(out, r, f) {
  const byName = new Map();
  (r.groups || []).forEach(g => {
    const name = Object.values(g.key || {}).join(" · ") || "—";
    byName.set(name, { name, a: g.kpis?.A?.value ?? null, b: g.kpis?.B?.value ?? null,
                       ra: g.kpis?.A?.reporting, rb: g.kpis?.B?.reporting });
  });
  // A live feed's own state figures (never summed from districts) come back under state_values.
  const sv = r.state_values || {};
  const ov = { ...(r.overall || {}) };
  const notes = {};
  for (const id of ["A", "B"]) {
    const s = sv[id];
    if (!s) continue;
    ov[id] = { value: s.overall?.value ?? null, reporting: (s.groups || []).length || null };
    notes[id] = s.groups === null ? (s.note || "state level only") : `the source's own state figures, ${s.year || ""}${s.overall?.note ? " · India = " + s.overall.note : ""}`;
    (s.groups || []).forEach(g => {
      const row = byName.get(g.state_name) || { name: g.state_name, a: null, b: null };
      row[id.toLowerCase()] = g.value; row["r" + id.toLowerCase()] = "state figure";
      byName.set(g.state_name, row);
    });
  }
  const groups = [...byName.values()].filter(g => g.a !== null || g.b !== null)
    .sort((x, y) => (y.a ?? -Infinity) - (x.a ?? -Infinity));
  const max = Math.max(1e-9, ...groups.flatMap(g => [g.a ?? 0, g.b ?? 0]));
  const csv = () => {
    const q = v => `"${String(v || "").replace(/"/g, '""')}"`;
    const lines = [["place", q(f.a_label || f.a), q(f.b_label || f.b)].join(","), ...groups.map(g => [`"${g.name.replace(/"/g, '""')}"`, g.a ?? "", g.b ?? ""].join(","))];
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" }));
    a.download = "dashboard.csv"; a.click();
  };
  out.innerHTML = `
    <div class="kpi-cards" style="margin-bottom:12px">
      <div class="kpi-card"><div class="small muted">A · ${esc(f.agg_a)} · ${fmt(ov.A?.reporting)} places reporting</div><b class="small" title="${esc(f.a)}">${esc(f.a_label || f.a)}</b><div class="val">${fmt(ov.A?.value)}</div>${notes.A ? `<div class="small muted">${esc(notes.A)}</div>` : ""}</div>
      ${f.b ? `<div class="kpi-card"><div class="small muted">B · ${esc(f.agg_b)} · ${fmt(ov.B?.reporting)} places reporting</div><b class="small" title="${esc(f.b)}">${esc(f.b_label || f.b)}</b><div class="val" style="color:#d97706">${fmt(ov.B?.value)}</div>${notes.B ? `<div class="small muted">${esc(notes.B)}</div>` : ""}</div>` : ""}
      <div class="kpi-card"><div class="small muted">Rows used</div><div class="val">${fmt(r.rows_matched)}</div><div class="small muted">${esc(r.time ? Object.values(r.time).join(" · ") : "all rows, no time slice")}</div></div>
    </div>
    <div class="card"><h2>By ${esc(f.level)} <span class="muted small">(${groups.length}, sorted by A)</span> <button class="link" id="csv">Export CSV</button></h2>
      <div class="bars">${groups.map(g => `<div class="bar-row"><div title="${esc(g.name)}">${esc(g.name.slice(0, 32))}</div>
        <div><div class="track"><div class="fill" style="width:${Math.max(0, 100 * (g.a ?? 0) / max)}%"></div></div>
          ${f.b ? `<div class="track" style="margin-top:2px"><div class="fill b" style="width:${Math.max(0, 100 * (g.b ?? 0) / max)}%"></div></div>` : ""}</div>
        <div class="num small">${fmt(g.a)}${f.b ? `<br><span style="color:#d97706">${fmt(g.b)}</span>` : ""}</div></div>`).join("")}</div>
    </div>
    <div class="card"><h2>Table</h2>${dataTable(groups.map(g => ({ place: g.name, A: g.a, "A reporting": g.ra, ...(f.b ? { B: g.b, "B reporting": g.rb } : {}) })))}</div>
    <details><summary>Full reply</summary>${jsonBlock(r)}</details>`;
  $("#csv").onclick = csv;
}

/* A card's tiny line of values, in the given order (no calculation). */
function sparkSvg(points, colour) {
  const vals = points.map(p => p.value).filter(v => typeof v === "number");
  if (vals.length < 2) return "";
  const lo = Math.min(...vals), hi = Math.max(...vals), span = hi - lo || 1;
  const xy = vals.map((v, i) => `${(i / (vals.length - 1)) * 120},${22 - ((v - lo) / span) * 20}`).join(" ");
  return `<svg width="120" height="24" class="spark"><polyline fill="none" stroke="${colour}" stroke-width="1.5" points="${xy}"/></svg>`;
}

/* Report page: the Dashboard's filters + places + a design → one PDF per place (backend job),
 * then the survey's reports list with Download (opens in a new tab). Share is the portal's. */
pages.report = async () => {
  const sid = currentSurvey();
  main().innerHTML = `<h1>Reports</h1><p class="muted">Survey <b>${sid}</b>. Pick the Dashboard's filters, places and a design, then generate one PDF per place.
    Every number comes from the same calculation as the Dashboard (no AI). <a href="#/merge">Merge Data</a> first.</p><div id="rp">Loading…</div>
    <div id="rjob"></div><div id="rlist"></div>`;
  const saved = load(`ui.report2.${sid}`, {});
  let opts, designs;
  const filtersFor = (extra = {}) => api("GET", `/dashboards/${sid}/filters`, { query: { ...extra } });
  try {
    [opts, designs] = await Promise.all([filtersFor({ period: saved.period, theme: saved.theme }), api("GET", "/dashboard-report/designs")]);
  } catch (err) {
    $("#rp").innerHTML = err.status === 404 ? `<div class="notice warn">${esc(err.message)}</div>` : errorBox(err); return;
  }
  const d = opts.defaults;
  const opt = (list, value, label = x => x.label || x.name, key = x => x.key || x.id || x.name) =>
    list.map(x => `<option value="${esc(key(x))}" ${key(x) === value ? "selected" : ""}>${esc(label(x))}</option>`).join("");
  const design = saved.design || designs[designs.length - 1].key;
  $("#rp").innerHTML = `
    <div class="card"><form id="rf">
      <div class="grid">
        <label class="field"><span>Period</span><select name="period">${opt(opts.periods, d.period)}</select></label>
        <label class="field"><span>Theme</span><select name="theme"><option value="">All themes</option>${opt(opts.themes, d.theme || "", t => `${t.name} (${t.count})`)}</select></label>
        <label class="field"><span>Main indicator</span><select name="indicator"><option value="">Default</option>${opt(opts.indicators, saved.indicator || "")}</select></label>
        ${opts.levels.length > 1 ? `<label class="field"><span>All India shows</span><select name="level">${opt(opts.levels.map(l => ({ key: l, label: l + "s" })), saved.level || d.level)}</select></label>` : ""}
        <label class="field"><span>Survey name (cover)</span><input name="survey_name" value="${esc(saved.survey_name || "")}" placeholder="Survey ${sid}"></label>
        <label class="field"><span>Language</span><select name="language">${opt(opts.languages || [{ code: "en", name: "English" }], saved.language || "en", l => l.english_name && l.english_name !== l.name ? `${l.name} (${l.english_name})` : l.name, l => l.code)}</select></label>
      </div>
      ${(opts.languages || []).length < 2 ? `<p class="muted small">Hindi appears here once the server has <code>GOOGLE_TRANSLATE_API_KEY</code> (or <code>SARVAM_API_KEY</code>) and the report_translations migration is applied.</p>` : ""}
      <h3>Places</h3>
      <label class="check"><input type="checkbox" name="india" ${saved.india ? "checked" : ""}> All India</label>
      <label class="check"><input type="checkbox" name="all_states" ${saved.all_states ? "checked" : ""}> Every state (${opts.states.length})</label>
      <div class="cols-pick" style="margin-top:6px">${opts.states.map(s => `<label class="check"><input type="checkbox" name="state" value="${esc(s.name)}" ${(saved.states || []).includes(s.name) ? "checked" : ""}>${esc(s.name)}</label>`).join("")}</div>
      <label class="field" style="margin-top:8px"><span>Districts of</span><select name="dstate"><option value="">—</option>${opt(opts.states, "", s => s.name, s => s.name)}</select></label>
      <div id="dpick" class="cols-pick"></div>
      <h3>Design</h3>
      <div class="row">${designs.map(x => `<label class="check" style="margin-right:14px;flex-direction:column;align-items:flex-start"><span>
        <input type="radio" name="design" value="${esc(x.key)}" ${x.key === design ? "checked" : ""}>
        ${x.colours.map(c => `<span style="display:inline-block;width:12px;height:12px;background:${esc(c)};margin-right:1px"></span>`).join("")} ${esc(x.label)}</span>
        ${(x.previews && (x.previews.cover || x.previews.page)) ? `<span style="display:flex;gap:4px;margin-top:4px">${["cover", "page"].filter(w => x.previews[w]).map(w => `<a href="${esc(x.previews[w])}" target="_blank" rel="noopener"><img src="${esc(x.previews[w])}" alt="${esc(x.label)} ${w}" style="width:90px;border:1px solid #ccc"></a>`).join("")}</span>` : ""}</label>`).join("")}</div>
      <p class="row" style="margin-top:10px"><button class="primary">Generate PDFs</button></p>
    </form></div>`;
  const form = $("#rf");
  form.theme.onchange = async () => {   // a theme narrows the indicator list
    try {
      const o = await filtersFor({ period: form.period.value, theme: form.theme.value });
      form.indicator.innerHTML = `<option value="">Default</option>${opt(o.indicators, "")}`;
    } catch (err) { toast(err.message, true); }
  };
  form.dstate.onchange = async () => {
    const st = form.dstate.value;
    if (!st) { $("#dpick").innerHTML = ""; return; }
    try {
      const o = await filtersFor({ period: form.period.value, state: st });
      $("#dpick").innerHTML = o.districts.map(x => `<label class="check"><input type="checkbox" name="district" data-state="${esc(st)}" value="${esc(x.name)}">${esc(x.name)}</label>`).join("") || `<span class="muted small">No districts with values.</span>`;
    } catch (err) { toast(err.message, true); }
  };
  form.onsubmit = async e => {
    e.preventDefault();
    const f = {
      period: form.period.value, theme: form.theme.value, indicator: form.indicator.value, level: form.level ? form.level.value : "",
      survey_name: form.survey_name.value.trim(), india: form.india.checked, all_states: form.all_states.checked,
      states: $$("input[name=state]:checked", form).map(x => x.value), design: form.design.value,
      language: form.language.value,
    };
    save(`ui.report2.${sid}`, f);
    const places = [...(f.india ? [{ state: "All India" }] : []), ...f.states.map(s => ({ state: s })),
      ...$$("input[name=district]:checked", form).map(x => ({ state: x.dataset.state, district: x.value }))];
    if (!places.length && !f.all_states) { toast("Pick at least one place.", true); return; }
    const body = { survey_id: sid, places, all_states: f.all_states, design: f.design,
      survey_name: f.survey_name || null, language: f.language || "en",
      filters: { period: f.period, theme: f.theme || null, indicator: f.indicator || null, level: f.level || null } };
    try {
      const r = await api("POST", "/dashboard-report/reports", { body });
      followReportJob(r.job_id, sid);
    } catch (err) { $("#rjob").innerHTML = errorBox(err); }
  };
  reportList(sid);
};

function reportFiles(files) {
  return `<table><thead><tr><th>Place</th><th>Status</th><th>Period</th><th>Pages</th><th></th></tr></thead><tbody>${files.map(f => `<tr>
    <td>${esc(f.place)}${f.layout === "simple" ? ` <span class="tag" title="Printed without the report browser">simple layout</span>` : ""}${f.language && f.language !== "en" ? ` <span class="tag">${esc(f.language)}</span>` : ""}${f.kept_english ? ` <span class="small muted" title="Texts whose translation failed the number check stay in English">${f.kept_english} kept in English</span>` : ""}</td>
    <td>${statusBadge(f.status)}${f.error ? ` <span class="small" style="color:var(--bad)">${esc(f.error)}</span>` : ""}</td>
    <td class="small">${esc(f.period || "")}</td><td class="small">${f.pages || ""}</td>
    <td>${f.url ? `<a target="_blank" rel="noopener" href="${esc(f.url)}">Download</a> · ` : ""}
      <button class="link" disabled title="Sharing is done in the portal">Share</button></td></tr>`).join("")}</tbody></table>`;
}

async function reportList(sid) {
  const box = $("#rlist");
  if (!box) return;
  try {
    const { reports } = await api("GET", "/dashboard-report/reports", { query: { survey_id: sid } });
    box.innerHTML = `<div class="card"><h2>Reports of this survey <span class="muted small">newest first</span></h2>${reports.length ? reports.map(r => `
      <h3 class="small">${esc((r.created_at || "").replace("T", " ").slice(0, 16))} · ${esc(r.design || "classic")}${r.language && r.language !== "en" ? ` · ${esc(r.language)}` : ""}
        ${r.filters && r.filters.theme ? ` · ${esc(r.filters.theme)}` : ""} ${statusBadge(r.status)}
        ${r.zip_url ? `<a class="small" href="${esc(r.zip_url)}" style="margin-left:8px">Download all (zip)</a>` : ""}</h3>
      ${reportFiles(r.files || [])}`).join("") : `<p class="muted">No reports yet.</p>`}</div>`;
  } catch (err) { box.innerHTML = errorBox(err); }
}

async function followReportJob(jobId, sid) {
  const box = $("#rjob");
  const token = pollToken;
  for (;;) {
    let r;
    try { r = await api("GET", `/dashboard-report/reports/${jobId}`); } catch (err) { box.innerHTML = errorBox(err); return; }
    if (token !== pollToken) return;
    box.innerHTML = `<div class="card"><h2>Generating ${statusBadge(r.status)} <span class="muted small">${esc(r.progress || "")}</span></h2>
      ${r.error ? errorBox(r.error) : ""}${reportFiles(r.files || [])}</div>`;
    if (DONE.has(r.status)) { reportList(sid); return; }
    await new Promise(res => setTimeout(res, 1500));
    if (token !== pollToken) return;
  }
}

/* ---------- user (refresh, assistant) ---------- */

// Partners are not exposed for now: the backend treats every request as Nimbli's.
function userId() { return load("ui.user", "local-tester") || "local-tester"; }
function pq(extra = {}) { return { ...extra }; }
function withQuery(path, query) {
  const qs = new URLSearchParams(Object.entries(query).filter(([, v]) => v !== "" && v != null)).toString();
  return qs ? `${path}?${qs}` : path;
}
function tableHint(err) {
  return err.status === 500 ? `<p class="small muted">A 500 here usually means the new tables don't exist yet: apply the migrations
    (<code>venv/bin/alembic upgrade head</code>) and restart the server.</p>` : "";
}

/* Tiny Markdown for assistant replies: tables, **bold**, `code`, line breaks. */
function inlineMd(s) {
  return esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, "<code>$1</code>");
}
function md(text) {
  const out = [];
  let table = [];
  const flush = () => {
    if (!table.length) return;
    const rows = table.filter(r => !/^[\s|:-]+$/.test(r))  // drop the |---|---| line
      .map(r => r.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim()));
    const [head, ...body] = rows;
    out.push(`<div class="table-wrap"><table><thead><tr>${head.map(c => `<th>${inlineMd(c)}</th>`).join("")}</tr></thead>
      <tbody>${body.map(r => `<tr>${r.map(c => `<td>${inlineMd(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
    table = [];
  };
  for (const line of String(text || "").split("\n")) {
    if (line.trim().startsWith("|")) { table.push(line); continue; }
    flush();
    out.push(line.trim() ? `<div>${inlineMd(line)}</div>` : "<br>");
  }
  flush();
  return out.join("");
}

/* 7. Auto refresh (scheduled ETL workflow for the survey) */
const RUN_LIVE = new Set(["queued", "running"]);
const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

function scheduleText(s) {
  if (!s || s.kind === "manual") return "Manual only (no schedule)";
  const at = s.time ? ` at ${s.time} IST` : "";
  return s.kind === "weekly" ? `Weekly on ${WEEKDAYS[s.weekday ?? 0]}${at}` : `Daily${at}`;
}

function scheduleFields(s = {}) {
  return `<label class="field"><span>Schedule</span><select name="kind">
      ${["daily", "weekly", "manual"].map(k => `<option ${s.kind === k ? "selected" : ""}>${k}</option>`).join("")}</select></label>
    <label class="field"><span>Time (IST, HH:MM; empty = auto 01:00–05:00)</span><input name="time" placeholder="02:30" value="${esc(s.time || "")}"></label>
    <label class="field"><span>Weekday (weekly only)</span><select name="weekday">
      ${WEEKDAYS.map((d, i) => `<option value="${i}" ${Number(s.weekday ?? 0) === i ? "selected" : ""}>${d}</option>`).join("")}</select></label>`;
}

function readSchedule(form) {
  const f = new FormData(form);
  const kind = f.get("kind");
  return { kind, time: String(f.get("time") || "").trim() || null,
           weekday: kind === "weekly" ? Number(f.get("weekday")) : null };
}

function blankSetup(sid) {
  return {
    draft: {
      type: "etl_refresh", survey_id: sid, name: `Survey ${sid}`,
      config: { survey_id: sid, sources: [
        { kind: "fetch", key: "census", label: "Census 2011", refresh: "once",
          request: { survey_id: sid, type: "api", url: "https://censusindia.gov.in/nada/index.php/api/" } },
        { kind: "fetch", key: "hmis", label: "HMIS", refresh: "recent_years", recent_years: 2,
          request: { survey_id: sid, type: "api", url: "https://hmis.mohfw.gov.in/" } },
      ] },
    },
    source_state: {},
  };
}

pages.refresh = async (params) => {
  const sid = currentSurvey();
  let list;
  try { list = await api("GET", "/workflows", { query: pq({ survey_id: sid }) }); }
  catch (err) { main().innerHTML = `<h1>Auto refresh</h1>${errorBox(err)}${tableHint(err)}`; return; }
  if (!list.length) return drawNoWorkflow(sid);
  return drawWorkflow(list[0].id, params.get("run"));
};

function drawNoWorkflow(sid) {
  main().innerHTML = `
    <h1>Auto refresh</h1>
    <p class="muted">Survey <b>${sid}</b>. No automatic refresh is set up for this survey yet.</p>
    <div class="card">
      <h2>1. Start from a draft</h2>
      <p class="small muted">"From past fetches" reads this survey's earlier Fetch Data jobs (fetch some sources first).
        "Blank" starts with Census + HMIS. Either way you can edit the JSON before saving.</p>
      <div class="row"><button class="primary" id="adopt">Draft from past fetches</button><button id="blank">Blank Census + HMIS</button></div>
      <h2 style="margin-top:14px">2. Check the setup</h2>
      <textarea id="setup" rows="18" style="width:100%" placeholder="The draft appears here"></textarea>
      <h2 style="margin-top:14px">3. Schedule and save</h2>
      <form id="save-wf" class="row">${scheduleFields({ kind: "daily" })}<button class="primary">Save refresh</button></form>
      <p class="small muted">Saving checks the setup (two sources at least, one Census, HMIS can't be "every_run", website tables mergeable…) and shows what is wrong.</p>
    </div>`;
  const setText = obj => { $("#setup").value = JSON.stringify(obj, null, 2); };
  $("#blank").onclick = () => setText(blankSetup(sid));
  $("#adopt").onclick = async () => {
    try { setText(await api("POST", "/workflows/etl_refresh/adopt", { query: pq({ survey_id: sid }) })); toast("Draft ready — check it below."); }
    catch (err) { toast(err.message, true); }
  };
  $("#save-wf").onsubmit = async e => {
    e.preventDefault();
    let parsed;
    try { parsed = JSON.parse($("#setup").value); } catch { return toast("The setup is not valid JSON.", true); }
    const draft = parsed.draft || parsed;
    const body = { ...draft, schedule: readSchedule(e.target), source_state: parsed.source_state || draft.source_state || null };
    try { await api("POST", "/workflows", { query: pq(), body }); toast("Refresh saved."); route(); }
    catch (err) { toast(err.message, true); }
  };
}

async function drawWorkflow(id, runId) {
  const wf = await api("GET", `/workflows/${id}`, { query: pq() });
  const state = wf.source_state || {};
  const howOften = (refresh, years) => refresh === "once" ? "Only once"
    : refresh === "every_run" ? "Every run" : `Latest ${years ?? 2} years, every run`;
  const what = s => s.kind === "web" ? `${s.tables.length} table${s.tables.length === 1 ? "" : "s"}: ${s.tables.map(t => t.name).slice(0, 4).join(", ")}${s.tables.length > 4 ? "…" : ""}` : (s.request?.url || "");
  const sourceRows = (wf.config.sources || []).map(s => `<tr>
    <td><b>${esc(s.label)}</b><div class="small muted">${esc(what(s))}</div></td>
    <td>${esc(howOften(s.refresh, s.recent_years))}</td>
    <td>${when(state[s.key]?.last_fetched_at)}</td><td>${esc(state[s.key]?.last_status || "—")}</td>
    <td><button class="link" data-remove="${esc(s.key)}" data-label="${esc(s.label)}">Remove</button></td></tr>`).join("");
  let available = [];
  try { available = (await api("GET", `/workflows/${id}/sources/available`, { query: pq() })).available || []; } catch { /* older server */ }
  const availableRows = available.map(a => `<tr>
    <td><b>${esc(a.adds_to ? a.tables.join(", ") : a.label)}</b><div class="small muted">${esc(a.adds_to
      ? `new figure${a.tables.length === 1 ? "" : "s"} for ${a.label}` : (a.tables.length ? a.tables.join(", ") : a.address || ""))}</div></td>
    <td>${a.adds_to ? "Same as " + esc(a.label) : a.options.length > 1
      ? `<select data-refresh="${esc(a.key)}">${a.options.map(o => `<option value="${o.refresh}" ${o.refresh === a.refresh ? "selected" : ""}>${esc(o.refresh === "recent_years" ? howOften(o.refresh, a.recent_years) : o.label)}</option>`).join("")}</select>`
      : esc(howOften(a.refresh, a.recent_years))}</td>
    <td>${a.last_fetched_at ? when(a.last_fetched_at) : "—"}</td>
    <td><button data-add="${esc(a.key)}">Add now</button></td></tr>`).join("");
  main().innerHTML = `
    <h1>Auto refresh</h1>
    <p class="muted">Survey <b>${wf.survey_id}</b>.
      Each run: fetch → clean/master → merge → KPIs → compare with last run → PDF report.</p>
    <div class="card">
      <h2>${esc(wf.name)} ${wf.enabled ? statusBadge("enabled") : '<span class="badge">disabled</span>'} <span class="small muted">id ${esc(wf.id)} · version ${wf.version}</span></h2>
      <p>${esc(scheduleText(wf.schedule))} · next run: <b>${when(wf.next_run_at)}</b>
        · dashboard built from merge dataset: <code>${esc(wf.current_merge_dataset_id || "none yet")}</code></p>
      <div class="row">
        <button class="primary" id="run-now">Run now</button>
        <button id="toggle">${wf.enabled ? "Disable" : "Enable"}</button>
        <button id="edit-setup">Edit setup (JSON)</button>
        <button id="reload">Reload</button>
      </div>
      <form id="sched" class="row" style="margin-top:10px">${scheduleFields(wf.schedule)}<button>Change schedule</button></form>
      <p class="small muted">The scheduler checks every minute (it is off when <code>PLATFORM_WORKFLOW_SCHEDULER_ENABLED=false</code>).
        To test a scheduled run, set the time a couple of minutes ahead in IST and wait.</p>
    </div>
    <div class="card"><h2>Sources in this refresh</h2>
      <table><thead><tr><th>Source</th><th>How often</th><th>Last fetched</th><th>Last status</th><th></th></tr></thead><tbody>${sourceRows}</tbody></table>
      <p class="small muted">Remove stops refreshing a source; its data already stored is kept, and it isn't added back by itself.</p></div>
    <div class="card"><h2>New in this survey</h2>${available.length
      ? `<p class="small">Fetched or saved into survey ${wf.survey_id} since this refresh was set up. <b>The next run adds them by itself</b> and refreshes them from then on; <b>Add now</b> does it straight away.</p>
        <table><thead><tr><th>Source</th><th>How often</th><th>Fetched</th><th></th></tr></thead><tbody>${availableRows}</tbody></table>`
      : `<p class="small muted">Nothing new. To add a source, fetch it into survey ${wf.survey_id} (Fetch Data or Website searches), then Clean and Master; the next run adds it to this refresh.</p>`}</div>
    <div class="card"><h2>Runs</h2><div id="runs">Loading…</div></div>
    <div class="card" id="run-card" hidden><h2>Run <span id="run-title"></span></h2><div id="run-detail"></div></div>
    <div class="card"><h2>KPI history <span class="small muted">(metric snapshots, per period, never summed across periods)</span></h2>
      <form id="snap" class="row">
        <label class="field"><span>Level</span><select name="group_level"><option>india</option><option>state</option><option>district</option><option value="">any</option></select></label>
        <label class="field"><span>Metric key (optional)</span><input name="metric_key" placeholder="KPI-01"></label>
        <label class="field"><span>Period (optional)</span><input name="period"></label>
        <label class="field"><span>Run id (empty = latest)</span><input name="run_id"></label>
        <button>Show</button>
      </form><div id="snaps"></div></div>`;

  $("#reload").onclick = () => route();
  $$("[data-remove]").forEach(b => b.onclick = async () => {
    if (!confirm(`Stop refreshing "${b.dataset.label}"? Its data already stored is kept.`)) return;
    try { await api("DELETE", `/workflows/${id}/sources/${encodeURIComponent(b.dataset.remove)}`, { query: pq() }); toast("Removed from the refresh."); route(); }
    catch (err) { toast(err.message, true); }
  });
  $$("[data-add]").forEach(b => b.onclick = async () => {
    const pick = $(`[data-refresh="${CSS.escape(b.dataset.add)}"]`);
    const body = { key: b.dataset.add, ...(pick ? { refresh: pick.value } : {}) };
    b.disabled = true;
    try { await api("POST", `/workflows/${id}/sources`, { query: pq(), body }); toast("Added to the refresh."); route(); }
    catch (err) { b.disabled = false; toast(err.message, true); }
  });
  $("#run-now").onclick = async () => {
    try {
      const r = await api("POST", `/workflows/${id}/run`, { query: pq() });
      toast(`Run ${r.run_id} started.`);
      showRun(r.run_id, id);
    } catch (err) { toast(err.message, true); }
  };
  $("#toggle").onclick = async () => {
    try { await api("PUT", `/workflows/${id}`, { query: pq(), body: { enabled: !wf.enabled } }); route(); }
    catch (err) { toast(err.message, true); }
  };
  $("#sched").onsubmit = async e => {
    e.preventDefault();
    try { await api("PUT", `/workflows/${id}`, { query: pq(), body: { schedule: readSchedule(e.target) } }); toast("Schedule changed."); route(); }
    catch (err) { toast(err.message, true); }
  };
  $("#edit-setup").onclick = () => {
    const m = modal(`<h2>Edit setup</h2><p class="small muted">The sources and their refresh policy. Saving bumps the version
      (agent proposals made before it are then refused).</p>
      <textarea id="cfg" rows="20" style="width:100%">${esc(JSON.stringify(wf.config, null, 2))}</textarea>
      <div class="row" style="margin-top:8px"><button class="primary" id="cfg-save">Save</button><button data-close>Cancel</button></div>`);
    $("#cfg-save", m).onclick = async () => {
      let config;
      try { config = JSON.parse($("#cfg", m).value); } catch { return toast("Not valid JSON.", true); }
      try { await api("PUT", `/workflows/${id}`, { query: pq(), body: { config } }); m.remove(); toast("Setup saved."); route(); }
      catch (err) { toast(err.message, true); }
    };
  };
  $("#snap").onsubmit = async e => {
    e.preventDefault();
    const q = Object.fromEntries(new FormData(e.target));
    const box = $("#snaps");
    box.textContent = "Loading…";
    try {
      const rows = await api("GET", `/workflows/${id}/snapshots`, { query: pq(q) });
      box.innerHTML = `<p class="small muted">${rows.length} values.</p>` + dataTable(rows.slice(0, 1000).map(r => ({
        metric: r.metric_name, key: r.metric_key, level: r.group_level, place: r.group_label || r.group_key || "India",
        period: r.period, value: r.value, unit: r.unit || "", source: r.source, run: r.run_id })));
    } catch (err) { box.innerHTML = errorBox(err); }
  };

  const token = pollToken;
  const refreshRuns = async () => {
    const runs = await api("GET", `/workflows/${id}/runs`, { query: pq({ limit: 20 }) });
    $("#runs").innerHTML = runs.length ? `<div class="table-wrap"><table><thead><tr>
        <th>Created</th><th>Trigger</th><th>Status</th><th>Version</th><th>Finished</th><th>Result</th><th></th></tr></thead>
      <tbody>${runs.map(r => `<tr><td>${when(r.created_at)}</td><td>${esc(r.trigger)}</td><td>${statusBadge(r.status)}</td>
        <td>${r.workflow_version}</td><td>${when(r.finished_at)}</td>
        <td class="wrap small">${esc(r.error || runSummaryLine(r.summary))}</td>
        <td><button class="link" data-run="${r.id}">Details</button>
          ${r.report_path ? `<a target="_blank" rel="noopener" href="${esc(withQuery(`/workflows/runs/${r.id}/report.pdf`, pq()))}">PDF</a>` : ""}</td></tr>`).join("")}</tbody></table></div>`
      : '<p class="muted">No runs yet. Press "Run now".</p>';
    $$("[data-run]").forEach(b => b.onclick = () => showRun(b.dataset.run, id));
    return runs;
  };
  const runs = await refreshRuns();
  if (runId) showRun(runId, id);
  else if (runs[0] && RUN_LIVE.has(runs[0].status)) showRun(runs[0].id, id);
  // Keep the runs list fresh while something is going.
  (async () => {
    while (token === pollToken) {
      await new Promise(r => setTimeout(r, 4000));
      if (token !== pollToken) return;
      try { const rs = await refreshRuns(); if (!rs.some(r => RUN_LIVE.has(r.status))) return; } catch { return; }
    }
  })();
}

function runSummaryLine(sum) {
  if (!sum) return "";
  const bits = [sum.first_run ? "First refresh" : "Compared with the previous run"];
  if (sum.latest_period) bits.push(`latest period ${sum.latest_period}`);
  if (sum.new_periods?.length) bits.push(`new: ${sum.new_periods.join(", ")}`);
  if (sum.kpi_changes?.length) bits.push(`${sum.kpi_changes.length} KPI changes`);
  if (sum.findings?.length) bits.push(`${sum.findings.length} findings`);
  return bits.join(" · ");
}

async function showRun(runId, workflowId) {
  const token = pollToken;
  $("#run-card").hidden = false;
  $("#run-title").innerHTML = `<code>${esc(runId)}</code>`;
  for (;;) {
    let run;
    try { run = await api("GET", `/workflows/runs/${runId}`, { query: pq() }); }
    catch (err) { $("#run-detail").innerHTML = errorBox(err); return; }
    if (token !== pollToken) return;
    const steps = run.steps.map(s => {
      const secs = s.started_at && s.finished_at ? Math.round((new Date(s.finished_at) - new Date(s.started_at)) / 1000) + " s" : "";
      return `<tr><td>${s.position + 1}</td><td>${esc(s.name)}</td><td>${statusBadge(s.status)}</td><td>${secs}</td>
        <td class="wrap small">${esc(s.error || "")}${(s.warnings || []).map(w => `<div class="badge warn">${esc(typeof w === "string" ? w : JSON.stringify(w))}</div>`).join(" ")}</td>
        <td>${s.result ? `<details><summary>result</summary>${jsonBlock(s.result)}</details>` : ""}</td></tr>`;
    }).join("");
    $("#run-detail").innerHTML = `
      <p>${statusBadge(run.status)} · ${esc(run.trigger)} · version ${run.workflow_version} · started ${when(run.started_at)} · finished ${when(run.finished_at)}
        ${run.report_path ? ` · <a target="_blank" rel="noopener" href="${esc(withQuery(`/workflows/runs/${run.id}/report.pdf`, pq()))}">Open PDF report</a>` : ""}</p>
      ${run.error ? `<div class="notice bad">${esc(run.error)}</div>` : ""}
      ${steps ? `<div class="table-wrap"><table><thead><tr><th>#</th><th>Step</th><th>Status</th><th>Took</th><th>Error / warnings</th><th></th></tr></thead><tbody>${steps}</tbody></table></div>` : '<p class="muted">Waiting for the first step…</p>'}
      ${run.summary ? `<details><summary>Run summary</summary>${jsonBlock(run.summary)}</details>` : ""}
      <details><summary>State passed between steps</summary>${jsonBlock(run.state)}</details>`;
    if (!RUN_LIVE.has(run.status)) return run;
    await new Promise(r => setTimeout(r, 2000));
    if (token !== pollToken) return;
  }
}

/* 8. Assistant (chat) */
function convoKey() { return `ui.convo.nimbli.${userId()}.${currentSurvey()}`; }

const EXAMPLES = [
  "What's new since the last refresh?",
  "Show the last 5 refresh runs and how they went.",
  "What was the total for institutional deliveries two years ago, by state?",
  "Which sources does this survey use and when were they last fetched?",
  "Set up an automatic refresh for this survey.",
  "Run the refresh now.",
  "Change the schedule to weekly on Monday at 02:00.",
];

pages.assistant = async () => {
  const sid = currentSurvey();
  main().innerHTML = `
    <h1>Ask Nima</h1>
    <p class="muted">Nima answers questions about survey <b>${sid}</b> from its merged data. Every number in a reply is
      checked against that data, and a proposed change does nothing until someone presses Approve.
      Each message calls the model (gpt-oss-120b on Bedrock).</p>
    <div class="card chat">
      <div id="chatlog" class="chatlog"><p class="muted">Loading…</p></div>
      <form id="chatform" class="chat-input">
        <textarea name="m" rows="2" placeholder="Ask about this survey… (Enter sends, Shift+Enter for a new line)" required maxlength="4000"></textarea>
        <button class="primary" id="send">Send</button>
      </form>
      <div class="chips">${EXAMPLES.map(x => `<button class="chip" type="button">${esc(x)}</button>`).join("")}</div>
    </div>
    <div class="card"><h2>Tools</h2>
      <div class="row"><button id="new-convo">New conversation</button>
        <button id="reindex">Re-index search (indicators + sources)</button>
        <span class="small muted" id="convo-id"></span></div>
      <p class="small muted">Re-index once after applying the migrations so the assistant can search indicator and source names.
        Per-survey column and run lists are indexed after each refresh run.</p>
    </div>`;
  const log = $("#chatlog");
  const token = pollToken;
  const setConvo = id => { save(convoKey(), id || ""); $("#convo-id").textContent = id ? `conversation ${id}` : "new conversation"; };
  const add = html => { const d = document.createElement("div"); d.innerHTML = html; log.appendChild(d.firstElementChild); log.scrollTop = log.scrollHeight; return log.lastElementChild; };
  const bubble = (role, inner) => add(`<div class="msg ${role}"><div class="who">${role === "user" ? "You" : "Nima"}</div><div class="body">${inner}</div></div>`);

  const actionCard = (pa, holder) => {
    const card = document.createElement("div");
    card.className = "action";
    card.innerHTML = `<b>Proposed change</b> <span class="badge warn">pending</span><div>${esc(pa.summary)}</div>
      ${pa.preview ? `<details><summary>Preview</summary>${jsonBlock(pa.preview)}</details>` : ""}
      <div class="row" style="margin-top:6px"><button class="primary" data-a="approve">Approve</button><button data-a="reject">Reject</button></div>
      <div class="outcome"></div>`;
    card.onclick = async e => {
      const what = e.target.dataset.a;
      if (!what) return;
      $$("button", card).forEach(b => { b.disabled = true; });
      try {
        const r = await api("POST", `/agent/actions/${pa.id}/${what}`, { query: pq({ user_id: userId() }) });
        $(".badge", card).outerHTML = statusBadge(r.status);
        $(".outcome", card).innerHTML = (r.error ? `<div class="notice bad">${esc(r.error)}</div>` : "")
          + (r.result ? `<details open><summary>Result</summary>${jsonBlock(r.result)}</details>` : "")
          + (what === "approve" && r.status === "approved" ? '<p class="small"><a href="#/refresh">Open Auto refresh</a></p>' : "");
      } catch (err) {
        $(".outcome", card).innerHTML = errorBox(err);
        if (err.status !== 409) $$("button", card).forEach(b => { b.disabled = false; });
      }
    };
    holder.appendChild(card);
  };

  const showReply = r => {
    const el = bubble("assistant", md(r.text));
    const body = $(".body", el);
    if (r.needs_input?.length) body.insertAdjacentHTML("beforeend", `<div class="notice info small">It needs: ${r.needs_input.map(f => esc(f.label || f.name || JSON.stringify(f))).join(", ")}</div>`);
    if (r.pending_action) actionCard(r.pending_action, body);
    log.scrollTop = log.scrollHeight;
  };

  // Earlier messages of this conversation.
  log.innerHTML = "";
  const existing = load(convoKey(), "");
  setConvo(existing);
  if (existing) {
    try {
      const c = await api("GET", `/agent/conversations/${existing}`, { query: pq({ survey_id: sid, user_id: userId() }) });
      if (token !== pollToken) return;
      c.messages.forEach(m => bubble(m.role, m.role === "user" ? esc(m.content).replace(/\n/g, "<br>") : md(m.content)));
    } catch (err) {
      if (err.status === 404) setConvo("");
      else add(`<div>${errorBox(err)}${tableHint(err)}</div>`);
    }
  }
  if (!log.children.length) add('<div class="chat-hello"><b>Ask about this survey</b>Which district needs attention, how a figure is worked out, what changed since the last refresh. Or start from a question below.</div>');

  const form = $("#chatform");
  const send = async text => {
    text = text.trim();
    if (!text) return;
    if (log.firstElementChild?.matches("p.muted, .chat-hello")) log.innerHTML = "";
    bubble("user", esc(text).replace(/\n/g, "<br>"));
    form.m.value = "";
    $("#send").disabled = true;
    const wait = bubble("assistant", '<span class="muted">Thinking… (up to ~45 s)</span>');
    try {
      const r = await api("POST", "/agent/chat", { query: pq({ user_id: userId() }),
        body: { survey_id: sid, conversation_id: load(convoKey(), "") || null, message: text } });
      wait.remove();
      setConvo(r.conversation_id);
      showReply(r);
    } catch (err) {
      wait.remove();
      if (err.status === 404) setConvo("");
      add(`<div class="msg assistant"><div class="who">Assistant</div><div class="body">${errorBox(err)}${tableHint(err)}</div></div>`);
    } finally { $("#send").disabled = false; form.m.focus(); }
  };
  form.onsubmit = e => { e.preventDefault(); send(form.m.value); };
  form.m.onkeydown = e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(form.m.value); } };
  $$(".chip").forEach(b => b.onclick = () => send(b.textContent));
  $("#new-convo").onclick = () => { setConvo(""); route(); };
  $("#reindex").onclick = async () => {
    try { const r = await api("POST", "/agent/index", { query: { user_id: userId() } }); toast(`Indexed: ${JSON.stringify(r.indexed)}`); }
    catch (err) { toast(err.message, true); }
  };
};

function renderIdentity() {
  $("#user-input").value = userId();
}

/* ---------- router ---------- */

function route() {
  pollToken++;
  pageCleanup.splice(0).forEach(fn => { try { fn(); } catch { /* already gone */ } });
  document.body.classList.remove("nav-open");
  $("#menu-toggle")?.setAttribute("aria-expanded", "false");
  const hash = location.hash.replace(/^#\/?/, "") || "workspace";
  const [name, qs] = hash.split("?");
  const params = new URLSearchParams(qs || "");
  const page = pages[name] ? name : "workspace";
  const navName = { quality: "data", scan: "scans" }[page] || page;
  $$("#nav a").forEach(a => a.classList.toggle("active", a.dataset.page === navName));
  main().onclick = null;
  main().innerHTML = "Loading…";
  Promise.resolve(pages[page](params)).catch(err => { main().innerHTML = errorBox(err); });
}

async function checkHealth() {
  const h = $("#health");
  try { await api("GET", "/health"); h.className = "health up"; h.title = "API is up"; }
  catch { h.className = "health down"; h.title = "API is not answering"; }
}

$("#survey-select").onchange = e => setSurvey(e.target.value);
$("#menu-toggle").onclick = () => {
  const open = document.body.classList.toggle("nav-open");
  $("#menu-toggle").setAttribute("aria-expanded", String(open));
};
$("#user-input").onchange = e => { save("ui.user", e.target.value.trim() || "local-tester"); renderIdentity(); route(); };
window.addEventListener("hashchange", route);
renderSurveySelect();
renderIdentity();
checkHealth();
setInterval(checkHealth, 30000);
route();
