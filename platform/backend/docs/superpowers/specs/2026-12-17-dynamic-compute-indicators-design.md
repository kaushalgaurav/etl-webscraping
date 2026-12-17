# Compute Indicators and template themes that follow each survey's data

Date: 2026-12-17 · Status: approved · Builds on `2026-12-17-dynamic-kpis-design.md` (the Template view's
per-survey coverage, §5.3, which this design reuses; that spec's "Compute Indicators is unchanged" is
replaced by this one).

## 1. Why

The KPIs page has two tabs that group Sambodhi's 227 template indicators by the template's 8 themes
(Demographic, Socio-economic, Communicable diseases, RMNCH, Nutrition, NCDs, Infrastructure, HRH):

- **Template Indicators**: a theme table (Computed / Proxy / Unavailable per theme). The portal reads
  it from `GET /kpi/catalog`, which knows nothing about surveys: every survey shows "Demographic 11
  computed", even a survey with no Census.
- **Compute Indicators**: theme checkboxes "Theme (N computable)" (same counts) and a district table
  from `POST /kpi/compute`, which only runs the 40 fixed Census/HMIS recipes, row by row over the
  merged table. A Website-only or upload-only survey gets an empty table.

Admins want both tabs to follow the survey's data, the same way the Template view now does
(`GET /kpi/template`: recipe / matched / proxy / not_in_survey / unavailable per indicator).

## 2. Goals, non-goals, anti-goals

Goals
- The theme table and the theme checkboxes show **only the themes this survey's data supports** (at
  least one indicator computed, matched or proxy), with this survey's counts. Same themes and same
  counts on both tabs.
- Compute fills one column per covered template indicator, one value per place, with the
  Dashboard's numbers: a recipe indicator from its recipe, a matched indicator from its matched figure
  (Website, upload, live feed, Census, HMIS), a proxy from its HMIS stand-in.
- The portal's existing screens become survey-aware with as little Laravel work as possible: Compute
  keeps its request and reply shape; the theme table needs only `survey_id` added to its call.

Non-goals
- Better matching. Survey 1 matches 13 of its 115 NFHS figures; that is the Template matching job's
  business, not this change.
- New themes. The 227 keep the template's own theme; no regrouping by the Dashboard's figure themes
  (survey 1 has ~90 of those for 115 figures).
- Changing the Dashboard KPIs tab, Generated KPIs, or the matching job.
- Auto refresh's KPI history (`workflows/etl/metrics.py::_template`, stored in `metric_snapshots`)
  keeps the old fixed Census/HMIS calculation, so run-to-run comparisons stay like for like (user
  accepted this pick, 2026-12-17). The old `indicators.compute` therefore stays, for that caller only.

Anti-goals
- A number in Compute that differs from the same indicator's value on the Template view or the
  Dashboard for the same place and period.
- Showing a theme as available because of place-name rows (State / District) alone.
- A model anywhere in this path: all numbers come from the Dashboard's aggregation.

## 3. Approaches considered

1. **Reuse the Template view's coverage; keep the reply shape (picked by the user).** Each covered
   indicator's Dashboard figure is valued at every place by the Dashboard (`scope_values`), at the
   same period the Template view uses. Themes and counts come from the same coverage.
2. Keep today's row-by-row recipe arithmetic and add the matched figures' columns. Dropped: Website
   figures are per year, live feeds are often state-only, and with several HMIS periods the wide table
   silently keeps the first period's row per district.
3. A new endpoint (e.g. `GET /kpi/template/districts`) beside an unchanged `/kpi/compute`. Dropped:
   the portal has to switch, and two compute paths drift.

## 4. Decisions (user)

- Columns = the 227 template indicators (option A), filled from this survey; not every survey figure.
- Approach 1.
- Themes are dynamic: a theme appears only when this survey's data supports it, on both tabs.
- Auto refresh's KPI history stays on the old calculation (my pick, accepted).

## 5. Design

### 5.1 One coverage, shared

