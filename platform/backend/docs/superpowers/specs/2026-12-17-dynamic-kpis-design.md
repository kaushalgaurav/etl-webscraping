# KPIs page that follows each survey's data

Date: 2026-12-17 · Status: approved (plan `docs/superpowers/plans/2026-12-17-dynamic-kpis.md`) · Supersedes the KPI-list parts of
`2026-11-12-cross-source-kpis-design.md` (never built)

## 1. Why

On the portal's KPIs page, two tabs are fixed to Census + HMIS:

- **Dashboard KPIs** shows the same 28 cards (`constants/dashboard_kpis.py`) for every survey.
- **Template Indicators** shows Sambodhi's 227 template indicators
  (`constants/kpi_catalog.tsv`); only 40 have a recipe (`kpi_catalog.FORMULAS`), each pointing
  at fixed `_census` / `_hmis` column names. The status (computed / proxy / unavailable) is a
  platform-wide promise: it never looks at the survey.

A survey built from anything else (Website tables, uploaded files, live feeds) sees mostly
"unavailable". Admins want both tabs to follow the survey's own data.

The Dashboard screen (`modules/dashboard/`) already does this for every survey: one figure
list from every source (`dashboard_report/figures.catalog` via the cached `Context`), readable
meaning with person > dictionary > assistant > default (`dashboard/meaning.py`), stable keys
that survive renames, correct roll-ups (`summary.scope_values`), and a job after each merge.
This design puts the KPIs page on that same list.

## 2. Goals, non-goals, anti-goals

**Goals**
1. **Dashboard KPIs** shows the survey's own key figures, with the same value the Dashboard
   shows, for any mix of sources.
2. **Template Indicators** gets two views:
   - **This survey's indicators** (opens first): every figure the survey has, by theme.
   - **Sambodhi template (227)**: each indicator says how *this survey* covers it: fixed
     recipe, a matched figure from any source, or not in this survey.
3. Template matches are found automatically (rules, then the assistant), shown at once with a
   label saying how they were found, and an admin can mark a match wrong or pick another figure.
   Corrections survive re-merges and table renames.

**Non-goals**
- **Compute Indicators stays as it is** (user, 2026-12-17). It keeps running only the fixed
  Census/HMIS recipes; matches do not feed it. For non-Census/HMIS surveys it will still show
  mostly unavailable / failed. Accepted.
- No change to the 227 list itself, the fixed recipes, the 28-card definitions, the Dashboard
  screen, PDFs, Nima, Generate / Ask / Suggest.
- No portal UI work here: we ship endpoints + the frontend guide; Laravel builds the screens.

**Anti-goals** (failure even if it "works")
- A number on the KPIs page that differs from the Dashboard's for the same figure and view.
- The assistant producing or seeing any value. It only pairs names.
- A template indicator showing a matched number with no label saying it was matched, or by whom.
- A survey listing "unavailable" rows for things it actually has.
- Filling an indicator from the wrong survey round (an NFHS-4 indicator from an NFHS-5 file).

## 3. Approaches considered

- **A. Build on the Dashboard's figure list** (picked by the user). Reuse `Context`, `meaning`,
  `scope_values` / `suggestions.views`, stable keys and the after-merge hook; add template
  matching as a new after-merge job. One set of names and numbers across KPIs page, Dashboard,
  PDFs and Nima; least new code. Cost: the KPIs page depends on the dashboard modules.
- **B. Separate KPI engine with a name dictionary, rules only.** Predictable, no AI, but
  uploaded files with odd headings won't match, the alias lists need upkeep forever, and its
  numbers can drift from the Dashboard's.
- **C. Portal reads `/dashboards/*` directly; backend only adds template matching.** Least
  backend work, but Laravel rebuilds both tabs around different responses and the KPI
  endpoints stay Census+HMIS-only.

## 4. Decisions (user)

