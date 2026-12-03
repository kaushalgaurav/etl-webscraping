# Frontend guide: the Public Sector Dashboard

For the Laravel developers building the new **Public Sector Dashboard** page on top of the
`/dashboards` API. The backend decides everything on this page (which figures, which charts,
the sentences, every number); the portal lays the page out and draws what it is sent.

Live API docs with "Try it out" for every call: `https://<host>/etl/docs` → **dashboards**.
Design background (why each rule exists): `docs/superpowers/specs/2026-12-02-dynamic-dashboard-design.html`.

---

## 1. The contract in five rules

1. **One dashboard per survey.** It shows whatever the survey merged: Census, HMIS, Website
   tables, live feeds. Two surveys can look completely different; that is intended.
2. **The backend computes, Laravel draws.** Never compute, sum, average, round, re-rank or
   re-derive a number. Show the `*_text` fields as they come.
3. **Every chart is an ECharts 5.6 `option`.** Pass it to `chart.setOption(option)` unchanged,
   in **one generic chart box**. No chart-type-specific code, no custom charts.
4. **Only send what passes.** The backend leaves out panels and findings that don't fit the
   data. Never draw a "No data" box; leave the section out.
5. **Flags and notes are never hidden.** A card or panel with `flags` shows them.

---

## 2. Basics