The Template view's per-indicator coverage (`template_view.template`) is the single source. Factor out
what Compute and the catalog need from it: per indicator its coverage, the Dashboard figure behind it
(recipe figure, matched figure, or the recipe's column parts when no Dashboard figure works it out:
`_rolled_up`), its period (the Template view's: recipe/proxy = `suggestions.views`'s view; matched =
the indicator's own year, full year first, `year_note` otherwise), unit and source.

**Supported theme** = a theme with at least one indicator whose coverage is `recipe`, `matched` or
`proxy` **and that has a value** in this survey. Place-name rows (`template_match.is_identity`) never
count, in any count. *(My call, from the review: an indicator whose columns exist but hold no value
in any period counts as `not_in_survey` with the reason "No value in any period of this survey's
data", everywhere: Template view, theme table and Compute. Otherwise a theme could say "3
computable" and Compute would fill it with empty columns.)*

### 5.2 Theme table: `GET /kpi/catalog?survey_id=`

- Without `survey_id`: unchanged (the platform-wide list).
- With `survey_id`: `by_theme` holds **only supported themes**, in template order, each with the old
  three keys so the portal's table works unchanged, plus the breakdown:
  `{computed: recipe + matched, proxy, unavailable: not_in_survey + unavailable,
    detail: {recipe, matched, proxy, not_in_survey, unavailable}}`.
  These meanings of `computed` / `proxy` / `unavailable` are used **everywhere** (theme table and
  Compute's `summary`), so both tabs show the same counts without Laravel changes *(my call)*.
  `indicators` (and the `theme` / `status` filters) cover only supported themes; each indicator
  gains `coverage` (and `reason` from the Template view); `status` stays the platform label.
  `total` = indicators in supported themes. A survey with nothing merged = 404 (as `/kpi/template`).
  A survey whose data supports no theme = `by_theme: {}` and a `note` saying no template indicator
  can be filled from this survey yet.
- `status=` filter with `survey_id` filters on the survey-level keys above (`computed` = recipe +
  matched).

### 5.3 Template view: `GET /kpi/template` follows the same themes

`summary` keeps only supported themes. `indicators` still lists all 227 *(changed while building:
hiding the rows of unsupported themes made "Pick another column" impossible for an indicator in a
theme nothing fills yet, e.g. Stunting under Nutrition for survey 1)*; `theme=` filters as before.
The portal's theme drop-down uses the `summary` keys.

### 5.4 Compute: `POST /kpi/compute`

Request unchanged (`survey_id`, `themes`, `shape`).
- `themes` omitted = all supported themes. A named theme that isn't supported (or doesn't exist) is
  **skipped** and named in `notes` ("This survey's data has nothing for theme(s): …"), not a 400:
  until Laravel takes its checkboxes from `by_theme` it may still send all 8 *(my call)*. Nothing left
  = 200 with no values and that note.
- Columns: indicators of the chosen themes with coverage `recipe`, `matched` or `proxy`.
- Places: one row per district (every district the survey has, India-wide, the Dashboard's
  `level="district"` list). A survey with no district rows (live feeds' state rows only) gets one row
  per state, `level: "state"` in the reply.
- Values: each indicator's figure valued per place by `scope_values` at that indicator's period
  (§5.1). Indicators sharing a period are valued in one call. A matched figure the source gives only
  per state (live feeds) puts the state's value on each of its districts, marked `state_value: true`
  in the long form and listed in `notes`. Flagged values (>100% for `%`, negative counts) are kept,
  as on the Dashboard's cards, and carry `data_quality_flag` in the long form.
- Long record (one per place × indicator): place columns (`unique_id`, `state_id`, `district_id`,
  `state_name`, `district_name`: the old names), `indicator_id`, `indicator`, `theme`, `value`,
  `unit`, `status` (platform label), `coverage`, `basis`, `scope_text`, plus `state_value` /
  `data_quality_flag` when set.
- Wide (`shape=wide`): unchanged layout, one row per place, one column per indicator name; a name
  the catalog holds twice (e.g. "Live births") gets its theme added in brackets so neither column
  overwrites the other *(my call)*.
- Reply adds `columns`: per indicator `{indicator_id, indicator, theme, unit, coverage, source,
  scope_text, year_note}`, so a period or a different-year match is visible once per column.
- `summary`: `places`, `total_indicators` (in the chosen themes), `computed` (recipe + matched),
  `proxy`, `unavailable` (not_in_survey + unavailable), `failed` (kept, normally 0), and `detail`
  `{recipe, matched, proxy, not_in_survey, unavailable}` (§5.2). `unavailable` list carries
  both `not_in_survey` and `unavailable` indicators with their reason and coverage.
- Nothing merged = 404 (as today).

Old row-by-row `indicators.compute` stays for Auto refresh's history only (§2); the router no
longer calls it. `wide` may be reused or replaced.

### 5.5 Access rules

`GET /kpi/catalog` stays callable with any valid note when no survey is named; when `survey_id` is
given it must be the note's survey (a survey-optional rule; admins as usual). `POST /kpi/compute`
and `GET /kpi/template` keep `view()`. `docs/frontend-guide.md` §11 row for `/kpi/catalog` updated.

### 5.6 Docs and test portal

- `docs/dashboard-frontend-guide.md`: a section for the theme table (`/kpi/catalog?survey_id=`) and
  Compute's new fields; note for Laravel: add `survey_id` to the theme-table call, take the theme
  checkboxes and their counts from `by_theme` (N computable = `computed + proxy`), and show
  `columns[].scope_text` / `year_note`.
- `CLAUDE.md` KPI note: Compute follows the Template view's coverage.
- Test portal (`app/static/ui/app.js`, kept in its own commit): Compute tab's checkboxes from
  `/kpi/catalog?survey_id=` (supported themes, "(N computable)"), table + column notes; the Template
  view's summary shows only supported themes.

## 6. Constraints

- No model at request time; aggregation only through the Dashboard (`scope_values`,
  `kpi/aggregation.py` rules: Census once per place, HMIS within one period).
- No new tables, no migration.
- Stable reply shape for `/kpi/compute` and `/kpi/catalog` (keys added, none removed or renamed).
- Every new or changed route keeps a `RULES` entry and its frontend-guide row (tests enforce both).

## 7. Left to the builder

- How the coverage is factored out of `template_view.template` (shared helper vs a richer return).
- Batching `scope_values` calls by period; caching within one request.
- Per-district arithmetic for recipes with no Dashboard figure (value each column part per place,
  then the recipe's formula).
- Order of columns (template order) and of places (state, then district name).
