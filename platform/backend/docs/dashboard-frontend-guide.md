# Frontend guide: the Public Sector Dashboard and Reports

For the Laravel developers building two portal pages on this backend:

| Page | API | Sections |
|---|---|---|
| **Dashboard** (Public Sector Dashboard): filters, findings, cards, charts, maps, insights | `/dashboards` | Part A, §1–§13 |
| **Reports**: the same filters → one PDF per place, made in the background, stored on S3, Download + Share | `/dashboard-report` | Part B, §14–§21 |
| **KPIs — suggested indicators**: suggest ratio KPIs from the survey's data, add one at a time, remove | `/kpi` | Part C, §22–§26 |

The backend decides everything on both pages (which figures, which charts, the sentences,
every number, the whole PDF); the portal lays the page out and draws or links what it is sent.

Live API docs with "Try it out" for every call: `https://<host>/etl/docs` → **dashboards** and
**dashboard-report**.
Design background (why each rule exists): `docs/superpowers/specs/2026-12-02-dynamic-dashboard-design.html`
(dashboard), `docs/superpowers/specs/2026-12-03-filtered-themed-reports-design.md` (reports),
`docs/superpowers/specs/2026-12-03-report-insights-design.md` (insights),
`docs/superpowers/specs/2026-12-09-report-design-previews-design.md` (design picker pictures),
`docs/superpowers/specs/2026-12-09-kpi-suggestions-design.md` (suggested KPIs).

---

# Part A: Dashboard

---

## 0. What changed: Looking ahead (predictive estimates)

**New feature.** After every merge the backend estimates the next two years of each figure
at each place and stores them. The Dashboard gets a new **Looking ahead** section and the PDF
report's "Looking ahead" page now uses these estimates. Details in §6.4a, §6.7, §21.

| What | Change for the front end |
|---|---|
| `POST /dashboards/{id}/view` | New section `ahead` (included by default) and a new top-level `ahead` object: `{status, footnote, notes}`. Old clients that ignore them keep working |
| `sections.ahead` | 0–6 panels, `type: "estimate"`, `renderer: "apexcharts"`, drawn with the generic box (§7.1). Each has its own `sentence` |
| Chart series names | The line chart's projection series are now **Actual / Estimate / Likely low / Likely high** (were "Projection" and a straight-line band). The legend text comes from the backend, nothing to change in code |
| `insights.projections` (§6.7) | Now the stored estimates (1 and 2 years ahead, with `low`/`high`), not a straight line. `projection` on an indicator block is `null` or the same estimate shape. The fixed footnote text changed (§6.7) |
| New endpoints | `POST /dashboards/{id}/forecast` (re-run, 202) and `GET /dashboards/{id}/forecast` (status). Optional: an admin "Refresh estimates" button |
| Wording | Every `sentence` states the next value and says whether it is **up from** or **down from** the last actual. "About the same as now" no longer exists. Show sentences exactly as sent |
| No estimate for the past | Estimates are made only for years still to come. Data that stops long before today (latest data 2019-2020, today 2026) gets `ahead.status = "outdated"` and a plain note, never a guess for 2020-21 or 2027 |
| Nothing to configure | No new filter, no new setting. The portal draws what it gets |

Things the front end must **not** do: compute, round, reword or "smooth" an estimate; show
old numbers while `status` is `updating`; call the model or poll for it while a page loads.

---

## 1. The contract in five rules

1. **One dashboard per survey.** It shows whatever the survey merged: Census, HMIS, Website
   tables, live feeds. Two surveys can look completely different; that is intended.
2. **The backend computes, Laravel draws.** Never compute, sum, average, round, re-rank or
   re-derive a number. Show the `*_text` fields as they come.
3. **Every chart is an ApexCharts 3.54.1 `option`, every map a Leaflet 1.9.4 payload.** Draw
   them unchanged in **one generic ApexCharts box** and **one Leaflet map component**. No
   chart-type-specific code, no custom charts.
4. **Only send what passes.** The backend leaves out panels and findings that don't fit the
   data. Never draw a "No data" box; leave the section out.
5. **Flags and notes are never hidden.** A card or panel with `flags` shows them.

---

## 2. Basics

- **Base URL:** the API is under `/etl`: `POST /dashboards/101/view` means
  `POST https://<host>/etl/dashboards/101/view` (or the portal's existing proxy to it).
- **Authentication:** every call carries the portal's signed note (`Authorization: Bearer <note>`,
  from Laravel's server, never the browser). See `frontend-guide.md` §0 and
  `docs/service-auth-contract.md`. Don't send `partner_id`.
- **`survey_id`** is the survey the user is in, in the path.
- **Errors:** JSON `{"detail": "<text>"}`. On this API `detail` is a **string** for 404/422
  (other APIs in the portal may send a list for 422; handle both, see `frontend-guide.md` §0).
  409 adds `version`: `{"detail": "...", "version": 3}`.

---

## 3. The page

```
┌───────────────────────────────────────────────────────────────────────────┐
│ Filter bar:  Period ▾  State ▾  District ▾  Level ▾  Theme ▾  Indicator ▾  │
│                                              [Configure]  [Export CSV]     │
├───────────────────────────────────────────────────────────────────────────┤
│ What stands out (findings, up to 5)                                       │
│ ┌───────────────┐ ┌───────────────┐ ┌───────────────┐                     │
│ │ sentence      │ │ sentence      │ │ sentence      │   each: one sentence│
│ │ [small chart] │ │ [small chart] │ │ [small chart] │   + a proof chart   │
│ └───────────────┘ └───────────────┘ └───────────────┘                     │
├───────────────────────────────────────────────────────────────────────────┤
│ Cards (up to 8): value · change ▲▼ · flags                                │
├───────────────────────────────────────────────────────────────────────────┤
│ Where to act        sections.act      (0–2 panels)                        │
├───────────────────────────────────────────────────────────────────────────┤
│ Explore <indicator> sections.explore  (panel grid by `size`)              │
│ ┌──────────── half ───────────┐ ┌──────────── half ───────────┐           │
│ └─────────────────────────────┘ └─────────────────────────────┘           │
│ ┌──────────────────────────── full ───────────────────────────┐           │
│ └─────────────────────────────────────────────────────────────┘           │
├───────────────────────────────────────────────────────────────────────────┤
│ Looking ahead       sections.ahead    (0–6 estimate panels + footnote)    │
├───────────────────────────────────────────────────────────────────────────┤
│ Data notes (notes)                                       Merged on …      │
└───────────────────────────────────────────────────────────────────────────┘
```

### Page flow

1. **Load:** read the filters from the page's query string → `GET /dashboards/{id}/filters`
   with them → draw the filter bar → `POST /dashboards/{id}/view` with them.
2. **Draw:** findings, cards, `sections.act`, `sections.explore`, `sections.ahead` (§6.4a), notes. Each panel by its
   `renderer` (§7): ApexCharts box, Leaflet map (outlines fetched once per name, §8) or table.
3. **Filter change or chart click:** merge the new filter (§5.3), put the result in the query
   string, destroy the old charts and maps, call `/filters` and `/view` again. Keep the old
   content on screen, dimmed, until the answer arrives.
4. **Chart-type switch on one panel:** `POST /dashboards/{id}/panel` and redraw only that box (§7.4).
5. **Light/dark switch:** destroy and redraw every box with the other theme; same JSON.

---

## 4. Endpoints

| Call | Use |
|---|---|
| `GET /dashboards/{survey_id}/filters?period=&state=&district=&level=&theme=&indicator=` | Filter bar options with counts, and `defaults` (§5) |
| `POST /dashboards/{survey_id}/view` | The whole page for one set of filters (§6) |
| `POST /dashboards/{survey_id}/panel` | One panel again, optionally as another chart type (§7.4) |
| `GET /dashboards/maps/{name}.geojson` | Map outlines (longitude/latitude) named in a map panel; fetch once (§8) |
| `GET /dashboards/{survey_id}/export.csv?<same filters>` | The Explore table as CSV (UTF-8 with BOM) |
| `GET /dashboards/{survey_id}/figures` | Configure: every figure with its meaning (§10) |
| `GET /dashboards/{survey_id}/config` | Configure: the survey's settings + `version` |
| `PATCH /dashboards/{survey_id}/config` | Configure: save changes (409 when stale) |
| `POST /dashboards/{survey_id}/prepare` | Configure: "Re-check figure details" (202 + `job_id`) |
| `POST /dashboards/{survey_id}/forecast` | Re-run the estimates (202 + `job_id`); they also run by themselves after every merge |
| `GET /dashboards/{survey_id}/forecast` | The current estimates run: `status` (`none`, `succeeded`, `partial`), `up_to_date`, `counts`, `finished_at` |

`/view` request body:

```json
{ "filters": { "period": "2019-2020|MonthUpToMarch", "state": "Bihar", "indicator": "KPI-10" },
  "sections": ["findings", "cards", "act", "explore", "ahead", "notes"] }
```

Both keys are optional. `filters: {}` gives the default page. `sections` limits what is
built (leave it out for the full page). No AI model runs during `/view`, `/panel` or
`/filters`: the same filters always give the same answer.

`sections` may also name **`insights`** (§6.7). It is **opt-in**: leaving `sections` out
does *not* include it. For the full page plus insights in one call, send
`["findings", "cards", "act", "explore", "ahead", "notes", "insights"]`. An unknown section name is a 422.

---

## 5. The filter bar

### 5.1 `GET /filters` response

```json
{
  "periods":   [{ "key": "2019-2020|MonthUpToMarch", "label": "2019-2020 · Full year (Apr–Mar)", "count": 307 },
                { "key": "2026-2027|MonthUpToMarch", "label": "2026-2027 (no HMIS data)", "count": 113 }],
  "states":    [{ "name": "Andhra Pradesh", "count": 13 }, …],
  "districts": [],
  "levels":    ["state", "district"],
  "themes":    [{ "name": "Child Health", "count": 4 }, …],
  "indicators":[{ "id": "KPI-10", "label": "Institutional Delivery Rate", "theme": "Maternal Health" }, …],
  "languages": [{ "code": "en", "name": "English", "english_name": "English" },
                { "code": "hi", "name": "हिन्दी", "english_name": "Hindi" }],
  "defaults":  { "period": "2019-2020|MonthUpToMarch", "state": null, "district": null,
                 "level": "state", "theme": null, "indicator": null }
}
```

| Control | Options from | Value sent | Notes |
|---|---|---|---|
| Period | `periods` | `key` | Show `label`. `count` = figures with a value. A year may be a **calendar year** (`2019`), an **April–March year** (`2019-2020`) or a **part year** (`2024 (till April)`): list them as they come. "Previous" and trends compare a year only with years of the **same kind**, and a part year is never compared with any other year (no "change" finding, no projection point). A year with no HMIS data reads `… (no HMIS data)`. |
| State | `states` | `name` | First option **All India** = send `state=All India` (or leave it out). `count` = districts with values; a state with only state-level figures (live feeds) shows `0`. Only states with values **in the chosen period** are listed. |
| District | `districts` | `name` | Empty until a state is chosen. Disable the control when empty. |
| Level | `levels` | `state` / `district` | Only at All India: "show states" or "show all districts". Hide the control when only one level is offered. |
| Theme | `themes` | `name` | Narrows everything to that theme: the cards, the findings, the `indicators` list and the default indicator. Every theme stays listed. An indicator from another theme is a 422, so **clear the indicator when the theme changes**. |
| Indicator | `indicators` | `id` | The figure the Explore section is about. Show `label` (already the configured name). Leave empty = the survey's headline figure. Hidden figures are not listed. |
| Language | `languages` | `code` | **Report page only** (the Dashboard itself stays English): the language the PDFs are printed in. Show `name` (in its own script), e.g. "हिन्दी (Hindi)". Always has `en`; `hi` is listed only when the server has the translation key, so hide the control when there is one entry. Not a dashboard filter: never send it to `/view`. |

Show each option's `count` in brackets: `Bihar (38)`.

### 5.2 Defaults and the query string

- Keep the current filters in the page's query string, so a link opens the same view.
- Set the controls from `defaults`, not from what you sent: `defaults` is what the page
  actually shows. A survey whose data is all in one state (e.g. Meghalaya only) opens at that
  state although you sent no state.
- After `/view`, `view.filters` is the resolved set (it includes the indicator chosen by
  default). Write it back to the query string.
- With a theme chosen, `view.filters.indicator` is that theme's default figure and `cards`
  hold only that theme's figures (Configure's cards inside the theme, else the default rule
  run on the theme). A theme with no figures is a 422.