- **Base URL:** the API is under `/etl`: `POST /dashboards/101/view` means
  `POST https://<host>/etl/dashboards/101/view` (or the portal's existing proxy to it).
- **No login, no partner:** no authentication; don't send `partner_id`.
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
│ Data notes (notes)                                       Merged on …      │
└───────────────────────────────────────────────────────────────────────────┘
```

### Page flow

1. **Load:** read the filters from the page's query string → `GET /dashboards/{id}/filters`
   with them → draw the filter bar → `POST /dashboards/{id}/view` with them.
2. **Draw:** `await ensureMaps(view.meta.maps)` (§8), then findings, cards, `sections.act`,
   `sections.explore`, notes.
3. **Filter change or chart click:** merge the new filter (§5.3), put the result in the query
   string, dispose the old chart boxes, call `/filters` and `/view` again. Keep the old
   content on screen, dimmed, until the answer arrives.
4. **Chart-type switch on one panel:** `POST /dashboards/{id}/panel` and redraw only that box (§7.4).
5. **Light/dark switch:** dispose and re-init every box with the other ECharts theme; same JSON.

---

## 4. Endpoints

| Call | Use |
|---|---|
| `GET /dashboards/{survey_id}/filters?period=&state=&district=&level=&theme=&indicator=` | Filter bar options with counts, and `defaults` (§5) |
| `POST /dashboards/{survey_id}/view` | The whole page for one set of filters (§6) |
| `POST /dashboards/{survey_id}/panel` | One panel again, optionally as another chart type (§7.4) |
| `GET /dashboards/maps/{name}.geojson` | Map outlines named in `meta.maps`; register once (§8) |
| `GET /dashboards/{survey_id}/export.csv?<same filters>` | The Explore table as CSV (UTF-8 with BOM) |
| `GET /dashboards/{survey_id}/figures` | Configure: every figure with its meaning (§10) |
| `GET /dashboards/{survey_id}/config` | Configure: the survey's settings + `version` |
| `PATCH /dashboards/{survey_id}/config` | Configure: save changes (409 when stale) |
| `POST /dashboards/{survey_id}/prepare` | Configure: "Re-check figure details" (202 + `job_id`) |

`/view` request body:

```json
{ "filters": { "period": "2019-2020|MonthUpToMarch", "state": "Bihar", "indicator": "KPI-10" },
  "sections": ["findings", "cards", "act", "explore", "notes"] }
```

Both keys are optional. `filters: {}` gives the default page. `sections` limits what is
built (leave it out for the full page). No AI model runs during `/view`, `/panel` or
`/filters`: the same filters always give the same answer.

---

## 5. The filter bar

### 5.1 `GET /filters` response

```json
{
  "periods":   [{ "key": "2019-2020|MonthUpToMarch", "label": "2019-2020 · Full year (Apr–Mar)", "count": 307 },
                { "key": "2026-2027|MonthUpToMarch", "label": "2026-2027 (Website data only)", "count": 113 }],
  "states":    [{ "name": "Andhra Pradesh", "count": 13 }, …],
  "districts": [],
  "levels":    ["state", "district"],
  "themes":    [{ "name": "Child Health", "count": 4 }, …],
  "indicators":[{ "id": "KPI-10", "label": "Institutional Delivery Rate", "theme": "Maternal Health" }, …],
  "defaults":  { "period": "2019-2020|MonthUpToMarch", "state": null, "district": null,
                 "level": "state", "theme": null, "indicator": null }
}
```

| Control | Options from | Value sent | Notes |
|---|---|---|---|
| Period | `periods` | `key` | Show `label`. `count` = figures with a value. |
| State | `states` | `name` | First option **All India** = send `state=All India` (or leave it out). `count` = districts with values; a state with only state-level figures (live feeds) shows `0`. Only states with values **in the chosen period** are listed. |
| District | `districts` | `name` | Empty until a state is chosen. Disable the control when empty. |
| Level | `levels` | `state` / `district` | Only at All India: "show states" or "show all districts". Hide the control when only one level is offered. |
| Theme | `themes` | `name` | Narrows the figures used for findings and Explore. |
| Indicator | `indicators` | `id` | The figure the Explore section is about. Show `label` (already the configured name). Leave empty = the survey's headline figure. Hidden figures are not listed. |

Show each option's `count` in brackets: `Bihar (38)`.

### 5.2 Defaults and the query string

- Keep the current filters in the page's query string, so a link opens the same view.
- Set the controls from `defaults`, not from what you sent: `defaults` is what the page
  actually shows. A survey whose data is all in one state (e.g. Meghalaya only) opens at that
  state although you sent no state.
- After `/view`, `view.filters` is the resolved set (it includes the indicator chosen by
  default). Write it back to the query string.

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
are present.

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
  "key": "explore.ranking", "type": "ranking", "section": "explore",
  "title": "Institutional Delivery Rate: states ranked",
  "why": "36 states with values → sorted bars; top and bottom 10 shown",
  "figures": ["KPI-10"],
  "size": "tall", "height": 580,
  "alternatives": ["dot_plot"],
  "interactions": { "click": "filter" },
  "flags": [],
  "maps": [],
  "option": { … }            // or "rows": [ … ] for the table panel
}
```

| Field | Use |
|---|---|
| `title` | Box heading |
| `why` | Small grey text under the title (why this chart was chosen) |
| `size` | Grid width: `full` = whole row; `half` = half row; `tall` = half row, taller. Stack to one column on phones. |
| `height` | Chart height in px |
| `option` | ECharts option → generic box (§7) |
| `rows` | Only the `table` panel (§7.3) |
| `alternatives` | Chart types this panel can switch to (§7.4). Empty = no switcher. |
| `interactions.click = "filter"` | Items are clickable; show a pointer cursor |
| `flags` | Warning lines under the box |
| `maps` | Map names the option needs (also collected in `meta.maps`) |

`sections.act` ("Where to act") holds 0–2 panels (`act.behind_on_many`, `act.people_affected`);
leave the section out when empty. `sections.explore` is about `filters.indicator`; title the
section "Explore: <indicator label>".

Panel `type`s you may see (for icons/analytics only; draw them all the same way): `trend`,
`ytd_trend`, `current_vs_previous`, `map`, `ranking`, `share`, `movers`, `distribution`,
`spread`, `place_period`, `rank_over_time`, `place_indicator`, `relationship`,
`cross_section`, `breakdown`, `funnel`, `table`, `people_affected`. New types may appear
without any Laravel change.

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
  "generated_at": "03 Dec 2026, 12:22 PM IST", "echarts": "5.6.0",
  "maps": ["in-states"], "sources": ["Census", "HMIS"] }
```

- `maps`: register these before drawing (§8).
- `prepared = false`: small note "Preparing figure details… some figures are shown as neutral
  for now." (`meaning_pending` lists them.)
- `sources`, `merged_at`, `generated_at`: footer text ("Census, HMIS · merged 26 Nov 2026").
- `echarts`: the version the options are written for.

---

## 7. Drawing charts

### 7.1 The one generic chart box

```html
<script src="https://cdnjs.cloudflare.com/ajax/libs/echarts/5.6.0/echarts.min.js"></script>
<script>
const API = '/etl';   // or the portal's proxy

// Once per page: register the map outlines the response needs (§8).
async function ensureMaps(names) {
  for (const n of names || []) {
    if (!echarts.getMap(n)) {
      const res = await fetch(`${API}/dashboards/maps/${n}.geojson`);
      echarts.registerMap(n, await res.json());
    }
  }
}

