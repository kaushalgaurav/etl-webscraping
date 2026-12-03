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
2. **Draw:** findings, cards, `sections.act`, `sections.explore`, notes. Each panel by its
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
| Theme | `themes` | `name` | Narrows everything to that theme: the cards, the findings, the `indicators` list and the default indicator. Every theme stays listed. An indicator from another theme is a 422, so **clear the indicator when the theme changes**. |
| Indicator | `indicators` | `id` | The figure the Explore section is about. Show `label` (already the configured name). Leave empty = the survey's headline figure. Hidden figures are not listed. |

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
are present. `sections` may include `insights` (opt-in; used by reports) to return
`insights` (`overall`, `focus`, `indicators`, `projections`, `notes`) alongside the rest.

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
  "maps": ["in-states"], "sources": ["Census", "HMIS"] }
```

- `maps`: every outline name the page's maps use; you may prefetch them (§8).
- `prepared = false`: small note "Preparing figure details… some figures are shown as neutral
  for now." (`meaning_pending` lists them.)
- `sources`, `merged_at`, `generated_at`: footer text ("Census, HMIS · merged 26 Nov 2026").
- `charts`: the library versions the options and payloads are written for.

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

The Report page uses the same filter bar (§5) plus places and a design. The backend prints
each place's PDF from the same `/view` answer, so a report always matches the Dashboard.

| Step | Call |
|---|---|
| Design picker | `GET /dashboard-report/designs` → `[{key, label, colours: [4 swatches]}]` |
| Generate | `POST /dashboard-report/reports` (below) → 202 `{job_id, status, design}` |
| Progress | poll `GET /dashboard-report/reports/{job_id}` every 2 s until `succeeded` / `failed` |
| View list | `GET /dashboard-report/reports?survey_id=` → `{reports: [{job_id, status, created_at, design, filters, survey_name, files, zip_url}]}`, newest first |

```json
{ "survey_id": 102,
  "filters": { "period": "2024-2025|MonthUpToMarch", "theme": "Health", "indicator": "KPI-10", "level": null },
  "places": [{ "state": "All India" }, { "state": "Bihar" }, { "state": "Bihar", "district": "Patna" }],
  "all_states": false,
  "design": "blocks",
  "survey_name": "Maternal health review 2025" }
```

- `filters` = the current filter bar without state/district; `design` omitted = the survey's
  last design; `survey_name` is printed on the cover (we don't store survey names).
- 422: no place, unknown design, or a filter the survey doesn't have. 404: nothing merged.
- Each `files[]` entry: `place`, `slug`, `status`, `error` (show it when failed), `layout`
  (`simple` = printed without the report browser: show a small "simple layout" tag), `pages`,
  `url`, `presigned_url`, `expires_at`.
- **Download:** open `url` in a new tab (`<a href=… target="_blank" rel="noopener">`). It is our
  stable address and answers with a **302 to S3**: a proxy in between must pass the redirect to
  the browser, not follow it. Or open `presigned_url` directly while `expires_at` is in the
  future (refresh the list when older). `?download=true` on `url` = save instead of open.
- **Share** is yours: share `url` (or your own link), never a `presigned_url` (it stops working
  within minutes; S3 allows 7 days at most).
- "Download all" = `zip_url`.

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