### 5.3 Merging a click into the filters

Charts, table rows and findings carry a `filter` object, e.g. `{"state": "Bihar"}`,
`{"state": "Bihar", "district": "Gaya"}` or `{"indicator": "KPI-19"}`.

```js
function mergeFilter(current, f) {
  const next = { ...current, ...f };
  if ('state' in f && !('district' in f)) delete next.district;   // a new state drops the old district
  if ('state' in f || 'district' in f) delete next.level;          // the backend picks the level
  return next;
}
```

A district filter always names its state; never send a district without its state.

---

## 6. The `/view` response

Top level: `survey_id`, `filters`, `scope`, `period`, `previous_period`, `findings`, `cards`,
`sections.act`, `sections.explore`, `notes`, `meta`. Only the parts asked for in `sections`
are present. `insights` (§6.7) is present only when asked for.

### 6.1 Where and when

```json
"scope":  { "type": "india", "name": "All India", "state": null, "district": null,
            "level": "state", "sub_level": "state" },
"period": { "key": "2019-2020|MonthUpToMarch", "label": "2019-2020 · Full year (Apr–Mar)",
            "year": "2019-2020", "period": "MonthUpToMarch", "website_only": false },
"previous_period": null
```

- Page heading: `scope.name` + `period.label` ("All India · 2019-2020 · Full year (Apr–Mar)").
- `scope.type`: `india` | `state` | `district`. `scope.level`: the places the charts compare
  (`state` = states, `district` = districts).
- `previous_period`: the period changes are measured against, or `null` (no comparison;
  no change arrows will appear).

### 6.2 Findings (`findings`, up to 5, best first)

```json
{
  "key": "data_warning:KPI-19:over_100:All India",
  "dismiss_key": "data_warning:KPI-19",
  "type": "data_warning",
  "sentence": "32 of 36 states values on Measles Coverage are above 100%: not ranked.",
  "numbers": [{ "text": "100%", "value": 100.0, "of": "limit" }, …],
  "score": 0.8889,
  "parts": { "size": 0.8889, "reach": 1.0, "reliability": 1.0 },
  "figures": ["KPI-19"],
  "filters": { "indicator": "KPI-19" },
  "panel": { "key": "finding.data_warning:…", "type": "…", "option": { … }, "height": 260, … }
}
```

Draw each as a tile:

- `sentence` as the tile text. Optionally bold the substrings listed in `numbers[].text`.
- `panel` in a small chart box (same generic box, `panel.height` px tall).
- An **"Explore this"** link: `mergeFilter(current, finding.filters)` and reload.
- A **"Hide"** menu item: Configure PATCH with `dismiss_key` (§10.3). Use `dismiss_key`, not `key`.
- `type` (for an icon only): `stands_out`, `change`, `behind_on_many`, `people_affected`,
  `gap`, `concentration`, `moves_together`, `turning_point`, `data_warning`.
- Don't show `score` or `parts`; they explain the order.

No findings = leave the section out.

### 6.3 Cards (`cards`, up to 8)

```json
{
  "id": "KPI-10", "label": "Institutional Delivery Rate", "unit": "%", "kind": "rate",
  "theme": "Maternal Health", "direction": "up",
  "value": 82.83, "value_text": "82.8%",
  "previous": 79.1, "change": 3.73, "change_kind": "pp", "change_text": "+3.7 pts",
  "verdict": "better",
  "reporting": 631, "fixed_reference": false,
  "definition": "Institutional Delivery Rate: …",
  "spark": [{ "period": "2018-2019|MonthUpToMarch", "label": "2018-2019 · Full year", "value": 79.1 }, …],
  "flags": [{ "type": "over_100", "text": "Includes 3 values above 100%", "places": ["…"] }]
}
```

| Field | Show |
|---|---|
| `label` | Card title |
| `value_text` | Big number. `null` → "—" |
| `change_text` + `verdict` | Under the number with an arrow: `better` = green ▲/▼ (by sign of `change`), `worse` = red, `same` = grey "no change", `up`/`down` = grey ▲/▼ (a figure with no good/bad direction). `change` `null` → "—", never "0". |
| `fixed_reference` = true | Instead of a change: "Census 2011, fixed reference" |
| `reporting` | Small text: "631 districts reporting" (count of places) |
| `definition` | Info-icon tooltip |
| `spark` | Optional tiny line of `value`s in the given order (no calculation). Present only with 2+ values. |
| `flags[]` | One small warning line each, icon + `text`. Never hide. |

### 6.4 Panels (`sections.act`, `sections.explore`)

Each is a list of panels, already in display order. Every panel:

```json
{
  "key": "explore.ranking", "type": "ranking", "section": "explore", "renderer": "apexcharts",
  "title": "Institutional Delivery Rate: states ranked",
  "why": "36 states with values → sorted bars; top and bottom 10 shown",
  "figures": ["KPI-10"],
  "size": "tall", "height": 580,
  "alternatives": [],
  "interactions": { "click": "filter" },
  "flags": [],
  "maps": [],
  "option": { … }            // "map" for renderer leaflet, "rows" for renderer table
}
```

| Field | Use |
|---|---|
| `title` | Box heading |
| `why` | Small grey text under the title (why this chart was chosen) |
| `size` | Grid width: `full` = whole row; `half` = half row; `tall` = half row, taller. Stack to one column on phones. |
| `height` | Chart height in px |
| `renderer` | `apexcharts` → `option` (§7.1) · `leaflet` → `map` (§8) · `table` → `rows` (§7.4) |
| `option` | ApexCharts option → the generic box; `chart.height` already set |
| `map` | Leaflet payload → the map component |
| `rows` | Only the `table` panel (§7.4) |
| `alternatives` | Chart types this panel can switch to (§7.3). Empty = no switcher. |
| `interactions.click = "filter"` | Items are clickable; show a pointer cursor |
| `flags` | Warning lines under the box |
| `maps` | Outline names a map panel needs (also collected in `meta.maps`) |

`sections.act` ("Where to act") holds 0–2 panels (`act.behind_on_many`, `act.people_affected`);
leave the section out when empty. `sections.explore` is about `filters.indicator`; title the
section "Explore: <indicator label>".

Panel `type`s you may see (for icons/analytics only; draw them all the same way): `trend`,
`ytd_trend`, `current_vs_previous`, `map`, `ranking`, `share`, `movers`, `distribution`,
`spread`, `place_period`, `rank_over_time`, `place_indicator`, `relationship`,
`cross_section`, `breakdown`, `funnel`, `table`, `people_affected`. New types may appear
without any Laravel change.

### 6.4a Looking ahead (`sections.ahead` and `ahead`)

After every merge the backend estimates the next two years of each figure at each place with a
forecasting model (Chronos), stores them, and `/view` only reads them back (the model never
runs while a page loads). `sections.ahead` holds up to **6** panels for the place in the
filters, the selected indicator first, then the cards' figures, then the figures with the
longest history. `ahead` says whether and how to show them:

```json
"ahead": { "status": "ready",
           "footnote": "Estimates from past values by a forecasting model (Chronos). Not a certainty: real values depend on what changes.",
           "notes": [] }
"sections": { "ahead": [ { "key": "ahead.KPI-10", "type": "estimate", "renderer": "apexcharts",
   "title": "Institutional Delivery Rate", "figure": "KPI-10", "status": "ok",
   "sentence": "Estimate for 2020-2021: about 86.9% (likely 84.1%–89.7%, about 8 in 10), up from 83.2% in 2019-2020. That would be an improvement.",
   "numbers": […], "option": { …ApexCharts: Actual, Estimate, Likely low, Likely high… } } ] }
```

| `ahead.status` | Meaning | Show |
|---|---|---|
| `ready` | Estimates for this place | The panels, then `footnote` once under them, word for word |
| `updating` | A run is queued or going (after a merge, a re-run, or a restart that cut a run off) and the stored estimates are older than the latest merge, or there are none yet | "Estimates are being updated." Never old numbers (`sections.ahead` is `[]`) |
| `older_period` | The chosen year is not the latest | The `notes` line ("Estimates are shown for the latest year only."); no panels. A part year of the latest year still shows panels |
| `outdated` | The data stops long before today (e.g. latest data 2019-2020, now 2026): estimating the years in between would be a guess, so none is made | The `notes` line as it is ("No estimates: the latest data is for 2019-2020, too far back to estimate the coming years."); no panels |
| `none` | Nothing for this place and none on its way: too little history, estimates turned off or not set up, never run, or the last run ended without estimates | Leave the section out |