// One box = one panel. It knows nothing about the chart type.
function drawBox(el, panel, theme, onFilter) {
  el.style.height = `${panel.height}px`;
  const chart = echarts.init(el, theme);              // theme: your registered light/dark theme
  try {
    chart.setOption(panel.option);
  } catch (e) {
    chart.dispose();
    el.textContent = 'This chart could not be drawn.';
    return null;
  }
  chart.on('click', p => { if (p.data && p.data.filter) onFilter(p.data.filter); });
  new ResizeObserver(() => chart.resize()).observe(el);
  return chart;                                        // keep it; call chart.dispose() before redrawing
}
</script>
```

`onFilter(f)` = `mergeFilter(currentFilters, f)` → update the query string → reload (§3).

### 7.2 Theme: the only place style lives

Register one ECharts theme for light and one for dark (`echarts.registerTheme`): text
colours, axis lines and labels, grid lines, tooltip background, background, font family.
The options leave text and axis colours to your theme; **mark colours** (bars, map shading,
good/bad green/red, the highlighted place) come inside the option and must not be changed.

### 7.3 The table panel

`type: "table"` has `rows` instead of `option`:

```json
{ "place": "Daman & Diu", "value": 100.0, "value_text": "100.0%",
  "previous": 99.85, "change": 0.15, "change_text": "+0.2 pts",
  "rank": 1, "flags": [], "filter": { "state": "Daman & Diu" } }
```

Columns: Place · Value (`value_text`) · Change (`change_text`, "—" when null) · Rank
(empty when null: flagged values are not ranked) · Flags. Rows come sorted; you may let the
user re-sort by a column, but never recompute. Clicking a row = `onFilter(row.filter)`.
"Export CSV" = link to `/dashboards/{id}/export.csv` with the current filters as query string.

### 7.4 Switching a panel's chart type

When `alternatives` is not empty, show a small switcher in the box header (e.g. "Map | Ranking").

```http
POST /dashboards/{survey_id}/panel
{ "key": "explore.map", "filters": { …current filters… }, "chart": "ranking" }
```

The answer is one panel with the **same `key`**; replace that box with it (dispose the old
chart first). `chart` omitted or equal to the panel's own type = the original chart. To keep
the choice for everyone, save it in Configure (§10.3); otherwise it lasts until the next reload.

---

## 8. Maps

- A panel with `maps: ["in-states"]` (India's states) or `["in-10-districts"]` (one state's
  districts) needs those outlines registered under exactly that name.
- `GET /dashboards/maps/{name}.geojson` returns a GeoJSON FeatureCollection; feature names
  are place names that match the option's data. Cached a day (`Cache-Control` + `ETag`):
  fetch each name once per page and keep it.
- Choosing a state switches the map to that state's districts automatically (a new name in
  `meta.maps`).
- Outlines are Census 2011 boundaries (DataMeet, CC BY 2.5 India). Show "Boundaries: Census
  2011 (DataMeet)" in small text under any map panel.

---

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

---

## 10. Configure screen

One configuration per survey, shared by everyone who opens it.

### 10.1 Figures: `GET /dashboards/{id}/figures`

```json
{ "id": "KPI-01", "key": "KPI-01", "label": "Total Population", "group": "Census", "unit": "persons",
  "theme": "Demography", "direction": "neutral", "kind": "count",
  "how": { "label": "default", "direction": "dictionary", "theme": "dictionary", "kind": "dictionary" },
  "base": null, "reported_only": false }
```

A table: Name (`label`) · Higher is (`direction`: better / worse / neither) · Theme · Kind ·
Hidden. Next to each value a badge from `how`:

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

`cards: null` = the backend's default choice. `panels` = `{ "<panel key>": {"hidden": true, "pinned": true, "chart": "dot_plot"} }`.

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
- Dispose charts you replace (`chart.dispose()`); 15+ live charts otherwise leak memory.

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

- [ ] ECharts 5.6.0 loaded; light and dark themes registered
- [ ] Filter bar from `/filters`, counts shown, `defaults` applied, filters in the query string
- [ ] Findings tiles: sentence, proof chart, "Explore this", "Hide" (dismiss_key)
- [ ] Cards: value, change with verdict colour, fixed reference, flags, definition tooltip
- [ ] Where to act + Explore grids by `size` / `height`; one generic box for every panel
- [ ] Click on any chart item / table row / finding merges `filter` and reloads
- [ ] Chart-type switcher via `/panel`, same `key` replaced
- [ ] Maps registered from `meta.maps` before drawing
- [ ] Data notes; footer with sources and merge date; "Preparing…" note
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
| Any | Pick a period + state with no values | 422 message, previous filters kept |
| Any unmerged survey | Open | "No merged data yet" + link to Merge Data |
