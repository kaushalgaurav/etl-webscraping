# Live dashboard sources — design

Date: 2026-11-25. Status: approved by the user ("build"), 2026-11-25.
Builds on: Website tab (`2026-11-03-website-tab-design.md`), website warehouse
(`2026-11-05-website-warehouse-design.md`), ETL agent (`2026-11-23-etl-agent-design.md`).

## 1. Why

The client hands over public government dashboards and expects a dashboard of
ours built from them, refreshed automatically. First two:
`https://dashboard.abdm.gov.in/abdm/` (ABDM) and `https://dashboard.nha.gov.in/public/`
(NHA PM-JAY). The flow must be **generic and run by a functional team**: paste a
link, confirm a plain preview, schedule it. A developer is needed rarely or never.

Today this fails: these pages have no HTML tables (charts filled from JSON feeds),
their figures are state-level running totals with no year, ABDM shows districts
only after a state is picked, NHA's feeds need a token the page fetches first,
and the website merge only joins district + financial-year rows.

## 2. What we found on the two sites (2026-11-25)

- **ABDM.** Open JSON feeds, all `POST https://dashboard.abdm.gov.in/abdmservice/api/dashboard/<name>/1.0`
  with a JSON body like `{"microsite":"A","type":"HITS","state_code":"","district_code":"","rpttype":""}`.
  Replies are `{"list":[{"text":"Bihar","value":"68195735",...}],"ts":...,"status":...}`.
  Empty `state_code` gives one row per state; `state_code:"10"` gives Bihar's districts
  (plus a `"Not Yet Updated"` row). State codes are Census 2011 codes (Bihar 10,
  Meghalaya 17). The page's state picker (`Select State/UT`) drives this.
  Figures: ABHA accounts, verified facilities (HFR), verified professionals (HPR),
  health records linked — today / this month / overall.
- **NHA PM-JAY.** Feeds at `https://apisprod.nha.gov.in/pmjay/prodbis/bisdashboard/bis/...`,
  POST with `{"type":"Bstate","state_code":"","district_code":"","rpttype":""}` and an
  `Authorization: Bearer <token>` header; the token comes from an earlier call
  (`.../bis/awsidam`). Called without it the feed answered 500, and in our headless
  browser the charts stayed empty. State-wise only on the page; each chart also has a
  download button.
- **Spike results (2026-11-25, plain HTTP, no browser):**
  - ABDM's "Select State/UT" is **not a native `<select>`** (its `<select>`s are only
    Private/Govt and cadre filters). The state is chosen through the feed body.
  - ABDM replays over plain HTTP; `state_code: "10"` gives Bihar's districts.
  - NHA's token call (`POST .../bis/awsidam`, empty body) returns the **bare token as the
    whole reply** (a JWT, not JSON). With `Authorization: Bearer <it>` every feed answers.
  - NHA `trend` (`type: ACGS`, Ayushman cards) with `state_code: "10"` gives Bihar's 39
    districts; `hospAddmission/trend` ignores `state_code` (same 36 states);
    `hospEmpanell/trend` with `"17"` gives one row (Meghalaya). So **drill-down must be
    verified feed by feed**.

## 3. Goals, non-goals, anti-goals

Goals
- A functional user adds a dashboard link and gets its data on our dashboard and
  on the schedule, without choosing columns, codes or JSON paths in the normal case.
- **Finest level available wins**: district where the source has it, state where it
  doesn't. Level is detected, not asked.
- Every refresh keeps a **dated snapshot**, so running totals build a trend.
- Works inside the existing pieces: Website tab Search/Save, website warehouse,
  merge, Auto refresh workflow, agent.

Non-goals (v1)
- CAPTCHAs, logins, IP rotation (unchanged policy).
- Drill-downs other than state → district (block, facility).
- Power BI / Tableau / Looker embeds; PDF dashboards.
- The assistant naming indicators or reading feeds (approach C) — later, on top.

Anti-goals (failures even if it "works")
- A state-level value copied onto its districts and then summed (Bihar × 38).
- A number on our dashboard that the source never published (no guessing, no
  interpolation, no model-made values).
- Silent partial data: a refresh that got 30 of 36 states must say so.
- Hammering a government site: replay stays paced like every other scraper request.

## 4. Approaches considered

- **A. Replay the page in a browser every refresh.** Records feeds and clicks through
  the state picker each time. Works with tokens and odd scripts; slow (≈37 page
  states for ABDM), heavy (one Chromium at a time), breaks when the layout changes.
- **B. Learn the feed once, then call it directly (chosen).** At Search time the
  browser also learns *how* each feed is asked (address, method, body, which part
  is the state) and any token step before it. Refreshes are plain paced HTTP calls,
  one per state. Fast and light; survives layout changes.
