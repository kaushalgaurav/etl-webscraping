# Sector insights: guide for the portal (Laravel) team

A new section of Nimbli, beside the survey screens. A **sector** holds any number of uploaded **data**. The
sector's page is a list of headings, one per upload; opening a heading shows that data's own dashboard,
estimates and insights. Data can be uploaded at any time and there is no limit on how many. **Each data is
independent**: uploading, changing or deleting one never changes another. There is **no review or approval
step**: the backend reads the files by itself, and says above the dashboard when something could not be read.

What a dashboard shows depends only on the data in it (any subject), never on the sector.

Design: `docs/superpowers/specs/2026-12-21-sector-insights-design.md`. This guide covers all
three stages: sectors, upload, dashboard, estimates (§1–8), the what-if (§9) and "which factor to work on"
(§10). There is **no links screen and no files screen**: neither admins nor users see them. The what-if and the
factors still rest on links between figures. Links are **exact** (arithmetic) or **patterns** (what usually went
together in past data, never proof): always show the two apart, with the backend's own wording.

## 1. Where it runs

Part of the ETL backend, like every other section: the same server, address (`/etl`), database
and login. Every path below starts `/etl/sectors/...` from the portal (route them through Laravel's
`/etl-ingest/...` as for the other ETL calls). The tables are `sec_sectors`, `sec_data`,
`sec_files` and `sec_values` (migrations `c5d8e2a7f914`, `e8b3f6a1d942`). A build is an ordinary ETL job (type `sector_build`).

## 2. Login: the signed note

The same note as every ETL call (`docs/service-auth-contract.md`, `aud: "etl"`), naming a
**`sector`** instead of a `survey`:

| Claim | Value |
|---|---|
| `survey` | `null` |
| `sector` | the sector's id in the portal's database (a number) |
| `access` | `"view"` or `"edit"` on that sector |

Laravel owns the list of sectors and decides who may open which, exactly as for surveys. The
backend only checks the note: a user's note must name the sector in the path; changing anything
needs `edit`; an admin (`role: "admin"`) reaches any sector. A note names a survey or a sector,
never both. Refusals are the ETL's (`{"detail", "code"}`), plus 403 `sector_mismatch`.

## 3. Every call

| Method | Path | Access | What it does |
|---|---|---|---|
| PUT | `/sectors/{sector_id}` | edit | create or rename the sector here: `{name, topic}` |
| GET | `/sectors/{sector_id}` | view | the sector and the list of its data (§6) |
| POST | `/sectors/{sector_id}/uploads` | edit | announce files, get a link per file: a new data (§5) |
| POST | `/sectors/{sector_id}/uploads/{upload_id}/files/{n}/local` | edit | send a file here when no bucket is set |
| POST | `/sectors/{sector_id}/uploads/{upload_id}/start` | edit | files are uploaded: build that data (202) |
| GET | `/sectors/{sector_id}/data/{data_id}` | view | one data: its status (§6) |
| PATCH | `/sectors/{sector_id}/data/{data_id}` | edit | rename the heading: `{name}` |
| DELETE | `/sectors/{sector_id}/data/{data_id}` | edit | remove the data with its dashboard (204) |
| GET | `/sectors/{sector_id}/data/{data_id}/filters` | view | what the dashboard can show (figures, places, years) |
| POST | `/sectors/{sector_id}/data/{data_id}/view` | view | the dashboard for `{figure, place, year}` |
| POST | `/sectors/{sector_id}/data/{data_id}/what-if` | view | change figures at a place, see what moves with them (§9) |
| POST | `/sectors/{sector_id}/data/{data_id}/levers` | view | which factor moves a figure most, and what a goal would take (§10) |
| GET | `/sectors/{sector_id}/data/{data_id}/export.csv` | view | every value and estimate (UTF-8 with BOM) |

## 4. Creating a sector

When a person creates a sector in the portal, call `PUT /sectors/{sector_id}` with the portal's id:

```json
{"name": "Maternal health, IHME", "topic": "health"}
```

The same call renames. `topic` is optional and only a label. The answer is the list of §6. Uploads to a sector that was never PUT get 404.

## 5. Uploading files

Same three steps and the same storage as the ETL's uploads. Only `.xlsx`, `.xls` and `.csv`; at
most `PLATFORM_MAX_UPLOAD_MB` (50 MB) a file and 20 files an upload; at most 2,000,000 values per data (tables past that are skipped and said so).