Rules: show `sentence` as it is and the `footnote`; draw `option` with the generic box (§7.1);
never compute, round or reword an estimate. A panel with `status: "irregular"` has a
`sentence` saying the figure is too irregular to estimate and draws its past values only (a
figure with the same value every year, often 0, gets no panel). "Up from" / "down from" follow
the numbers as printed: two values that print the same say "unchanged from".
Leave `ahead` out of `sections` to skip it.

**A panel in detail.** `status` is `ok` or `irregular`. For `ok`, `numbers` holds the values the
sentence quotes; `option` draws four series: **Actual** (solid), **Estimate** (dashed),
**Likely low** and **Likely high** (the "about 8 in 10" band). HMIS counts are estimated by
quarter inside the backend and shown as whole years; nothing special to draw.

**Which figures get an estimate.** Only a figure with enough history (5 yearly points, or 8
quarters for HMIS counts), no recording break in the series, and data recent enough that the
first year to estimate is still ahead. Others simply have no panel. A place's panel is absent
(not an error) when the model found its past values too irregular.

**Re-run and status (optional admin control)**

```
POST /dashboards/5487/forecast  → 202 {"job_id": "…"}      poll GET /jobs/{job_id}
GET  /dashboards/5487/forecast  → 200
{ "status": "succeeded",           // none | succeeded | partial | unavailable | failed
  "merged_dataset_id": "…", "up_to_date": true,
  "counts": { "series": 412, "estimated": 380, "irregular": 9, "too_few": 20, "break": 3, "outdated": 0 },
  "finished_at": "2026-12-15T09:12:44", "error": null }
```

| `status` | Meaning | Show |
|---|---|---|
| `none` | Never run | Nothing |
| `succeeded` / `partial` | Estimates exist (`partial` = time ran out or the worker stopped with an error part-way; what came back is kept and `error` says which) | Nothing special |
| `unavailable` | The forecasting environment is not set up on the server | An admin note, never to end users |
| `failed` | The run failed (`error` says why, e.g. the worker's error, or "Interrupted" after a restart, which queues a new run by itself); the previous estimates stay | An admin note |

`up_to_date: false` means a newer merge exists; the Dashboard shows `updating` while a run is
queued or going, else `none`. A re-run needs a merged survey (404/422 otherwise, like `/prepare`);
posting again while a run is still queued gives that run's `job_id` instead of queueing another.

### 6.5 Notes (`notes`)

```json
[{ "type": "over_100", "figure": "KPI-12", "text": "ANC 4+ Coverage: Includes 4 values above 100%",
   "places": ["Chandigarh", "Daman & Diu", "Kerala", "Pondicherry"] },
 { "type": "reported_only", "figure": "KPI-21", "text": "Infant Mortality Rate: Reported by facilities only.", "places": [] },
 { "type": "merged", "text": "Merged on 26 Nov 2026", "places": [] }]
```

A "Data notes" list at the bottom: `text`, and `places` behind a "show places" toggle when
not empty. Types: `over_100`, `negative`, `low_coverage`, `reported_only`, `unmatched_places`, `merged`.

### 6.6 Meta (`meta`)

```json
{ "prepared": false, "meaning_pending": [], "merged_at": "26 Nov 2026", "config_version": 0,
  "generated_at": "03 Dec 2026, 12:22 PM IST", "charts": { "apexcharts": "3.54.1", "leaflet": "1.9.4" },
  "maps": ["in-states"], "sources": ["Census", "HMIS"], "files": [] }
```

- `maps`: every outline name the page's maps use; you may prefetch them (§8).
- `prepared = false`: small note "Preparing figure details… some figures are shown as neutral
  for now." (`meaning_pending` lists them.)
- `sources`, `merged_at`, `generated_at`: footer text ("Census, HMIS · merged 26 Nov 2026").
  `sources` can also hold `"Website"` and `"Uploaded file"`.
- `files`: the uploaded files the shown figures came from (`["district_data.xlsx"]`; empty when
  none). Show them with the sources ("Uploaded files: district_data.xlsx").
- `charts`: the library versions the options and payloads are written for.

### 6.7 Insights (`insights`, opt-in)

Insights are the page's conclusions in sentences: what the data says overall, where to
focus, 2–3 points per indicator, and where the trend is heading. The PDF reports are built
from this section (Part B). On the Dashboard it is **optional**: show it if the portal wants
an "Insights" view (e.g. a tab beside Explore, or a block under the cards); the rest of the
page doesn't change either way. Like findings, every sentence is written by fixed rules (no AI)
and every number in it is listed in its `numbers`.

```json
"insights": {
  "overall": [
    { "type": "momentum",
      "sentence": "Of 15 indicators with an earlier value, 10 improved and 4 got worse since the previous period; the biggest improvement was Vitamin A Coverage (+31.8 pts), …",
      "numbers": [{ "text": "15", "value": 15.0, "of": "…" }, …], "figures": ["KPI-14", …] },
    { "type": "against_parent",
      "sentence": "Bihar is ahead of India on 4 of 17 indicators and behind on 13; furthest behind on Vitamin A Coverage (-50.6 pts).", … }
  ],
  "focus": {
    "places": [
      { "place": "Kishanganj", "behind": 10, "of": 20, "worse": 4, "score": 0.53,
        "sentence": "Kishanganj: in the bottom fifth on 10 of 20 indicators and worse on 4; furthest behind on Infant Mortality Rate (15.3 against 4.41 for Bihar).",
        "numbers": […], "filter": { "state": "Bihar", "district": "Kishanganj" } }
    ],
    "district": null,
    "indicators": [
      { "figure": "KPI-14", "sentence": "Vitamin A Coverage: 50.6 pts behind India.", "numbers": […] }
    ]
  },
  "indicators": [
    { "figure": "KPI-03", "label": "Literacy Rate", "unit": "%", "value": 61.7952, "value_text": "61.8%",
      "insights": [
        { "type": "level", "sentence": "61.8% in Bihar, 11.2 pts below India (36th of 36 states).", "numbers": […], "figures": ["KPI-03"] },
        { "type": "spread", "sentence": "Ranges from 51.1% in Purnia to 73.4% in Rohtas, a 22.3 pts gap.", "numbers": […], "figures": ["KPI-03"] }
      ],
      "trend": [{ "label": "2017-2018", "value": 58.2 }, …],
      "projection": null }
  ],
  "projections": [
    { "figure": "KPI-10", "label": "Institutional Delivery Rate", "unit": "%",
      "sentence": "Estimate for 2020-2021: about 86.9% (likely 84.1%–89.7%, about 8 in 10), up from 83.2% in 2019-2020. That would be an improvement.",
      "numbers": […], "n": 4,
      "points":    [{ "label": "2016-2017", "value": 78.9 }, …],
      "projected": [{ "label": "2020-2021", "value": 86.9, "low": 84.1, "high": 89.7 },
                    { "label": "2021-2022", "value": 88.9, "low": 85.6, "high": 92.2 }] }
  ],
  "notes": ["Estimates are shown for the latest year only."]
}
```

| Part | What it is | Show |
|---|---|---|
| `overall` (0–6) | Statements across indicators: how many improved/slipped, places behind or ahead on many, indicators that move together, the place against its parent (state vs India, district vs state), how complete the data is | A numbered list of `sentence`s, in the order given |
| `focus.places` (0–5) | Places needing attention most: behind on many indicators and/or getting worse; worst first | "Where to focus" list or small table (Place · `behind` of `of` · `worse` · `sentence`). `worse` is `null` when there is no earlier period to compare with: show "—", not 0. Clicking = `mergeFilter(current, filter)` (opens that place) |
| `focus.district` | Only when the scope is one district: `{sentence, numbers}` describing it among its state's districts (then `places` is empty); else `null` | One highlighted line |
| `focus.indicators` (0–3) | Indicators needing attention: furthest behind the parent and/or got worse | Bullets. Clicking = `mergeFilter(current, {indicator: figure})` |
| `indicators` (0–12) | One block per indicator, the cards' figures first, then the selected indicator and other figures: big `value_text` + 2–3 `insights[].sentence` (the first is its level; when the place's own value is flagged, e.g. a percentage above 100%, the first is a `data_warning` line instead and nothing compares or projects that value). A card's figure and the source column it is built on count as one indicator | A grid of small blocks. `trend` (values in period order) may be drawn as a tiny line like a card's `spark`, only with 3+ points; no calculation |
| `projections` (0–4) | The stored estimates (§6.4a) for 1 and 2 years ahead with a likely range, only for the latest year and only when the model judged the figure regular enough | "Looking ahead": each `sentence`, labelled **Estimate**, with this footnote, word for word: *"Estimates from past values by a forecasting model (Chronos). Not a certainty: real values depend on what changes."* |
| `notes` | Why something is missing (an older year has no estimates; data too old to estimate has the same "No estimates: the latest data is for …" line as `ahead.notes`; figures without a readable name were left out) | Small grey lines under the section |

Rules:

- Any part may be empty: leave that part out (never "No insights").
- Bold the `numbers[].text` substrings if you like; never change or recompute them.
- `type` is for an icon only. Overall: `momentum`, `behind_on_many`, `best_on_many`,
  `moves_together`, `against_parent`, `coverage`. Per indicator: `level`, `data_warning`, `change`,
  `spread`, `projection`, and the finding types of §6.2. New types may appear without notice.
- Don't show `score`, `slope`, `r2`, `n` except through the sentence and the footnote.
- Figures whose name is still a raw id (a UUID or `field_…` from a website feed) are left out
  of insights and counted in `notes`; renaming them in Website tables brings them in.
- No targets are used: "behind" means behind the parent place (state or India) or in the
  bottom fifth of places, never behind a goal.

---

## 7. Drawing charts

Every panel says what draws it in `renderer`:

| `renderer` | Body | Drawn by |
|---|---|---|
| `apexcharts` | `option` | the one generic ApexCharts box (§7.1) |
| `leaflet` | `map` | the one Leaflet map component (§8) |
| `table` | `rows` | the table (§7.4) |

Libraries (exact versions):

```html
<script src="https://cdn.jsdelivr.net/npm/apexcharts@3.54.1/dist/apexcharts.min.js"></script>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
```

### 7.1 The one generic ApexCharts box