- **C. B plus the assistant at setup.** The model proposes what each feed means; code
  verifies. Deferred: B first, C later without rework.

**Decision (user, 2026-11-25): B, with automatic per-source fallback to A** when the
direct call fails (e.g. a token that can't be replayed). The functional user never
chooses between them.

## 5. The user's flow

1. Website tab → paste the link → **Search**. Dashboard-looking pages (JS shell,
   feeds, no tables) open in the browser automatically (`render=auto` already does).
2. Results show **Data feeds** as findings in plain words, e.g.
   *"ABHA accounts — 36 states · goes to district level (state picker) · as of today"*,
   with a preview table (place, value columns). Feeds that are clearly not data
   (analytics, config, one-row status) are hidden behind "show all".
3. The user ticks feeds, optionally renames each value column ("value" → "ABHA
   accounts"), and **Save**. No district/state/year pickers when detection is
   confident (§7); they appear only for what detection couldn't settle.
4. Saved feeds become one **live source** per page, ready for Auto refresh
   ("Draft from past fetches" adopts it; the assistant can propose it too).
5. Each refresh calls the feeds, stores a dated snapshot, rebuilds clean/master,
   merges, and the report shows what moved.

## 6. Learning a feed (Search time)

Extends `discover_browser.render`:
- Record, for each feed response: URL, method, **request body**, request headers
  (allow-list: `content-type`, `accept`, `authorization`, `x-*`; never cookies) and
  the reply.
- **State drill-down, learned from the request (not by clicking).** A feed whose
  JSON body or query string has a key that names a state code (`state_code`,
  `statecode`, `state_id`, `stateid`, `st_code`, `state`; case-insensitive) is a
  drill-down candidate. Loop values are the Census 2011 state codes (district master),
  or, when another recorded reply lists the states with codes, those codes. The
  candidate is **verified by replaying it for one state** (Bihar, 10): it drills down
  only if ≥ 80% of the reply's places are districts of that state. Otherwise it stays at
  its default level (a reply that ignores the code, or returns one state row, is not a
  drill-down). Pickers in the page are never clicked, so custom dropdowns don't matter.
- **Token step.** If a feed's `authorization` (or `x-*`) header value (after a
  `Bearer ` prefix) appears in an earlier recorded response, record that earlier
  request and where the value sits: a JSON path, or **the whole reply** (NHA). Replay will call it first and substitute the fresh value.
  Allowed only for an **anonymous** token: the earlier request is one the page makes
  for every visitor with nothing typed by a person (my call; logins stay out of scope).
  Its body may carry a client id from the page's own code; templates are stored
  server-side and never returned by the API.
- **Verify before offering.** Replay each learned feed over HTTP through the
  `Fetcher` (same address guard, pacing, user agent) for the default view and one
  state. If the replies match what the browser saw (same row count / keys), the
  feed is marked `replay: http`; otherwise `replay: browser` (approach A).

The result is a **feed template** stored on the finding (and later on the source):
`{url, method, headers, body, state_param: {where: body|query, key, values: [{name, code}]},
token: {url, method, body, path} | null, replay: http|browser, records_path}`.

## 7. Reading a feed into rows (detection)

- **Records.** Each list of records in the reply (existing `record_arrays`) is a
  candidate table. The template keeps the path to the chosen list.
- **Place field.** The text field whose values best match places. **Level**: ≥ 80%
  of non-empty values match state names → `state`; else ≥ 80% match districts within
  the looped state (district master, scoped to that state) → `district`. Rows that
  match nothing ("Not Yet Updated", "Total", "Others") are dropped and counted in a
  warning on the source.
- **Values.** Fields that parse as numbers in ≥ 80% of rows are indicators; empty
  string fields are ignored. Their default names are `<feed name> · <field>` (e.g.
  `healthstatewise HITS · value`, using the body's `type`), renamable at Save.
- **Kind of number** (my call). Each indicator gets a kind: `count` (all values whole
  numbers ≥ 0, and no `%`/rate/ratio/percent/per-1000 in its name or the reply's
  labels), `rate` (any of those words, or every value within 0–100 with decimals), else
  `unknown`. Shown at Save as a small pre-set choice the user can flip. **Only counts
  are ever added up**; rates and unknowns are shown per place only.
- **Windowed figures** (my call). "Today" / "this month" figures are stored like any
  other; the preview shows their values so the user can untick them. Nothing marks
  them specially in v1.
- **Time.** No year field → the value is "as of" the moment it was fetched; its
  financial year is the one containing that date. A year/date field, if detected,
  wins.
- **Confidence.** If place or level can't be settled, the Save row shows the
  existing pickers for just that part. Year is never asked for a live feed.

## 8. Storage

Reuse the website warehouse; no new layer tables.
- `web_tables`: a live feed table has `kind='feed'`, its template (JSON), its
  detected `level` (`state|district`), `place_field`, indicator names.
- `web_raw`, `web_clean`, `web_master` gain `level` and `as_of` (timestamp).
  `web_master.unique_id` becomes nullable for state-level rows, which carry
  `state_id` only. Unique key becomes (table, level, place, as_of, indicator).
- **Snapshots are kept**: each refresh adds a new `as_of` set instead of replacing.
  The *current* value of a place/indicator is its latest `as_of`.
- Static website tables keep working as now (`level='district'`, `as_of` null).
- **Both levels when the source publishes both** (my call). ABDM's default view gives
  state rows and the loop gives district rows; both are stored. A state figure is
  always the **source's own** state figure, never a sum of its districts (the dropped
  "Not Yet Updated" rows would make a sum smaller than what the source published).
  An India figure is the source's own if it publishes one (ABDM's "Overall"), else the
  sum of states — for counts only.