- Template tab: option C, both views (survey's own indicators first, Sambodhi template second).
- Matches are **shown straight away, labelled** (not admin-approved first); admins can
  correct them.
- Approach A.
- Compute Indicators: leave as is.
- Assumed (user told "proceed" without objecting): other-year matches shown with a year note;
  corrections by anyone with edit access.

## 5. Design

### 5.1 Dashboard KPIs tab: `GET /kpi/dashboard?survey_id=` gains `key_figures`

Existing `kpis` (the 28) and `added` stay unchanged, so the portal can switch when ready.
New `key_figures`, in this order, each figure once:

1. the Dashboard's cards: `dash_config` cards if Configure set them, else
   `figures.default_cards`;
2. other named figures (the 28 that this survey can compute, `Figure.named`);
3. derived rates (`Figure.derived`);
4. added KPIs (`Figure.added`).

Each row: `figure_id`, `key` (stable), `name` (meaning label), `theme`, `unit`, `kind`,
`direction`, `source` (Census / HMIS / Website: <site> / Uploaded file: <name> / live feed),
`formula` in plain words (named: `dashboard_kpis.source_formula`; derived and added: the
existing words helpers; plain figure: "As reported by <source>"), `meaning` (named KPI's
meaning, added KPI's definition, else null), `value`, `value_text`, `scope_text`
("All India · 2019-2020 · Full year"), `available`, `reason`, `data_quality_flag`.

Values come from `suggestions.views(ctx, figures)` (All India, or the survey's only state; the
default period, else the latest one with a value), the same as `added` today. Where the
figure has a value in the Dashboard's default period this is the Dashboard card's number;
where it has none, the KPIs page shows the latest period that has one and `scope_text` names
it (the Dashboard shows blank there). `views` is not changed. *(Builder-check call.)*

### 5.2 This survey's indicators: `GET /kpi/indicators?survey_id=`

Every figure in `ctx.figures` (hidden figures from Configure left out), grouped by
`meaning.theme` (null → "Other"), with the same row fields as 5.1. Filters `theme`, `source`.
Returns `themes` with counts for the portal's filter. Nothing here is ever "unavailable":
a figure with no value in any period shows `value: null` with a reason.

### 5.3 Sambodhi template view: `GET /kpi/template?survey_id=`

The 227 in template order, each with the template's text (theme, name, definition,
template_source) plus this survey's coverage:

| `coverage` | When | Value shown |
|---|---|---|
| `recipe` | its fixed recipe's columns are all in this survey's merge | the recipe, rolled up like the Dashboard (see below) |
| `proxy` | as today's proxy recipe, columns present, and no `matched` figure from the source the template names | same, labelled proxy |
| `matched` | a stored match (5.4) whose figure is in this survey | the figure's Dashboard value |
| `not_in_survey` | it has a recipe but this survey lacks the columns, and nothing matched | none; `reason` names what's missing ("HMIS isn't merged in this survey") |
| `unavailable` | no recipe, nothing matched | none; today's reason |

Order of preference: a `person` match > `recipe` (source as named) > a match from the source
the template names (e.g. an uploaded NFHS-5 figure for an NFHS-5 indicator) > `proxy` > other
`rule` / `assistant` matches. A person can override a recipe by picking another figure.

`matched` rows carry `match`: `{figure_id, figure_label, source, how: rule|assistant|person,
evidence}` (evidence = one short line: "same name and unit", or the assistant's reason).
Summary counts per theme and per coverage replace today's `by_theme`.

Recipe values: the per-indicator recipe evaluates per district today (`indicators.evaluate`).
For the template view, the value is the All-India / survey-state figure: the builder maps each
recipe to the matching Dashboard figure where one exists (most of the 40 equal one of the 28
named figures or a plain column), else rolls it up through `kpi/aggregation.py`. Never an
average of district rates where a total ÷ total exists.

Identity rows (State, District, block names) are `recipe` when the survey has places at that
level; never matched.

`GET /kpi/catalog` (no survey) is left unchanged.

### 5.4 Matching: job `kpi_template_match`

Queued by `dashboard.prepare.enqueue_after_merge` (own `try/except`, skipped when one is
already queued for the survey, never fails the merge), like `dashboard_forecast`. Also
`POST /kpi/template/match` `{survey_id}` → 202 to re-run by hand.

Per run, for template indicators not covered by a recipe (or covered only by a proxy):

1. **Rules**: compare the indicator name, with survey/round/year noise removed ("NFHS 5
   District level (2019-20)"), against each figure's meaning label and raw header; same unit
   kind (% with %, count with count, per-1,000 with per-1,000). A clear single best match is
   stored `how: rule`.
2. **Assistant**: indicators still open + figures not yet matched go to `app/llm` in one or a
   few calls (cap like `MAX_PER_CALL`), names / units / source only, never values. The model
   answers by index. Every answer is checked in code: figure exists, unit kind agrees, round
   not in conflict. Passed ones stored `how: assistant` with its reason. No key / timeout /
   bad JSON = no assistant matches; the run still succeeds.
3. **Round check (both steps)**: an indicator naming a survey round (NFHS-4 / NFHS-5,
   Census 2011) is never matched to a figure whose table, file or label names a different
   round. A plain year in the name ("TB deaths HMIS (2019-20)", "during 2021") does **not**
   block: the match is made and carries `year_note` ("Template asks for 2019-20; this value
   is for 2023-24") when the value shown is for another year. Where the figure has the
   indicator's year, the value is taken at that year. *(Plan assumption, stated to the user.)*
4. **Unit kind (both steps)**: 187 indicators have no unit. The kind is read from the name
   ("percentage", "%", "rate"/"ratio" with "per 1,000/100,000" → pct/per; "number of",
   "no of", "total", "count" → count). Known kinds must agree with the figure's. An unknown
   kind matches only on a near-exact name. The TSV is not changed. *(Builder-check call.)*

One figure may fill several indicators (population appears under two themes); an indicator
holds at most one figure. Fingerprints (indicator id + figure key + label + unit) stop repeat
assistant calls for unchanged figures, as in `dashboard_prepare`.

### 5.5 Corrections: `PATCH /kpi/template/matches`

`{survey_id, indicator_id, figure_id | null}`: a figure id = "use this one" (stored
`how: person`); null = "wrong match, leave it uncovered" (stored as a person rejection, so no
later run re-matches it to that figure). A person's choice is never overwritten by a run.
`DELETE` of a person row (or `figure_id` = `"auto"`) hands the indicator back to the rules
and assistant.

### 5.6 Storage

New table `dash_template_matches` (prefix `dash_` so Alembic sees it):
`survey_id`, `indicator_id`, `figure_key` (stable key, so renamed Website/upload tables keep
matches), `how` (rule | assistant | person), `status` (active | rejected), `evidence`,
`fingerprint`, `updated_by`, timestamps; unique (`survey_id`, `indicator_id`, `figure_key`).
Migration generated, applied by the user. Missing table (migration not applied): the template
view still works with recipes only and a warning, matches are not stored, PATCH answers 503.

### 5.7 Access rules and docs

Each new route needs a `RULES` entry (`app/core/access_rules.py`): `GET /kpi/indicators`,
`GET /kpi/template` → `view()`; `POST /kpi/template/match`, `PATCH /kpi/template/matches`
→ `edit()`: anyone who can edit the survey corrects matches, like Merge and Add KPI
*(plan assumption, stated to the user)*. `survey_id` stays in the call like every other
survey call; taking it from the note when missing is a separate, API-wide change. Update `docs/dashboard-frontend-guide.md` §22 (Dashboard KPIs) and add a section
for the two template views and corrections; update the per-call table in
`docs/frontend-guide.md` §11.

## 6. Constraints

- No model at view time; the model never sees values; every number from the Dashboard's code.
- Every roll-up through `kpi/aggregation.py` / `scope_values`.
- Use `merging/figure_kinds.py` to tell Website vs upload figures, never `startswith("web_")`.
- Same filters give the same answer; the cached `Context` keys on the latest merge.
- Migrations: generate only; the user applies them.

## 7. Left to the builder

- Exact rule thresholds for name matching, and how labels are normalised.
- Whether `key_figures` and `/kpi/indicators` share one row builder (they should).
- Prompt wording for the matching call, and batch size.
- How recipe values map to Dashboard figures (5.3), as long as numbers equal the Dashboard's.
- Tests: rules matching, round check, precedence (person > recipe > named-source match >
  proxy), corrections surviving a re-merge and a table rename, missing-table fallback,
  `key_figures` values equal to `/dashboards/{id}/view` card values for the same view.