The backend sends plain JSON, but ApexCharts formats tooltips, data labels and axis numbers
through JavaScript functions. So every data point carries its own texts, and the option has
a `nimbli` block saying which of three generic helpers to switch on:

| Data point field | Meaning |
|---|---|
| `x`, `y` | ApexCharts' own values |
| `fillColor` | the mark's colour (ApexCharts' own field) |
| `tip` | the tooltip text, ready to show |
| `text` | the data-label text, ready to show (e.g. "82.8%") |
| `label_color` | colour of the data label on a filled cell (white or near-black) |
| `filter` | merge into the filters on click |

| `nimbli` field | Box does |
|---|---|
| `tips: true` | tooltip shows the point's `tip` |
| `labels: true` | data labels show the point's `text` |
| `label_colors: true` | data labels use the point's `label_color` |
| `axes: {"x": "%"}` | numbers on those axes formatted with Indian grouping + the suffix (`""`, `"%"`, `" pts"`) |

Copy this once; it serves every chart type:

```js
const API = '/etl';   // or the portal's proxy
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const fmtNum = v => (v === null || v === undefined || isNaN(v)) ? '' :
  Number(v).toLocaleString('en-IN', {maximumFractionDigits: Math.abs(v) >= 100 ? 0 : 1});

function apexOptions(panel, onFilter) {
  const o = JSON.parse(JSON.stringify(panel.option));       // never change the original
  const n = o.nimbli || {};
  delete o.nimbli;
  const pt = (w, s, i) => ((w.config.series[s] || {}).data || [])[i] || {};
  if (n.tips) {
    o.tooltip = {...o.tooltip, custom: ({seriesIndex, dataPointIndex, w}) => {
      const p = pt(w, seriesIndex, dataPointIndex);
      return p.tip ? `<div class="nimbli-tip">${esc(p.tip)}</div>` : '';
    }};
  }
  if (n.labels) {
    o.dataLabels = {...o.dataLabels, formatter: (val, {seriesIndex, dataPointIndex, w}) => {
      const p = pt(w, seriesIndex, dataPointIndex);
      return p.text !== undefined ? p.text : val;
    }};
  }
  if (n.label_colors) {
    o.dataLabels = {...o.dataLabels, style: {...(o.dataLabels.style || {}),
      colors: [({seriesIndex, dataPointIndex, w}) => pt(w, seriesIndex, dataPointIndex).label_color || '#191919']}};
  }
  for (const [ax, unit] of Object.entries(n.axes || {})) {
    const key = ax + 'axis';
    const axis = o[key] || {};
    o[key] = {...axis, labels: {...(axis.labels || {}), formatter: v => fmtNum(v) + unit}};
  }
  const click = (e, ctx, {seriesIndex, dataPointIndex, w}) => {
    const p = pt(w, seriesIndex, dataPointIndex);
    if (p.filter) onFilter(p.filter);
  };
  o.chart = {...o.chart, events: {dataPointSelection: click, markerClick: click}};
  o.theme = {mode: document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'};
  return o;
}

// One box = one panel. It knows nothing about the chart type.
function drawApex(el, panel, onFilter) {
  try {
    const chart = new ApexCharts(el, apexOptions(panel, onFilter));
    chart.render();
    return chart;                     // keep it; chart.destroy() before redrawing
  } catch (e) {
    el.textContent = 'This chart could not be drawn.';
    return null;
  }
}
```

- `option.chart.height` is already set to the panel's `height`.
- `onFilter(f)` = `mergeFilter(currentFilters, f)` → update the query string → reload (§3).
- Escape `tip` (it holds place names) as above; never insert it as raw HTML.

### 7.2 Theme: the only place style lives

Text colours, fonts, axis lines, grid lines and the tooltip look are yours: set them once with
ApexCharts' global defaults (`window.Apex = {chart: {foreColor: …, fontFamily: …}, grid: {…}}`)
for light and dark, and style `.nimbli-tip`. The options never set text or axis colours.
**Mark colours** (bars, heatmap cells, map shading, good/bad green/red, the highlighted
place) come inside the option or the map payload and must not be changed.

### 7.3 Switching a panel's chart type

When `alternatives` is not empty, show a small switcher in the box header (e.g. "Map | Ranking").

```http
POST /dashboards/{survey_id}/panel
{ "key": "explore.map", "filters": { …current filters… }, "chart": "ranking" }
```

The answer is one panel with the **same `key`**, possibly another `renderer` (a map drawn as
a ranking comes back as `apexcharts`). Destroy the old chart or map and draw the answer in
the same box. If the answer has `replaces` (e.g. `["explore.ranking"]` for a map shown as a
ranking), hide those boxes while it is shown, and show them again when the user switches back. `chart` omitted or equal to the panel's own type = the original chart. To keep
the choice for everyone, save it in Configure (§10.3); otherwise it lasts until the next reload.

### 7.4 The table panel

`renderer: "table"` has `rows`:

```json
{ "place": "Daman & Diu", "value": 100.0, "value_text": "100.0%",
  "previous": 99.85, "change": 0.15, "change_text": "+0.2 pts",
  "rank": 1, "flags": [], "filter": { "state": "Daman & Diu" } }
```

Columns: Place · Value (`value_text`) · Change (`change_text`, "—" when null) · Rank
(empty when null: flagged values are not ranked) · Flags. Rows come sorted; you may let the
user re-sort by a column, but never recompute. Clicking a row = `onFilter(row.filter)`.
"Export CSV" = link to `/dashboards/{id}/export.csv` with the current filters as query string.

---

## 8. Maps (Leaflet)

A map panel has `renderer: "leaflet"` and a `map` payload instead of an option:

```json
"maps": ["in-states"],
"map": {
  "name": "in-states",
  "areas": [{ "name": "Bihar", "value": 85.97, "color": "#6aabf1",
              "tip": "Bihar: 86.0% · rank 30 of 36", "filter": { "state": "Bihar" } }, …],
  "legend": [{ "color": "#cce3fd", "label": "50.8% – 85.9%" }, …],
  "empty_color": "#efefef",
  "borders": "none"
}
```

- **Outlines:** `GET /dashboards/maps/{name}.geojson`, GeoJSON in longitude/latitude.
  `in-states` = India's states, `in-<state_id>-districts` = one state's districts (e.g.
  `in-10-districts` for Bihar). Feature `properties.name` matches `areas[].name`. Cached a
  day (`Cache-Control` + `ETag`): fetch each name once per page and keep it.
- **No background tiles.** Draw the outlines only, on the panel background. Street-map tiles
  (OpenStreetMap and similar) show some of India's borders differently from the official map.
- **Colours:** each area's `color` as given; areas not in `areas` get `empty_color`. Colour
  steps hold about the same number of places each; show `legend` as given.