## 9. Merge, dashboard, KPIs

- **District-level live values** merge into `dashboard_master` like website columns
  today (`web_<table>_<indicator>`), joined on district + financial year. Each
  financial year gets its **latest snapshot within that year** (my call), so past
  years keep their year-end value and the current year shows today's. A year with no
  HMIS rows yet gets website-only rows, as the website merge already does.
- **State-level live values never go into `dashboard_master`** (its rows are
  districts; copying would multiply). They are served at state level:
  - `/kpi/aggregate` with `group_by=state` includes them; at district level they are
    reported `unavailable`. A district-level live indicator grouped by state uses the
    source's own state figure when it has one, else the sum of its districts for
    counts (labelled "sum of districts"), else `unavailable`.
  - A new read endpoint returns a survey's state-level indicators (latest and history).
  - **`dashboard_state`** (portal option (a); my recommendation — the user said "build"
    without choosing, so unconfirmed): one row per state per period, columns named like
    `dashboard_master`'s, filled by every refresh from state-level live values (the
    source's own state figures). The portal reads it the way it reads `dashboard_master`.
    It is filled even when a survey has only state-level sources; the district merge is
    then skipped rather than failed.
- **Trend**: history endpoint per indicator/place over `as_of`; Auto refresh writes
  them into `metric_snapshots` with `period = as_of date`, so reports compare runs.
- **Two-source rule**: each live source counts as its own source, so two dashboard
  links alone can make a survey (fixes today's mismatch where the refresh setup
  counts all website sources as one while the merge already accepts two).

## 10. Refresh and failures

- Live sources refresh `every_run` by default (that is their point).
- Replay per state is paced (1 request/second/host, existing rule): ABDM ≈ 40 calls.
- A state whose call fails keeps its previous snapshot and is listed in the run's
  warnings ("6 of 36 states not refreshed"). If every call fails, the source failed.
- `replay: http` failing twice in a row on the same source switches that source to
  `replay: browser` and says so in the report; `replay: browser` failing marks the
  source `needs_review`.
- **Third route: the page's download buttons** (my call). Search already clicks export
  buttons (`_click_exports`). If a site's feeds can't be replayed either way but a
  chart's download gives a file, that file is the source (refreshed by the browser).
  If none of the three works, the site is reported as blocked, not half-supported.
  Approach A is in v1 scope as the fallback, so a browser-only NHA is in scope.
- Feed shape changed (place field or indicator gone) → `needs_review`, nothing saved.

## 11. Build order (for the plan)

1. ~~Spike~~ done (§2): both sites replay over HTTP; drill-down is per feed.
2. Feed recording + state-picker exploration + token detection + verification.
3. Detection (level, place, values, time) and the Save preview.
4. Storage changes (migration), clean/master for feeds, snapshots.
5. Merge (district), state-level serving, KPI aggregate, history endpoint.
6. Auto refresh: live source kind, replay with fallback, warnings; adopt + agent.
7. Test UI: feeds in Search results, plain preview, live source in Auto refresh.

## 12. Calls I made (check these)

- Detection thresholds (80%) and dropping unmatched rows with a warning.
- Live sources default to `every_run`; one source per page.
- Snapshots kept forever (no pruning in v1).
- State-level values never enter `dashboard_master`; a separate read path serves them.
- Header allow-list for replay; cookies never stored.

## 13. Left to the builder

Exact table/column names, how the preview text is phrased, how feeds are ranked in
results, test fixtures (recorded replies from both sites), and the template's JSON
shape beyond the fields listed in §6.