1. `POST /sectors/{sector_id}/uploads` with `{"files": [{"name": "ihme_2024.xlsx", "size": 531849}]}` →

   ```json
   {"data_id": "7b1c04e2-…", "upload_id": "fee1c5f4-…", "files": [{"n": 1, "name": "ihme_2024.xlsx", "size": 531849,
     "upload": {"url": "https://<bucket>.s3.amazonaws.com/", "fields": {"key": "nimbli-uploads/sectors/41/fee1c5f4-…/1-ihme_2024.xlsx", "…": "…"}}}]}
   ```

   The browser posts `fields` plus the file (as `file`, last) to `url`, straight to S3. The link
   lasts 15 minutes. With no bucket set, `url` is this app's own `…/files/{n}/local` route and
   `fields` is empty: post the file there as multipart field `file`.
2. The browser sends each file.
3. `POST /sectors/{sector_id}/uploads/{upload_id}/start` → **202** `{"build_id": "<job id>", "status": "queued"}`.
   A file that hasn't arrived is a 409 naming it.

Every upload becomes a new data: a new heading with its own dashboard. Optional `name` is its heading (else the
file's name in words) and optional `topic` tells the assistant what the figures are about.

Files uploaded together share one dashboard, and relations are only looked for inside one data. So hospital
births and deaths must be in the same upload for a relation between them to be found: say so beside the upload box.
For overlapping figures, places and years, the newest file wins. To correct a file, delete the data and upload again.
Nothing is ever deleted from S3.

## 6. The list and the status

### The headings: `GET /sectors/{sector_id}`

Newest first. Draw one row per entry and open the data on click. Poll it (every 2–3 s) while any `status` is
`building`.

```json
{"id": 41, "name": "My sector", "topic": null, "data": [
  {"data_id": "7b1c04e2-…", "name": "ihme data", "status": "ready", "step": null, "has_dashboard": true,
   "error": null, "created_at": "…", "updated_at": "…", "files": ["ihme_data.xlsx"],
   "about": {"figures": 12, "places": 32, "first": "2010", "last": "2023"}}]}
```

An upload that was announced but never started is not listed. `about` is null while there is no dashboard;
`first` / `last` are null for data without years.

### One data: `GET /sectors/{sector_id}/data/{data_id}`

Poll this after a start (every 2–3 s while `status` is `building`).

```json
{"data_id": "7b1c04e2-…", "sector_id": 41, "name": "ihme data", "topic": null,
 "status": "ready", "step": null, "has_dashboard": true,
 "latest_build": {"build_id": "cd58…", "status": "succeeded", "reason": "upload", "step": null,
                  "queued_at": "…", "started_at": "…", "finished_at": "…", "error": null},
 "current_build": {"…": "the build the dashboard shows"},
 "summary": {"warnings": []}}
```

- `status`: `empty` (no files) · `building` (show "Being prepared: `step`") · `ready` · `failed`
  (no table in any file could be read; `latest_build.error` says why in a fixed sentence).
- While a new build runs, the dashboard keeps showing the previous one (`has_dashboard: true`).
- `latest_build.status`: `queued | running | succeeded | partial | failed` (a build cut off by a
  server restart is `failed`, saying so in `error`).
  `partial` = some part couldn't be done; the dashboard works.
- `summary.warnings`: what people must know before trusting the dashboard: sheets that were not read and why, no places
  or no years found, columns left out. The same list comes in every `/view` answer: **show it above the dashboard**.
- The answer also holds the files and the backend's reading details; they are for checking, not for a screen.

## 7. The dashboard

### `GET /sectors/{sector_id}/data/{data_id}/filters`

```json
{"figures": [{"name": "Deaths (% of all deaths)", "items": [
   {"key": "7c39c31be045f98d", "name": "Maternal disorders · Deaths (% of all deaths)", "unit": "fraction",
    "categories": {"Cause": "Maternal disorders"}, "is_total": true, "parts": ["2d1f…", "…"], "snapshot": false}]}],
 "places": [{"level": "india", "items": [{"name": "India", "on_map": false}]},
            {"level": "state", "items": [{"name": "Andhra Pradesh", "on_map": true}]},
            {"level": "other", "items": [{"name": "Jammu & Kashmir and Ladakh", "on_map": false}]}],
 "years": ["2010", "…", "2023"], "estimate_years": ["2024", "…", "2028"],
 "default": {"figure": "7c39c31be045f98d", "place": "India", "year": "2023"}}
```

- Figures are grouped by their value column; totals come first in their group; `snapshot: true`
  means the figure has no years. A figure's `key`
  stays the same across rebuilds and new files, so a saved choice keeps working.
- 409 when the sector has no dashboard yet (no build finished).

### `POST /sectors/{sector_id}/data/{data_id}/view` with `{"figure": "<key>", "place": "Bihar", "year": "2023"}`

All three are optional (missing = the `default`, which always has a value). Unknown values are a
422. A figure from a table with no year anywhere is a **snapshot**: `year` is `null`, and it gets
cards, a ranking and a map but no trend or estimates.

```json
{"figure": {"key": "7c39…", "name": "Maternal disorders · Deaths (% of all deaths)", "unit": "fraction",
            "shown_as": "%", "is_total": true},
 "place": {"name": "Bihar", "level": "state", "label": "Bihar", "note": null}, "year": "2023", "warnings": [],
 "cards": [
   {"key": "value", "label": "…, Bihar, 2023", "value": 0.390, "text": "0.390%",
    "range": {"low": 0.33, "high": 0.45, "text": "0.330% – 0.450%"}},
   {"key": "previous", "label": "Since 2022", "value": -0.0173, "text": "down 0.0173 points from 0.407%"},
   {"key": "first", "label": "Since 2010", "value": -0.836, "text": "down 0.836 points from 1.23%"},
   {"key": "rank", "label": "Among states, 2023", "value": 6, "text": "6th highest of 29 states"},
   {"key": "estimate", "label": "Estimate for 2028", "period": "2028", "value": 0.307,
    "range": {"low": 0.198, "high": 0.416},
    "text": "0.307% in 2028, down from 0.390% in 2023; likely between 0.198% and 0.416% (about 8 in 10)"}],
 "insights": [{"key": "biggest_part", "figure": "…", "text": "Maternal hemorrhage is 32% of Maternal disorders in Bihar (2023).",
               "numbers": [31.9], "weight": 0.32}],
 "panels": ["…"],
 "notes": ["2020–2021 looked unusual in most figures (a dip and a bounce back) and are not used for estimates", "…"],
 "meta": {"build_id": "cd58…", "built_at": "…", "build_status": "succeeded"}}
```

- **Show `text` as given.** Every sentence is written by the backend's fixed templates; numbers
  are already formatted. `value`s are the number as people read it (a fraction of 1 is sent ×100
  with `shown_as: "%"`). Cards may be missing (no earlier year, India has no rank, no estimates).
- **All India**: when the files have no India rows, India is worked out from the states: counts are added up, everything else
  is a plain average. Then `place.label` is "India (average of 29 states)" and `place.note` says it is not the official
  figure. **Always show the label and the note.** Send `"India"` as the `place`; the drop-down may read "All India".
- **Insights**: at most 5, most important first; `numbers` are every number in the sentence.
- **Notes**: show under the dashboard (unusual years, how the estimates were made).
- **Panels** have exactly the ETL Dashboard's shape (`docs/dashboard-frontend-guide.md`): draw them
  with the same generic chart box. `renderer` is `apexcharts` (`option`), `leaflet` (`map`) or
  `table` (`rows`); `size` full | half; `height` in px.

| Panel `type` | Shown when | Chart |
|---|---|---|
| `trend` | ≥ 2 years | line: Actual, the file's own low/high when it has them, then Estimate dashed with Likely low / Likely high; unusual years shaded (`option.annotations.xaxis`) |
| `ranking` | ≥ 2 places of the same level | horizontal bars, best first when it is known whether higher or lower is better (else highest first; `why` says which), the chosen place highlighted, India as a reference line |
| `map` | the place is a state or district and the sector's places mostly match | Leaflet shaded map; `map.off_map` lists places with no outline (show under the map) |
| `parts` | the figure is a total made of parts | bars: each part with its share |
| `parts_heatmap` | same | places × parts for the year, shaded within each part (like the client's "State x Cause" sheet) |

**Map outlines**: `map.name` is `in-states` or `in-<state_id>-districts`, the same names as the ETL's
dashboard maps. Load the outlines from `GET /etl/dashboards/maps/{name}.geojson`, exactly as on the survey
Dashboard.

**Clicks**: a data point's `filter` (e.g. `{"place": "Kerala"}`) can be merged into the next
`/view` request, as on the survey Dashboard.

**Axis numbers of small figures.** The Dashboard's chart box rounds axis numbers to one decimal, so a figure like 0.0124%
reads "0%" on every line. Use as many decimals as the chart's values need (as `axisDigits` in the test page's
`app/static/ui/app.js` does). A year a place has no value for comes as a point with `y: null`: leave the gap.

### `GET /sectors/{sector_id}/data/{data_id}/export.csv`

Columns: `figure, place, level, period, kind (actual | estimate), value, low, high, unit,
unusual, method, source`. Values are as stored (`unit: fraction` means 0.0039 = 0.39%).

## 8. What the backend decides alone (so the portal never asks)

- How each sheet is laid out, in any shape: years, months or states down the side or across the top, several heading rows.
  Months and quarters become years (the figure's name says "yearly total", "end of year" or "average over the year").
- For each sheet, which row is the header, which columns are places, years,
  categories, values and low/high bounds, and which sheets only repeat another sheet's numbers.
- Which years were unusual (a dip in most figures that comes back, like 2020–2021) — kept on the
  charts, shaded, and left out of the estimates.
- Which figures are totals of others (checked on every row).
- How each figure is estimated: three methods are tested on the data's own past years and the
  best wins; the range is measured from its misses ("about 8 in 10").

Nothing here waits for a person, and nothing a person does is needed for it to work.

## 9. The what-if: `POST /sectors/{sector_id}/data/{data_id}/what-if`

Someone changes one or more figures at one place and sees every figure that moves with them, today
and in the estimate years. It follows the **exact** links found in the files (a total and its parts,
a part of a bigger total, a rate from two counts) and the **patterns** learned from past years (more
hospital births, usually fewer maternal deaths). No model runs; the answer comes in well under a second. Nothing is saved.

```json
{"place": "Bihar", "changes": [{"figure": "2d1f…", "percent": -30, "from_year": "2023"}], "year": "2023"}
```

- 1 to 5 `changes`, each with **either** `percent` (−30 = 30% less) **or** `value` (as shown: `0.09` for 0.09%).
- `from_year`: the figure's latest data year ("today", the default) or one of its estimate years. The
  change holds from that year on.
- `year` (optional): the year the `ripple` describes; default the latest `from_year`.
- 422 with a sentence in `detail` when a change makes no sense (a share over 100%, below zero, an
  unknown figure or year, the same figure twice). Show `detail` as it is.

```json
{"place": "Bihar", "year": "2023", "years": ["2023", "2024", "2025", "2026", "2027", "2028"],
 "figures": [{"key": "2d1f…", "name": "Maternal hemorrhage · Deaths (% of all deaths)", "short": "Maternal hemorrhage",
   "unit": "fraction", "shown_as": "%", "how": "changed",
   "years": [{"period": "2023", "estimated": false,
     "before": {"value": 0.1242, "text": "0.124%", "low": 0.0803, "high": 0.1842, "range_text": "0.0803% – 0.184%"},
     "after": {"value": 0.0869, "text": "0.0869%", "low": 0.0562, "high": 0.1289, "range_text": "0.0562% – 0.129%"},
     "change": {"percent": -30.0, "difference": -0.0372, "text": "−30%"}}]}],
 "ripple": [
   {"figure": "2d1f…", "kind": "your change", "change": {"…": "…"}, "text": "Maternal hemorrhage −30% (your change)"},
   {"figure": "7c39…", "kind": "sum", "change": {"…": "…"}, "text": "Maternal disorders −9.6% (exact: Maternal hemorrhage is one of its parts)"},
   {"figure": "1d35…", "kind": "contains", "change": {"…": "…"}, "text": "Maternal and neonatal disorders −0.9% (exact: Maternal disorders is part of it)"}],
 "panels": ["…"], "notes": [], "meta": {"…": "…"}}
```

- `figures[].how`: `changed` (the person's own), `shared` (a part of a total they changed: the change
  is spread over the parts in proportion, and `notes` says so), `moved` (follows from the rest).
- **`ripple`**: the steps in order. Show the `text`s one under another, or joined by arrows. `kind`:
  `your change | shared | sum | contains | ratio | product | weighted | pattern` (all but `pattern` are exact). A `pattern` step reads "… (likely, from a pattern in
  past data: …)"; draw it differently from the others (e.g. a dashed arrow).
- `panels`: a before/after line chart per changed figure, plus the figure that moved most. Same chart
  box as everywhere; series `Actual`, `Before` (dashed), `After`.
- `notes`: always show. It says so when nothing else follows from the change, and when the changes
  can't all be true together (parts no longer add up to their total, a total smaller than what it
  includes, a rate held at 100%). Every pattern used adds its fixed sentence here ("… This is a pattern in
  past data, not proof that X causes it."), and a change bigger than any place has seen is said. A figure
  moved by a pattern has a `low`/`high` even for a year that is not an estimate.

## 10. Which factor to work on: `POST /sectors/{sector_id}/data/{data_id}/levers`

For a figure someone wants to improve at a place: which of the figures behind it is worth working on,
and what a goal would take.

```json
{"place": "Bihar", "figure": "7c39…", "goal": {"value": 0.251, "year": "2028"}}
```

`goal` is optional; `value` is as shown, `year` one of the estimate years. For goal buttons use
`goals[]` of an answer without a goal: 10% better than now and, for shares, rates and scores only,
India's value and the best place's (counts follow a place's size, so they aren't compared).

```json
{"place": "Bihar", "year": "2028",
 "figure": {"key": "7c39…", "short": "Maternal disorders", "better": "lower", "…": "…"},
 "latest": {"period": "2023", "value": 0.3898, "text": "0.390%"},
 "estimate": {"period": "2028", "value": 0.3069, "text": "0.307%"},
 "levers": [{"figure": "14db…", "short": "Other direct maternal disorders", "status": "helps", "basis": "exact",
   "pace": {"place": -1.02, "best_quarter": -7.73, "places": 29, "fastest": {"place": "Goa", "percent": -10.79}},
   "gain": {"difference": -0.0184, "value": 0.2885, "text": "0.289%"},
   "goal": {"pace": -29.9, "label": "faster_than_any", "text": "needs −29.9% a year: faster than any of the states has managed"},
   "text": "Other direct maternal disorders: almost flat in Bihar (−1% a year) while the best quarter of states cut it 7.7% a year. At that pace, Maternal disorders in Bihar would be 0.0184 points lower in 2028 than estimated."}],
 "goal": {"value": 0.251, "text": "0.251%", "year": "2028", "needed_percent": -35.6, "met_now": false, "met_by_estimates": false,
   "sentence": "Maternal disorders in Bihar would have to fall 35.6% by 2028 (0.390% → 0.251%); the estimates get to 0.307%.",
   "together": {"levers": 10, "value": 0.2414, "text": "0.241%", "reaches": true, "sentence": "All 10 factors that help, together, at the best quarter's pace would get Bihar to 0.241% by 2028: enough for the goal."}},
 "goals": [{"key": "india", "label": "India's value", "value": 0.2509, "text": "0.251%"}, "…"],
 "reason": null, "meta": {"…": "…"}}
```

- `levers` come best first. Show each `text`; with a goal, also `goal.text`. A "Try it" button can send
  the lever to the what-if.
- `status`: `helps` · `already_ahead` (the place already improves it faster than most, so no `gain`) ·
  `estimate_ahead` (the estimate already assumes a better path than the best quarter's, so no `gain`) ·
  `works_against` (improving it moves the figure the wrong way) · `no_record` (too little history).
- `basis`: `exact` (only arithmetic between the factor and the figure) · `pattern` (at least one step is a
  pattern; the `text` then says "if the past pattern holds" and "A pattern is not proof.").
- `goal.label` per lever: `best_quarter` (within what the best quarter managed) · `fastest` (only the
  fastest place did) · `faster_than_any` · `not_enough` (even at zero, or at its most) · `works_against`
  (it would have to get worse) · `no_record`.
  It is `null` when the goal is already met, now or by the estimates.
- `levers: []` comes with a `reason` to show: nothing leads into the figure, there are no estimates, or it
  isn't known which way is better (then a goal answers that: send one).