- **Borders:** `"areas"` = white lines between areas (a state's districts). `"none"` = each
  area's lines in its own colour: India's states are drawn from their districts' outlines, so
  this hides the district lines inside a state.
- Choosing a state switches the map to that state's districts automatically (a new `name`).
- Show "Boundaries: Census 2011 (DataMeet)" (CC BY 2.5 India) on every map.

```js
const geoCache = {};
async function getGeo(name) {
  return geoCache[name] || (geoCache[name] = await (await fetch(`${API}/dashboards/maps/${name}.geojson`)).json());
}

async function drawLeaflet(el, panel, onFilter) {
  el.style.height = `${panel.height}px`;
  const m = panel.map;
  const by = Object.fromEntries(m.areas.map(a => [a.name, a]));
  const colour = f => (by[f.properties.name] || {}).color || m.empty_color;
  const map = L.map(el, {scrollWheelZoom: false, zoomSnap: 0.25});
  map.attributionControl.setPrefix(false).addAttribution('Boundaries: Census 2011 (DataMeet)');
  const layer = L.geoJSON(await getGeo(m.name), {
    style: f => ({fillColor: colour(f), fillOpacity: 1,
                  color: m.borders === 'areas' ? '#ffffff' : colour(f),
                  weight: m.borders === 'areas' ? 0.8 : 1.2}),
    onEachFeature: (f, l) => {
      const a = by[f.properties.name];
      l.bindTooltip(esc(a ? a.tip : f.properties.name), {sticky: true});
      if (a && a.filter) l.on('click', () => onFilter(a.filter));
    },
  }).addTo(map);
  map.fitBounds(layer.getBounds());
  const legend = L.control({position: 'bottomleft'});
  legend.onAdd = () => {
    const d = L.DomUtil.create('div', 'nimbli-legend');
    d.innerHTML = m.legend.map(s => `<div><i style="background:${s.color}"></i>${esc(s.label)}</div>`).join('');
    return d;
  };
  legend.addTo(map);
  return map;                         // keep it; map.remove() before redrawing
}
```

Style `.nimbli-legend` (background, small text, `i` = a 14×10 colour swatch) and
`.leaflet-container` (background) in your theme.

---

## 8a. Reports (PDFs)

Moved to **Part B** (§14–§21) below.

## 9. States to handle

| State | Show |
|---|---|
| Loading | Skeleton tiles in the real layout. On reload, the old content dimmed. |
| `404` from `/filters` or `/view` | "This survey has no merged data yet" + link to **Merge Data** |
| `422` | Show `detail` near the filter bar (e.g. "No values for Kerala in 2018-2019; pick another period or place.") and go back to the previous filters |
| `meta.prepared = false` | The "Preparing figure details…" note (§6.6) |
| Empty section | Leave the section out |
| One box fails to draw | That box says "This chart could not be drawn"; the rest of the page stays |
| Network error | "Couldn't load the dashboard" + Retry; keep the last good content |
| `ahead.status = "updating"` | "Estimates are being updated." in the Looking ahead area; no old numbers |
| `ahead.status = "older_period"` / `"outdated"` | The `ahead.notes` line, no panels (§6.4a) |
| `ahead.status = "none"` | Leave Looking ahead out |

---

## 10. Configure screen

One configuration per survey, shared by everyone who opens it.

### 10.1 Figures: `GET /dashboards/{id}/figures`

```json
{ "id": "KPI-01", "key": "KPI-01", "label": "Total Population", "group": "Census", "unit": "persons",
  "theme": "Demography", "direction": "neutral", "kind": "count",
  "how": { "label": "default", "direction": "dictionary", "theme": "dictionary", "kind": "dictionary" },
  "base": null, "reported_only": false, "added": false }
```

`group` is where the figure came from: `"Census"`, `"HMIS"`, `"Website"`, or `"Uploaded file"`
for a figure from a file the user uploaded (columns named `upload_…` in the merged table, and rates
worked out from two figures of one file). Show the group as given;
a figure name that exists in two groups gets " (uploaded file)" added to the uploaded one's `label`.

A table: Name (`label`) · Higher is (`direction`: better / worse / neither) · Theme · Kind ·
Hidden. Figures added from a KPI suggestion (§22) carry `"added": true`, so the portal can
show an **Added** badge beside them; they are opt-in (never put on default cards or as the
headline automatically) and can be renamed or placed on cards here like any other figure.
Next to each value a badge from `how`:

| `how` | Badge |
|---|---|
| `person` | "Set by a person" |
| `dictionary` | "From dictionary" |
| `assistant` | "AI guess" |
| `default` | none |

Editable: name, direction (`up` / `down` / `neutral`), theme, kind (`count` / `rate`), hidden.
Name ≤ 255 characters, theme ≤ 120.

### 10.2 Settings: `GET /dashboards/{id}/config`

```json
{ "version": 0, "hidden_figures": [], "headline": null, "cards": null,
  "panels": {}, "dismissed": [], "updated_by": null }
```

`cards: null` = the backend's default choice. `panels` = `{ "<panel key>": {"hidden": true, "pinned": true, "chart": "ranking"} }`.

### 10.3 Saving: `PATCH /dashboards/{id}/config`

Send `based_on_version` (the `version` you loaded), `updated_by` (the portal user id) and
**only what changed**:

```json
{
  "based_on_version": 3,
  "updated_by": "user-17",
  "figures":  { "KPI-21": { "direction": "down", "label": "Infant deaths per 1,000" },
                "KPI-03": { "hidden": true } },
  "headline": "KPI-10",
  "cards":    ["KPI-10", "KPI-12", "KPI-01"],
  "panels":   { "explore.map": { "chart": "ranking" }, "explore.movers": { "hidden": true },
                "explore.table": { "pinned": true } },
  "findings": { "data_warning:KPI-19": { "dismissed": true } }
}
```

- A figure value sent as `""` or `null` clears a person's correction (back to dictionary/AI).
- `cards`: at most 8. `findings` keys are the findings' `dismiss_key`; `{"dismissed": false}` un-hides.
- `panels.<key>.chart` must be one of that panel's `alternatives`.
- **200** → the new settings (new `version`); reload the dashboard.
- **409** `{ "detail": …, "version": 4 }` → someone saved meanwhile: reload the settings, tell
  the user, keep their unsaved edits so they can apply them again.
- **422** → show `detail` (bad direction, too many cards, unknown figure, too long).

### 10.4 "Re-check figure details": `POST /dashboards/{id}/prepare`

Runs by itself after every merge; the button is for a manual re-run. Answers `202 {"job_id": "…"}`;
poll `GET /jobs/{job_id}` until `succeeded` / `failed`, then reload `/figures`. It only
guesses meanings (direction, theme, readable name) for figures the dictionary doesn't know;
it never changes numbers and never overrides a person's or the dictionary's value.

> Until the backend migration `c91d2e7a5f30` is applied on a server, Configure saves and
> "Re-check" fail there; the dashboard itself still works with default settings.

---

## 11. Speed

- `/view`: about 1 s for the first request of a survey, 0.1–0.4 s after that (survey 101,
  all of India). Ask with the full set of filters once per change; don't call per keystroke.
- `/filters` and `/view` can be called in parallel on load.
- Map outlines: fetch each name once per page (they are cached a day).
- Destroy what you replace (`chart.destroy()`, `map.remove()`); 15+ live charts otherwise leak memory.

---

## 12. Laravel must not

- Compute, sum, average, round, re-rank or re-derive any number. Format only what isn't
  pre-formatted (`*_text` fields are final).
- Change mark colours, recolour good/bad, or drop flags and notes.
- Add panels, findings or charts of its own on this page, or build chart-specific code.
- Keep calling the old Laravel dashboard computations for this page once switched.

---

## 13. Checklist and test scenarios

**Build checklist**

- [ ] ApexCharts 3.54.1 and Leaflet 1.9.4 loaded; light and dark defaults set (§7.2)
- [ ] Filter bar from `/filters`, counts shown, `defaults` applied, filters in the query string
- [ ] Findings tiles: sentence, proof chart, "Explore this", "Hide" (dismiss_key)
- [ ] Cards: value, change with verdict colour, fixed reference, flags, definition tooltip
- [ ] Where to act + Explore grids by `size` / `height`; each panel drawn by its `renderer`
- [ ] Click on any chart item / table row / finding merges `filter` and reloads
- [ ] Chart-type switcher via `/panel`, same `key` replaced
- [ ] Leaflet map component: outlines per `map.name`, colours, legend, borders, no tiles, attribution
- [ ] Data notes; footer with sources and merge date; "Preparing…" note
- [ ] (Optional) Insights view from `sections: [..., "insights"]`: overall list, Where to focus (clickable), indicator blocks, Looking ahead with the fixed footnote
- [ ] Looking ahead: `sections.ahead` panels with their `sentence`, the `footnote` once beneath, all four `ahead.status` cases (§6.4a); estimates never edited
- [ ] Export CSV link with current filters
- [ ] Configure: figures with badges, settings, PATCH with version, 409 handling, Re-check
- [ ] Loading, 404, 422, box-error and network-error states

**Scenarios to try**

| Survey | Do | Expect |
|---|---|---|
| 101 (Census + HMIS, all India) | Open with no filters | All India, state-level charts, an India map, 5 findings, no empty boxes |
| 101 | Click Bihar on the map | Scope Bihar; the map becomes Bihar's districts; district list appears |
| 101 | Level = district at All India, click a bar | Opens that district (its state is filled in) |
| 101 | Switch the map to "Ranking" | The same box shows a ranking; nothing else changes |
| 101 | Hide a finding, reload | It's gone for everyone; `config_version` went up |
| 102 (Website-only, live feeds) | Open | State figures; no change arrows or trends (one snapshot) |
| 102 | Choose Meghalaya | Meghalaya's district map, not India |
| Survey with ≥5 recent yearly periods, after a merge | Open, then wait for the run | First `updating`, then `ready` with panels; sentences say "up from"/"down from" |
| Same survey | Choose an older year | `older_period` note, no panels |
| Survey whose data ends years ago (e.g. 2019-2020) | Open | `outdated` note "No estimates: the latest data is for 2019-2020, too far back…", no panels |
| Survey with fewer than 5 periods | Open | `none`: no Looking ahead section |
| Any | Pick a period + state with no values | 422 message, previous filters kept |
| Any unmerged survey | Open | "No merged data yet" + link to Merge Data |

---

# Part B: Reports (PDFs)

## 14. What the Report page does

The admin picks the same filters as on the Dashboard, the places, and one of four designs, then
clicks **Generate**. The backend makes **one PDF per place in the background**, stores each on
S3, and lists them under **View** with **Download** and **Share**. Each PDF is printed from the
Dashboard's own answer for that place (`/view` + insights), so a report always matches what the
Dashboard shows for the same filters, including Configure's settings.

```
┌───────────────────────────────────────────────────────────────────────────┐
│ Filters:  Period ▾   Level ▾   Theme ▾   Indicator ▾          (as §5)      │
│ Places:   [x] All India   [ ] All states                                  │
│           State ▾ Bihar   District ▾ (optional)   [+ Add]                 │
│           chips:  All India ×   Bihar ×   Patna, Bihar ×                  │
│ Design:   ┌──────┐   ┌──────┐   ┌──────┐   ┌──────┐   (cover pictures;   │
│           │cover │   │cover │   │cover │   │cover │    click = inside     │
│           └──────┘   └──────┘   └──────┘   └──────┘    page too)         │
│           (●)Blocks  ( )Radial  ( )Triangles ( )Mosaic                    │
│ Survey name on cover: [ Maternal health review 2025 ]      [ Generate ]   │
├───────────────────────────────────────────────────────────────────────────┤
│ View                                                                      │
│ 03 Dec 2026 12:40 · Blocks · 2024-2025 · Health      [Download all]       │
│   All India      9 pages   [Download] [Share]                             │
│   Bihar          9 pages   [Download] [Share]                             │
│   Patna, Bihar   failed: No values for Patna in 2024-2025 …               │
│ 03 Dec 2026 12:41 · Mosaic · running 2/36 · Kerala  ▓▓░░░░░░               │
└───────────────────────────────────────────────────────────────────────────┘
```

## 15. Endpoints

| Call | Use |
|---|---|
| `GET /dashboards/{survey_id}/filters?…` | Period, level, theme and indicator options, and the states/districts for the places picker (§16) |
| `GET /dashboard-report/designs` | The design picker, with a picture of each design |
| `POST /dashboard-report/reports` | Generate: starts the job, 202 (§17) |
| `GET /dashboard-report/reports/{job_id}` | One job's progress and files (§18) |
| `GET /dashboard-report/reports?survey_id=&limit=20` | The View list, newest first (§19) |
| `GET /dashboard-report/reports/{job_id}/files/{slug}.pdf` | Opens one PDF: **302** to S3 (§20) |
| `GET /dashboard-report/reports/{job_id}/all.zip` | Every PDF of the job as one zip |

All under the same `/etl` base as Part A. Same error format (§2). Every call carries the
portal's signed note, like Part A.

`GET /dashboard-report/options` and `POST /dashboard-report/summary` belong to the older
overview page; the new Report page doesn't need them.

## 16. Building the form

**Filters.** Reuse the Dashboard's filter bar (§5) *without* state and district: period,
level, theme, indicator, from `GET /dashboards/{id}/filters`. Same rules: clear the
indicator when the theme changes; leave a control empty to get the default.

**Places.** A list of chips, at most 60:

- "All India" = `{"state": "All India"}`.
- A state = `{"state": "Bihar"}`, from `/filters` → `states[].name`.
- A district = `{"state": "Bihar", "district": "Patna"}`: after a state is picked, call
  `/filters?state=Bihar&period=<period>` and use `districts[].name`. A district always names its state.
- "All states" checkbox = `all_states: true` (adds every state of the survey; you don't list them).
- Duplicates are dropped by the backend; All India is always printed first.

**Design.** `GET /dashboard-report/designs`:

```json
[{ "key": "radial_tiles", "label": "Radial Tiles", "colours": ["#26327D", "#2E6CB0", "#69BDD7", "#A53334"],
   "previews": { "cover": "https://surveypoint-images.s3.ap-south-1.amazonaws.com/nimbli-reports/designs/radial_tiles/cover-1a2b3c4d.png?X-Amz-…",
                 "page":  "https://surveypoint-images.s3.ap-south-1.amazonaws.com/nimbli-reports/designs/radial_tiles/page-5e6f7a8b.png?X-Amz-…" },
   "expires_at": "2026-12-09T06:10:00+00:00" },
 { "key": "triangles",    "label": "Triangles",    "colours": ["#26327D", "#364E9E", "#C95885", "#E7A8C2"], "previews": {…}, "expires_at": "…" },
 { "key": "mosaic",       "label": "Mosaic",       "colours": ["#26327D", "#2E6CB0", "#69BDD7", "#BFE3EF"], "previews": {…}, "expires_at": "…" },
 { "key": "blocks",       "label": "Blocks",       "colours": ["#26327D", "#A53334", "#69BDD7", "#F2C9D9"], "previews": {…}, "expires_at": "…" }]
```

Show each design as a picture card: `previews.cover` (the coloured front cover, portrait, 600 px
wide) with `label` under it; on click or hover, show `previews.page` (the first inside page, "At a
Glance") beside it so the admin sees the inside colours too. Both are pictures of a sample report
("Sample survey · Bihar"), not of this survey.

- The links are signed S3 links: load them straight in `<img src>` (no proxy route needed). They
  work until `expires_at` (one hour); if the page stays open longer, call `/designs` again for
  fresh links. The browser may cache the images: a changed picture gets a new name.
- A preview can be `null` (picture not built, or S3 unreachable); then show the four `colours`
  as swatches, as before. On a server without S3 the links point at our own
  `GET /dashboard-report/designs/{key}/{cover|page}.png` and `expires_at` is `null`.

A picture card, as a sketch (the radio's `value` is still `key`):

```html
<label class="design-card">
  <input type="radio" name="design" value="blocks">
  <img src="{previews.cover}" alt="Blocks: cover" loading="lazy" width="150">
  <!-- previews.cover null → the four colours as swatches instead -->
  <span>Blocks</span>
  <a href="{previews.page}" target="_blank">See an inside page</a>
</label>
```

Pre-select the design of the newest entry
in the View list (§19); with none, leave it unselected and send no `design`: the backend
uses the survey's last design, else `blocks`.

**Survey name.** Send the portal's survey name as `survey_name` (max 120 characters); it is
printed on the cover. The backend doesn't know survey names; without it the cover says "Survey 102".
It is printed as sent, also in a Hindi report (send a Hindi name if the survey has one).

**Language.** From `/filters` → `languages` (§5.1), sent as `language` (`"en"` default, `"hi"`).
A Hindi report is the same report translated: headings in fixed Hindi, places in Devanagari,
sentences, indicator names and notes translated by Google Translate (or Sarvam). Numbers are never translated: a
translated sentence whose numbers differ from the English is printed in English instead, and
the Notes page says how many texts stayed in English. The first Hindi report of new data takes
longer (each new text is translated once, then reused).

## 17. Generate: `POST /dashboard-report/reports`

```json
{ "survey_id": 102,
  "filters": { "period": "2024-2025|MonthUpToMarch", "level": null, "theme": "Health", "indicator": "KPI-10" },
  "places": [{ "state": "All India" }, { "state": "Bihar" }, { "state": "Bihar", "district": "Patna" }],
  "all_states": false,
  "design": "blocks",
  "survey_name": "Maternal health review 2025",
  "language": "hi" }
```

**202** `{"job_id": "5c1e…", "status": "queued", "design": "blocks", "language": "hi"}`. Add a "queued" row
to the top of the View list straight away and start polling (§18).

Checked before the job starts (the answer comes at once, not after a failed job):

| Answer | When | Show |
|---|---|---|
| 422 `"Choose at least one place, or all states."` | no places and `all_states` false | `detail` by the button |
| 422 `"Unknown design …"` | design not one of the four | `detail` |
| 422 `"Unknown language …"` / `"Reports in Hindi need the translation service …"` | a code not in `languages`, or Hindi while the server has no translation key | `detail` by the Language control |
| 422 (filter text, as on the Dashboard) | period, theme or indicator the survey doesn't have, or no values for the first place in that period | `detail` near the filters |
| 422 (list `detail`) | the **old body**: `period`, `cards`, `headline` at top level, or `places` as plain strings (`["Bihar"]`) | Fix the request: filters go in `filters`, places are objects; cards and headline come from Configure |
| 404 | the survey has nothing merged | "This survey has no merged data yet" |

Only the first place is checked up front; another place without values fails on its own
inside the job (§18), the others still print.

Jobs run **one at a time** on the server (one report browser): a second Generate waits as
`queued` until the first is done. Each place takes a few seconds; "All states" (30+ places)
takes minutes. The user can leave the page; the job carries on.

## 18. Progress: `GET /dashboard-report/reports/{job_id}`

Poll every 2–3 s while `status` is `queued` or `running`; stop at `succeeded` or `failed`.

```json
{ "job_id": "5c1e…", "status": "running", "progress": "2/3 · Bihar", "error": null,
  "request": { …the POST body, with design filled in… },
  "files": [
    { "place": "All India", "state": null, "district": null, "slug": "all-india",
      "status": "succeeded", "error": null, "design": "blocks", "layout": "themed", "language": "en",
      "stored": "s3", "bytes": 812345, "pages": 9, "period": "2024-2025 · Full year (Apr–Mar)",
      "url": "/dashboard-report/reports/5c1e…/files/all-india.pdf",
      "presigned_url": "https://surveypoint-images.s3.ap-south-1.amazonaws.com/nimbli-reports/state/5c1e…/all-india.pdf?X-Amz-…",
      "expires_at": "2026-12-03T07:15:00+00:00" }
  ],
  "zip_url": "/dashboard-report/reports/5c1e…/all.zip" }
```

- `progress`: show as is ("2/3 · Bihar" while running, "Done: 2 of 3 report(s)" at the end).
  The number after the slash is the total, also with `all_states`.
- `files` **grows** as places finish: show each place as soon as it appears, with its
  Download; places not yet listed are still waiting.
- **Per place:** `status` `succeeded` → Download + Share. `failed` → show `error` (e.g. "No
  values for Patna in 2024-2025 …"); the other places are unaffected.
- **Whole job:** `succeeded` = at least one PDF was made (some places may still have failed:
  check each). `failed` = none could be made (`error` says why, each place has its own error).
  A job cut off by a server restart is `failed` with "Interrupted: the server restarted…";
  Generate again.
- `layout: "simple"`: printed in the old plain layout because the server has no report
  browser (Chromium) installed; show a small "simple layout" tag. Districts can't be printed
  that way and fail with an install hint. Goes away once Chromium is installed on the server.
- `zip_url` appears once any PDF is ready.
- **Language:** each file has `language`; a non-English file's `slug` ends in `-hi`
  (`bihar-hi.pdf`) and carries `kept_english` (texts left in English; 0 = all translated).
  A place whose translation service failed is `failed` with the reason (e.g. "Google Translate:
  the API key was refused…"). The View list entries (§19) carry `language` too.

## 19. The View list: `GET /dashboard-report/reports?survey_id=102`

```json
{ "reports": [
  { "job_id": "5c1e…", "status": "succeeded", "progress": "Done: 2 of 3 report(s)", "error": null,
    "created_at": "2026-12-03T07:10:02+00:00", "design": "blocks",
    "filters": { "period": "2024-2025|MonthUpToMarch", "level": null, "theme": "Health", "indicator": "KPI-10" },
    "survey_name": "Maternal health review 2025",
    "files": [ …same entries as §18… ],
    "zip_url": "/dashboard-report/reports/5c1e…/all.zip" } ] }
```

- Newest first; `limit` 1–50 (default 20). Read it when the page opens and after a job ends.
- `created_at` is UTC: show it in IST.
- Show the filters in words from your `/filters` labels (period `label`, theme name, indicator
  `label`); they are the keys that were sent.
- The list is kept by the backend (from its jobs table): the portal needs no table of its own.
- Entries `queued`/`running` here: poll them as in §18 (e.g. after a page reload mid-job).

## 20. Download and Share

**Paths are relative.** `url` and `zip_url` start at `/dashboard-report/…`: put the API base
in front (`https://<host>/etl/dashboard-report/reports/…/files/bihar.pdf`).

**Download** (opens the PDF in a new tab):

```html
<a href="https://<host>/etl/dashboard-report/reports/5c1e…/files/bihar.pdf" target="_blank" rel="noopener">Download</a>
```

`url` is our stable address. It answers **302** to a fresh presigned S3 link, which the browser
follows and opens. Add `?download=true` to save the file instead of opening it.
`presigned_url` is the same S3 link made in advance: you may open it directly while
`expires_at` is in the future (5 minutes after the list was read); after that it no longer
works, so re-read the list or use `url`. **Simplest: always link `url`.**

If Laravel calls the API **from its own server** (a proxy route instead of the browser
reaching `/etl` directly), its HTTP client must **not follow** the redirect: pass the 302 on to
the browser, or the PDF goes through Laravel and the S3 link is used from the wrong place:

```php
// routes/web.php: a stable portal link for one report (also the one to Share)
Route::get('/reports/{job}/{slug}.pdf', function (string $job, string $slug) {
    $r = Http::withoutRedirecting()
        ->get(config('services.etl.url')."/dashboard-report/reports/{$job}/files/{$slug}.pdf",
              request()->only('download'));
    if ($r->status() === 302) {
        return redirect()->away($r->header('Location'));      // the presigned S3 link
    }
    if ($r->successful()) {                                     // a server without S3 sends the file itself
        return response($r->body(), 200, ['Content-Type' => 'application/pdf',
                                          'Content-Disposition' => $r->header('Content-Disposition')]);
    }
    abort(404);
});
```

A server without S3 configured (local/dev) answers `url` with the PDF itself (200,
`application/pdf`) instead of a 302, and `presigned_url` is `null`. Linking `url` works in both cases.

**Share** (WhatsApp etc.) is the portal's: share **your own route** (a link that doesn't
expire, checked by the portal). When it is opened, the portal calls
`GET /dashboard-report/reports/{job_id}/files/{name}.pdf` from its server with a note
(`role: "system"`, the report's survey) and sends the person to the fresh `presigned_url`.
**Never share our stable `url`** (it needs a note, and the public `/etl` address is being
closed) **nor `presigned_url`** (it stops working after 5 minutes). PDFs are kept until removed; nothing deletes them automatically yet.
Reports made with the old body before this change stay in the View list and still download.

**Download all** = `zip_url` with the base (`reports_<job>.zip`, built on request; large jobs take a moment).

| Answer | When |
|---|---|
| 404 `"No such report file."` | wrong slug, a place that failed, or the file is gone |
| 404 `"Report job not found."` | unknown job id |

## 21. What is in the PDF

Laravel doesn't build or change anything in the PDF; this is for describing it to users.

1. **Cover** in the chosen design: survey name, place, period, theme and indicator, date made, Sambodhi logo.
2. **At a Glance**: the cards, then "The story in brief": the top 3 overall insights.
3. **Overall insights** and **Where to focus**: places that need attention (place · behind on ·
   worse on · why) and the indicators that need attention.
4. **Indicator by indicator**: each indicator's value with 2–3 insight sentences and a small trend.
5. **Looking ahead** (when there is an estimate): the estimates with the main indicator's
   chart and the footnote of §6.7.
6. **Evidence in brief**: the main indicator's map, ranking and full table.
7. **Notes & sources**, then the back cover. Page numbers "page X of N" in the footer.

The insight pages (2–5) are being added now; until they land, PDFs show the Phase 1 layout
(cards, key findings with charts, evidence). The API in this part doesn't change either way:
new PDFs simply get the new pages.

### Report checklist

- [ ] Filters from `/dashboards/{id}/filters` (no state/district), theme clears indicator
- [ ] Places: All India, states, districts (via `/filters?state=`), All states, max 60
- [ ] Design picker shows `previews.cover` per design (inside page `previews.page` on click/hover); swatches when a preview is `null`; pre-selected from the newest report
- [ ] Preview `<img>` loads straight from the S3 link (no proxy); page open past `expires_at` → `/designs` fetched again
- [ ] `survey_name` sent; 202 → row added and polled; 422/404 `detail` shown
- [ ] Places appear as they finish; failed places show `error`; "simple layout" tag
- [ ] View list on open and after each job, IST times, filters in words, running jobs polled
- [ ] Download opens `url` (with `/etl` base) in a new tab; proxy passes the 302 on
- [ ] Share uses a non-expiring link, never `presigned_url`; Download all = `zip_url`

### Report scenarios to try

| Survey | Do | Expect |
|---|---|---|
| 101 | All India + Bihar, design Blocks | 2 PDFs, All India first, Blocks colours on the cover |
| 101 | Bihar + "Patna, Bihar", theme Maternal Health | District PDF compares Patna with Bihar's districts; only that theme's figures |
| 101 | All states | One PDF per state; progress counts to the total |
| 101 | A place with no values in the period (not first) | That place `failed` with its message; the others succeed |
| 102 | Meghalaya, any design | PDF from Website/live-feed figures; no change arrows (one snapshot) |
| Any | Send the old body (`period`, `cards` at top level, `places: ["Bihar"]`) | 422 |
| Any | Download, wait 10 minutes, Download again from the same list | Still opens (via `url`) |
| Any | Open the Report page | Each design shows its cover picture; clicking shows the inside page; pictures are the sample report ("Sample survey · Bihar"), the same for every survey |
| Any | Keep the Report page open over an hour, then open a design's picture | Fresh links after `/designs` is fetched again; no broken image |

---

# Part C: KPIs page — suggested indicators

An admin can ask the backend for up to 10 ratio KPIs built from the survey's own merged data,
and add them one at a time. An added KPI becomes a regular Dashboard figure: it appears on
the KPIs page under `added`, in the Dashboard's **Indicator** drop-down, in **Configure** (with
`"added": true`), and in maps, rankings, findings, and PDF reports.

---

## 22. Reading KPIs and added KPIs: `GET /kpi/dashboard?survey_id=`

`GET /kpi/dashboard?survey_id=101` keeps its existing `kpis` list (the 28 fixed cards) and adds
an `added` array:

```json
{
  "survey_id": 101,
  "places": 1440,
  "summary": { "total": 28, "available": 24 },
  "kpis": [ ... ],
  "added": [
    {
      "id": "0a1b2c3d...",
      "figure_id": "kpi_0a1b2c3d...",
      "added": true,
      "name": "Deliveries per 1,000 people",
      "domain": "Maternal Health",
      "aggregation": "ratio_of_sums",
      "source_formula": "Total deliveries ÷ Total population × 1,000",
      "meaning": "Recorded deliveries per 1,000 residents.",
      "unit": "per 1,000",
      "latest_snapshot": 18.4,
      "value_text": "18.4",
      "scope_text": "All India · 2019-2020 · Full year (Apr–Mar)",
      "available": true,
      "reason": null,
      "data_quality_flag": null
    }
  ]
}
```

- Show `added` in its own section under the 28 cards, with `value_text` (or `"—"` when
  `available: false`), `scope_text`, `source_formula`, and a **Remove** button.
- When a later merge drops one of its columns, `available` is `false` and `reason` says why
  (the KPI is hidden from the Dashboard and PDFs until a merge brings the column back).
- When a percentage is over 100%, `data_quality_flag` is set: show a small quality badge.

### 22.1 `key_figures`: the Dashboard KPIs tab for any survey (2026-12-17)

The 28 fixed cards are Census + HMIS only, so a survey built from Website tables, uploaded
files or live feeds showed mostly "unavailable". `GET /kpi/dashboard` now also returns
`key_figures`: **this survey's own key figures**, from any source. Build the Dashboard KPIs
tab from `key_figures`; `kpis` (the 28) and `added` stay unchanged so you can switch when
ready (the 28 appear inside `key_figures` anyway when the survey has Census and HMIS).

Order: the Dashboard's cards (Configure's, else its default six), then the other named
figures, rates worked out from two figures, and added KPIs. Hidden figures (Configure) are
left out. The number is the Dashboard's own for `scope_text`.

```json
"key_figures": [
  {
    "figure_id": "web_abdm_abha_cards_created",
    "key": "web:e939d7b3-0e15-4d2d-91ec-1d059b2304e7:abha_cards_created",
    "name": "ABHA cards created",
    "theme": "Health Services",
    "unit": "",
    "kind": "count",
    "direction": "up",
    "source": "Website: health.example.gov.in",
    "formula": "As reported by Website: health.example.gov.in",
    "meaning": null,
    "value": 1100.0,
    "value_text": "1,100",
    "scope_text": "Bihar · 2019-2020",
    "available": true
  }
]
```

- Columns to show: `name`, `theme`, `source`, `formula`, `unit`, `value_text` (`"—"` when
  `available` is false, with `reason` as a tooltip), `scope_text`.
- `meaning` is set for the named cards and added KPIs; `null` otherwise.
- `data_quality_flag` (a % over 100): small quality badge, as for `added`.
- `source` is one of `Census 2011`, `HMIS`, `Website: <site>`, `Uploaded file: <name>`.

---

## 23. Suggesting indicators: `POST /kpi/suggestions` & `GET /kpi/suggestions`

```
KPIs › Dashboard KPIs                                    [ + Suggest indicators ]
  KPI-01 Total Population ............ 121.09 Cr
  …
  Added
  Deliveries per 1,000 people ........ 18.4      (All India · 2019-2020)  [Remove]

┌ Suggested for this survey (8) ─────────────────────────────── [Suggest again] ┐
│ Deliveries per 1,000 people   18.4   Total deliveries ÷ Total population × 1,000 │
│   Shows how many births the health system records for its population.  [Add]   │
│ Full ANC share                62.1%  ANC 4+ visits ÷ ANC registrations × 100    │
│   …                                                                    [Add]   │
└────────────────────────────────────────────────────────────────────────────────┘
```

1. **On page open:** call `GET /kpi/suggestions?survey_id=101`. If it returns items, show the
   panel with them so reopening the page needs no new model call. If `[]`, keep the panel
   closed until the admin clicks **+ Suggest indicators**.
2. **Clicking "+ Suggest indicators" or "Suggest again":**
   `POST /kpi/suggestions` `{ "survey_id": 101 }` → `202 { "job_id": "...", "status": "queued" }`.
   Poll `GET /jobs/{job_id}` every 2 s until `status` is `"succeeded"` or `"failed"`.
   - `result`: `{ "survey_id": 101, "suggestions": [...], "proposed": 14, "dropped": 6, "dropped_because": {...} }`.
   - Each suggestion has `{ id, status, name, definition, why, formula, unit, direction, theme, value, value_text, scope_text, figure_id }`.
   - A new run replaces the survey's unadded suggestions (never its added KPIs).

---

## 24. Adding and removing: `POST /kpi/added` & `DELETE /kpi/added/{id}`

- **Add:** `POST /kpi/added` `{ "survey_id": 101, "suggestion_id": "<id>", "user_id": "<optional>" }` → `201` with the added KPI (`figure_id` set). Reload `GET /kpi/dashboard` and `GET /kpi/suggestions` (or remove it from the suggestions panel). Only a stored suggestion's `id` is accepted; there is no endpoint to type a custom formula.
- **Remove:** `DELETE /kpi/added/{id}?survey_id=101` → `204`. Reload `GET /kpi/dashboard`. Removing deletes the figure from the Dashboard, Configure, Nima, and future PDFs.
- **Configure tag:** on `GET /dashboards/{id}/figures`, added KPIs have `"added": true` (and `id` starting with `kpi_`). Show an **Added** tag beside them. They are opt-in: adding a KPI never changes default cards or the headline automatically.

---

## 25. States & errors to handle

> **Years (2026-12-15):** periods can be calendar (`2019`), April–March (`2019-2020`) or part years (`2024 (till April)`); see §5.1 and `docs/frontend-guide.md` §10.5. Show labels as given; never parse a year as a number.


| Answer / state | When | Show |
|---|---|---|
| `POST /kpi/suggestions` → `409` | A suggestion run for this survey is already running; `detail.job_id` has its id | Poll `detail.job_id` instead of starting another |
| Job `succeeded` with `suggestions: []` | No candidate pairs passed the checks (e.g. a survey with only 1 numeric column) | "No new ratio indicators could be suggested for this survey." |
| `429` (on `POST /kpi/suggestions`, `POST /kpi/generate`, `POST /kpi`) | Daily shared model token limit reached | Show `detail` (same message as Nima) |
| `503` (on any `/kpi/suggestions` or `/kpi/added` call) | `dash_kpis` migration not applied yet | Show `detail` ("apply the migration"); Dashboard itself is unaffected |
| `POST /kpi/added` → `409` | Already added, same numerator/denominator already added, or 30 added KPIs reached | Show `detail` and refresh the list |
| `POST /kpi/added` → `404` | Suggestion was replaced by a newer "Suggest again" run | Show `detail` and refresh suggestions |

---

## 26. Auto-generate & Ask with a prompt (background jobs)

`POST /kpi/generate` and `POST /kpi` now use the same `gpt-oss` model as Nima and run as
background jobs (`kpi_generate` and `kpi_prompt`), returning `202 { "job_id": "...", "status": "queued" }`
instead of blocking the request. Poll `GET /jobs/{job_id}` until `succeeded` or `failed`;
`job.result` has the same shape the endpoints previously returned directly.

---

## 27. Template Indicators tab: this survey's indicators and the Sambodhi template (2026-12-17)

The tab gets two views. Spec: `docs/superpowers/specs/2026-12-17-dynamic-kpis-design.md`.

```
[ This survey's indicators ]   [ Sambodhi template (227) ]
```

### 27.1 This survey's indicators (opens first): `GET /kpi/indicators?survey_id=`

Every figure the survey has, from any source, grouped by theme. Same row fields as
`key_figures` (§22.1). Optional filters `theme` and `source` (a prefix: `Website`,
`Uploaded file`, `HMIS`, `Census`). `themes` counts every figure, for the theme drop-down.

```json
{
  "survey_id": 5000,
  "themes": { "Health Services": 1, "Website": 2 },
  "indicators": [ { "figure_id": "web_abdm_abha_cards_created", "name": "ABHA cards created", "...": "as in §22.1" } ]
}
```

Nothing here is "unavailable": it lists only what the survey has. `404` when nothing is merged.

### 27.2 Sambodhi template: `GET /kpi/template?survey_id=`

The 227 indicators in template order, each saying how **this survey** covers it. Optional
filters `theme` and `coverage`.

`summary` (the theme table) counts **only the themes this survey's data supports**: at least one
indicator `recipe` / `matched` / `proxy` with a value (§28). Use its keys for the theme drop-down.
`indicators` still lists all 227, so "Pick another column" works for any indicator. A filled
indicator with no value in any period is `not_in_survey` ("No value in any period of this
survey's data."). A state-only rate in a survey of several states has no India-wide value:
`value` is null, `reason` says so, and it still counts (Compute shows it per state).

| `coverage` | Meaning | Show |
|---|---|---|
| `recipe` | the fixed Census/HMIS recipe, and this survey has its data | `value_text` |
| `proxy` | the recipe's HMIS stand-in for a survey we don't hold (e.g. NFHS-5) | `value_text` + a "stand-in" tag |
| `matched` | a figure of this survey from any source fills it; `match` says which and how | `value_text` + a tag from `match.how`: `rule` = "Matched automatically", `assistant` = "Matched by the assistant, check it", `person` = "Chosen by <someone>" |
| `not_in_survey` | a recipe or match exists, but this survey lacks the data | `reason` |
| `unavailable` | nothing can answer it yet | `reason` |

```json
{
  "survey_id": 5000,
  "summary": { "Demographic": { "recipe": 1, "unavailable": 12, "not_in_survey": 11 } },
  "indicators": [
    {
      "id": "communicable_diseases__tb_deaths_hmis_2019_20",
      "theme": "Communicable diseases",
      "name": "TB deaths\n HMIS (2019-20)",
      "definition": "Number of deaths due to TB (HMIS, 2019-20).",
      "template_source": "",
      "status": "unavailable",
      "coverage": "matched",
      "unit": "",
      "value": 29.0,
      "value_text": "29",
      "scope_text": "Bihar · 2023-2024",
      "match": {
        "figure_id": "web_tb_report_tb_deaths",
        "figure_label": "Tb deaths",
        "source": "Website: health.example.gov.in",
        "how": "rule",
        "evidence": "same name and unit"
      },
      "year_note": "Template asks for 2019-20; this value is for 2023-2024",
      "reason": null
    },
    {
      "id": "demographic__infant_mortality_rate",
      "coverage": "not_in_survey",
      "value": null,
      "match": null,
      "reason": "HMIS isn't merged in this survey.",
      "...": "other fields as above"
    }
  ]
}
```

- `status` is the old platform-wide label (same as `GET /kpi/catalog`); use `coverage` now.
- `year_note`: show it under the value when set (the value is for another year than the
  indicator names).
- `summary` gives per-theme counts by `coverage` for the theme chips.
- `warning` (only when the `dash_template_matches` migration isn't applied): show it; the view
  then has recipes only.
- Matches are made by the background job `kpi_template_match` after each merge. A freshly
  merged survey may show fewer matches for a minute; reload the view after the job ends, or
  run it again with `POST /kpi/template/match` `{ "survey_id": 5000 }` → `202 {job_id, status}`
  (poll `GET /jobs/{job_id}`; `429` when today's shared AI limit is reached).

### 27.3 Correcting a match: `PATCH /kpi/template/matches`

Next to a `matched` row show **Wrong match** and **Pick another column**; next to a row a
person chose, **Back to automatic**. Anyone with edit access to the survey can do this.

```json
{ "survey_id": 5000, "indicator_id": "<id>", "figure_id": "<figure_id> | null | \"auto\"" }
```

- `figure_id` = one of `GET /kpi/indicators`' `figure_id`s: use this figure (also works on a
  `recipe` row, to override it).
- `null`: the current match is wrong; no later run gives that figure back (`409` when there
  is no match to mark wrong).
- `"auto"`: forget the person's choice and rejections; the next run decides again.
- Answers `200` with the indicator's row as in §27.2; replace that row. `404` unknown
  indicator or figure; `503` migration not applied.
- Corrections survive re-merges and table renames.


## 28. Theme table and Compute Indicators follow the survey (2026-12-17)

Spec: `docs/superpowers/specs/2026-12-17-dynamic-compute-indicators-design.md`. Both tabs show the
**same themes with the same counts**: only themes this survey's data supports (at least one
template indicator filled by a recipe, a matched figure or an HMIS stand-in, with a value).
Place-name rows (State, District) are never counted.

### 28.1 Theme table: `GET /kpi/catalog?survey_id=`

**Laravel change: add `survey_id`** to the call the Template Indicators theme table and the
Compute theme checkboxes already make. Without it the reply is the old platform-wide list.

- `by_theme`: supported themes only, template order, with the same three keys as before, now for
  this survey: `computed` = recipe + matched, `proxy`, `unavailable` = not_in_survey +
  unavailable; `detail` splits them by coverage.
- Compute checkbox label: `"<theme> (<computed + proxy> computable)"`.
- `indicators`: those themes' indicators with `coverage` and `reason` (as §27.2). Filters
  `theme`, `status` (`computed` | `proxy` | `unavailable`, the meanings above).
- `by_theme: {}` + `note` when nothing can be filled yet; show the note.

```json
{
  "survey_id": 950000, "total": 93, "returned": 93,
  "by_theme": {
    "Demographic": {"computed": 2, "proxy": 0, "unavailable": 21,
                    "detail": {"recipe": 2, "matched": 0, "proxy": 0, "not_in_survey": 9, "unavailable": 12}}
  },
  "indicators": [{"id": "demographic__no_of_blocks_census_2011", "theme": "Demographic",
                  "name": "No of Blocks  (Census 2011)", "status": "unavailable",
                  "coverage": "unavailable", "reason": "This Census table is not in the ingested population tables.", "...": "..."}]
}
```

### 28.2 Compute: `POST /kpi/compute`

Same request (`survey_id`, `themes`, `shape`), same `rows` (wide) / `values` (long). What changed:

- Columns = the indicators this survey covers in the chosen themes; each value is the
  Dashboard's number for that place. One row per district (`level: "district"`), or per state
  when the survey has only state rows (`level: "state"`, `state_name` only).
- `themes`: omit for every supported theme. A theme this survey doesn't support is **skipped**
  and named in `notes` (no error), so old checkbox lists keep working.
- `columns[]` (new): one per column, `{indicator_id, indicator, column (the wide key), theme,
  unit, coverage, source, scope_text, year_note}`. Show `scope_text` (the period) and
  `year_note` (a matched figure from another year than the template asks) under the column
  heading. A name the template holds twice gets its theme in brackets in `column`.
- `notes` (new): show each line above the table (skipped themes; columns holding a state's own
  value on each of its districts).
- Long records may carry `state_value: true` (the state's own figure, the source has no district
  figures) and `data_quality_flag` (over 100% or a negative count, kept as on the Dashboard's
  cards).
- `summary`: counts like §28.1 (`computed`, `proxy`, `unavailable`, `detail`,
  `total_indicators`, `failed`); `unavailable[]` lists not-filled indicators with `coverage` +
  `reason`.

```json
{
  "survey_id": 950000, "level": "district", "places": 19,
  "summary": {"total_indicators": 23, "computed": 2, "proxy": 0, "unavailable": 21, "failed": 0,
              "detail": {"recipe": 2, "matched": 0, "proxy": 0, "not_in_survey": 9, "unavailable": 12}},
  "columns": [{"indicator_id": "demographic__population_census_2011", "indicator": "Population (Census 2011)",
               "column": "Population (Census 2011)", "theme": "Demographic", "unit": "persons",
               "coverage": "recipe", "source": "Census 2011",
               "scope_text": "All India · 2019-2020 · Full year (Apr–Mar)", "year_note": null}],
  "values": [{"unique_id": 1022, "state_name": "Bihar", "district_name": "Bhagalpur",
              "indicator_id": "demographic__population_census_2011", "indicator": "Population (Census 2011)",
              "theme": "Demographic", "value": 70.0, "unit": "persons", "status": "computed",
              "coverage": "recipe", "basis": "Census 2011",
              "scope_text": "All India · 2019-2020 · Full year (Apr–Mar)"}],
  "unavailable": [{"id": "demographic__no_of_blocks_census_2011", "name": "No of Blocks  (Census 2011)",
                   "theme": "Demographic", "coverage": "unavailable",
                   "reason": "This Census table is not in the ingested population tables."}],
  "failed": [], "notes": []
}
```

Numbers change from before for HMIS surveys: the old Compute worked row by row (one record per
district per HMIS period, the wide table keeping the first); now each district has one value
at the period `scope_text` names.
