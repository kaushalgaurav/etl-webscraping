# Suggested KPIs an admin can add (design)

Date: 2026-12-09. Status: draft for approval.

## 1. Why

On the KPIs page an admin can already ask for KPIs in free text ("Ask with a prompt") or let
the assistant generate some. Free text lets a person ask for anything: columns that don't
exist, formulas that make no sense. The user wants a safer way to add indicators: **we offer
8–10 suggestions built from the survey's own data, and the admin picks one.** A picked KPI
becomes part of the survey: it shows on the KPIs page with the 28 Dashboard KPIs, and on the
Dashboard and in the PDF reports like any other figure (user's choice, 2026-12-09, "option 2").

The user also asked that KPI generation use the same model as Nima (gpt-oss-120b on Bedrock)
instead of Claude. That covers the new suggestions and the two existing calls (Auto-generate,
Ask with a prompt).

## 2. Goals

- "Suggest indicators" on the KPIs page gives up to 10 suggestions for this survey, each with a
  name, what it measures, its formula in words, and its value, all worked out by our code.
- The admin adds one suggestion at a time; an added KPI can be removed.
- An added KPI is a Dashboard figure: in the Indicator drop-down, available as a card in
  Configure, with map, ranking, findings, trend and PDF pages, following the period and place
  filters. Its number on the KPIs page is the Dashboard's number for the same view.
- All model calls in the KPI module go through `app/llm` (gpt-oss): logged in `llm_calls`,
  counted in the daily token limit.

## 3. Non-goals

- Typing a KPI or editing a suggestion's formula. The admin can only rename it and change its
  direction or theme, through the Dashboard's existing Configure (figure meaning).
- Changing the 28 fixed Dashboard KPIs or the template's 227 indicators.
- Removing "Ask with a prompt" or Auto-generate (they stay, now on gpt-oss).
- KPIs other than a ratio of two figures (see §5.1).
- Hindi names for added KPIs (the Dashboard stays English; PDFs translate as today).

## 4. Anti-goals (would be a failure even if it works)

- A number the model wrote. The model only picks figures and words; every value is our code's.
- A suggestion that repeats a figure the survey already has, or one already added.
- An added KPI that shows one number on the KPIs page and another on the Dashboard for the
  same period and place.
- An added KPI that breaks the Dashboard, reports or Nima when a later merge no longer has its
  data. It then disappears from them quietly and the KPIs page says why.

## 5. Design

### 5.1 What a suggestion is

A suggestion is **one figure divided by another, times a scale**: `numerator ÷ denominator ×
scale`, scale ∈ {1, 100, 1,000, 100,000}. This is the Dashboard's `ratio_of_sums` spec, the
same one the 28 named rates and the Website derived rates use, so the Dashboard computes it
with no new arithmetic.

Why only ratios: every number column the survey merged is already a Dashboard figure (a count
summed, a rate averaged), so a single-column "KPI" would only repeat one. What a survey lacks
are rates between its figures (deliveries per 1,000 people, full ANC as a share of ANC
registrations). Builder's call: nothing else in v1.

Allowed pairs (code checks, not the model):

- Both are district-level figures of the survey's catalogue (`figures.catalog`): not
  `state_only`, not `difference`, not a named KPI, not a derived or added figure, `spec` with a
  single `numerator` column. Numerator and denominator differ.
- **Census denominator:** allowed under any numerator (Census is a fixed reference, the way
  KPI-12-style "per 1,000 population" named figures already work).
- **HMIS ÷ HMIS:** allowed.
- **Website ÷ Website:** only when `figures._pairable(num, den)` is true (same table, or same
  site with the same kind of total).
- Anything else (HMIS ÷ Website, Website ÷ HMIS, anything ÷ a rate) is refused. A rate
  figure (`kind == "rate"`) is never a numerator or denominator.

### 5.2 Making suggestions (background job `kpi_suggest`)

`POST /kpi/suggestions` queues the job (gpt-oss can take 10–40 s; the portal's proxy has cut
long requests before). The job:

1. Loads the survey's Dashboard `Context` (`dashboard.context.get_context`).
2. Lists the candidate figures (§5.1) for the model: figure id, readable label (the
   Dashboard's, after Configure's names), group, kind, unit, and the figure's total for the
   default view (§5.4) as a size hint. Also lists what already exists, to avoid: the named
   KPIs, derived rates and added KPIs, as "numerator ÷ denominator" in words.
3. Asks gpt-oss (`app.llm.jsonreply.json_reply`, purpose `kpi_suggest`, reasoning medium) for
   up to 15 proposals: `name`, `definition` (one sentence), `numerator` and `denominator`
   (figure ids from the list), `scale`, `unit`, `direction` (up / down / neutral), `theme`,
   `why` (one sentence: what a decision-maker learns). Rules in the prompt: only ids from the
   list, no repeat of what exists, a share (×100) only when the numerator is part of the
   denominator.
4. Checks each proposal in code, dropping and counting any that fail:
   - both ids in the candidate list and an allowed pair (§5.1);
   - not the same column pair as an existing figure, an added KPI or an earlier proposal;
   - scale is one of the four; unit, name and definition not empty;
   - its value for its view (§5.4), computed by the Dashboard's own code
     (`summary.scope_values` with a temporary `Figure`), is a finite number, the
     denominator's total there is above 0, and a ×100 share is at most 100;
   - it has a value for at least 3 places at that view (so a map and a ranking mean
     something).
5. Keeps the first 10 that pass, in the model's order. Fewer than 8 is fine: never padded.
   The run replaces this survey's earlier unadded suggestions (§5.3) and returns them.

Daily limits: `POST /kpi/suggestions` checks the shared token limit first (§5.7) and
answers 429 when it is reached.

### 5.3 Storage: table `dash_kpis` (migration, applied by hand)

One row per suggestion; adding flips its status. Prefix `dash_` (Alembic hides
`dashboard_*`). Base `WebTableBase` (BIGINT id, UUID `external_id`, `created_at`,
`updated_at`) and `partner_id` like `dash_config`.

| Column | |
|---|---|
| `survey_id` | |
| `status` | `suggested` / `added` |
| `job_id` | the run that suggested it |
| `name`, `definition`, `why` | the model's words (name ≤ 120 characters) |
| `numerator`, `denominator` | merged column names at suggestion time (what the Dashboard divides) |
| `numerator_key`, `denominator_key` | stable keys (`meaning.stable_key`): a Website figure's `web:<table external_id>:<field>`, else the column itself |
| `numerator_label`, `denominator_label` | labels at suggestion time, for the formula in words |
| `scale`, `unit`, `direction`, `theme` | |
| `value`, `value_text`, `scope_text` | the value shown when suggested, and for which view |
| `added_at`, `added_by` | `added_by` = the portal's `user_id` if sent |

A new run deletes the survey's `suggested` rows, never `added` ones. Removing an added KPI
deletes its row. At most 30 added KPIs per survey (409 past that).

Without the migration applied: the suggestion and add endpoints answer 503 "apply the
migration", and the Dashboard, reports and Nima carry on without added KPIs (warning logged,
the same pattern as the other `dash_` tables).

### 5.4 The view a value is shown for

Place: All India, or the survey's only state when all its rows are in one state (the rule
`/filters` already uses). Period: the Dashboard's default period (`frame.default_slice`) when
both parts have values there; otherwise the **latest period where both parts have values**
(a Website table saved for another year, a live feed filed under the current financial year).
So each suggestion and added KPI is checked and shown at its own view, and `scope_text` says
which, e.g. "All India · 2019-2020 · Full year (Apr–Mar)". On the KPIs page each added row
carries its `scope_text`, because the 28 rows beside it keep their own calculation (non-goal).

### 5.5 Added KPIs on the Dashboard

`dashboard_report.service.load_context` appends one `Figure` per added KPI whose two parts
are still in the survey's merged data (filled). Each part is found by its stable key first
(`meaning.web_fields`: merged column → `<table external_id>:<field>`, the same lookup
Configure's settings use), then by the stored column name, so a renamed Website table keeps
its added KPIs after the next merge:

- `id` = `kpi_<external_id as 32 hex>`; `meaning.stable_key` returns the id itself for an added
  figure (checked before its derived/Website branches), so Configure settings, dismissals and
  cards stay with it.
- `label` = name, `unit`, `direction`, `domain`/theme from the row; `kind` = `rate`;
  `group` = the numerator's group; `spec` = `{"id", "aggregation": "ratio_of_sums",
  "numerator", "denominator", "scale"}`; `columns` = both; `derived` = False; new field
  `added` = True (in `Figure.public()`, so the portal can tag it "Added"). Added KPIs are
  **opt-in**: `figures.default_cards` and `default_headline` skip them, so adding one never
  changes a survey's default cards, headline or reports; an admin puts one on a card or makes
  it the headline in Configure;
  `note` = "<numerator label> ÷ <denominator label> × <scale>. Added from a suggestion."
- Its meaning (direction, theme) enters `meaning.py` as `assistant`, so a person's Configure
  correction wins, as for every figure.

Caches: the Dashboard context and Nima's query view are cached per survey + latest merge.
Add and remove call `dashboard.context.invalidate(survey_id)` and the query view's
equivalent, so the next request sees the change. Builder checks every cache keyed that way.

Reports and Nima get added KPIs through the same `Context`; nothing else changes there.
In Nima's query view an added KPI is a rate with `combine = SUM(num)/SUM(den)*scale`, like
the other derived rates.

When a later merge no longer has one of its columns, the figure is simply not in the
catalogue (Dashboard, reports, Nima don't see it) and the KPIs page lists it with
`available: false` and the reason (§5.6). It comes back by itself if a later merge has the
columns again.

### 5.6 API (prefix `/kpi`)

| Call | Does |
|---|---|
| `POST /kpi/suggestions` `{survey_id}` | Queue job `kpi_suggest` → 202 `{job_id}`. While one runs for the survey, 409 with its `job_id`. 404 when the survey has nothing merged. |
| `GET /jobs/{job_id}` | Existing. `result` = `{suggestions: [...], dropped: n, scope_text}`. |
| `GET /kpi/suggestions?survey_id=` | The survey's current suggestions (last run), so reopening the panel needs no new run. `[]` when none. |
| `POST /kpi/added` `{survey_id, suggestion_id, user_id?}` | Adds one: 201 with the added KPI. Only a stored suggestion's `external_id` is accepted; there is no way to send a formula. 404 unknown, 409 already added / limit reached. |
| `DELETE /kpi/added/{id}?survey_id=` | Removes one: 204. |
| `GET /kpi/dashboard` (existing) | Gains `added`: one row per added KPI, same fields as its `kpis` rows (`id`, `name`, `domain` = theme, `aggregation` = `ratio_of_sums`, `source_formula` in words, `meaning` = definition, `unit`, `latest_snapshot` = the Dashboard's value for its view (§5.4), `available`, `reason`, `data_quality_flag` when a % is over 100) plus `added: true`, `figure_id`, `scope_text`. |

A suggestion in any reply: `{id, name, definition, why, formula (in words), unit, direction,
theme, value, value_text, scope_text}`. Column names are not shown to people.

### 5.7 Auto-generate and Ask with a prompt move to gpt-oss

`kpi/dynamic.propose` and `kpi/claude_client.propose_kpis` call `app/llm` (`json_reply`,
purposes `kpi_generate` and `kpi_prompt`) with the same Pydantic models and the same column
checks and computations afterwards. `LlmUnavailable` → 503 with Nima's wording. Past the daily token
limit (`agent/limits.py`'s shared total, the one every `llm_calls` purpose counts towards),
all three KPI calls are refused with 429 and the same message as Nima; the per-person
question limit stays chat-only. The `anthropic` import leaves the KPI module;
`ANTHROPIC_API_KEY` / `CLAUDE_MODEL` are then unused by the app (CLAUDE.md and `.env.example`
updated). The switch is not held back by a comparison (the user asked for it; the Claude
balance is low): after building, run Auto-generate on surveys 101 and 102 on gpt-oss and report
how many proposals passed the checks and how many were rejected, so the user can judge.

### 5.8 Frontend guide and test portal

- `docs/dashboard-frontend-guide.md`: a new Part C "KPIs page: suggested indicators" with the
  calls, the panel (mock-up below), the states (running, none found, limit reached, migration
  missing) and the "Added" tag on Dashboard figures.
- Test portal (`/ui`, test_main only, its own commit): the KPIs page gets the panel.

```
KPIs › Dashboard KPIs                                    [ + Suggest indicators ]
  KPI-01 Total Population ............ 121.09 Cr
  …
  Added
  Deliveries per 1,000 people ........ 18.4      (All India · 2019-2020 full year)  [Remove]

┌ Suggested for this survey (8) ─────────────────────────────── [Suggest again] ┐
│ Deliveries per 1,000 people   18.4   Live births ÷ Total population × 1,000     │
│   Shows how many births the health system records for its population.  [Add]   │
│ Full ANC share                62.1%  ANC 4+ visits ÷ ANC registrations × 100    │
│   …                                                                    [Add]   │
└────────────────────────────────────────────────────────────────────────────────┘
```

## 6. Approaches considered

1. **KPIs page only:** an added KPI is a list entry with one number. Smaller, but it can't be
   filtered, mapped or printed, and its number could disagree with the Dashboard's.
2. **A Dashboard figure (picked by the user):** the added KPI goes through the Dashboard's
   own figure machinery, so every surface gets it and the numbers always match.

For making the suggestions:

- **gpt-oss picks figure pairs, code checks and computes (picked):** follows the user's ask
  (same model as Nima, suggestions from the survey's data); the model never writes a number.
- Fixed dictionary formulas only: already done for Website tables (`derived_rates`); too
  narrow for Census and HMIS mixes.
- Free typing: what the user wants to avoid.

## 7. Constraints

- Never apply migrations; generate the migration and tell the user (global instruction).
- Model: `app/llm` only, never `response_format` (CLAUDE.md). Tests use `FakeLlm`.
- Aggregation only through the Dashboard's code (`kpi/aggregation.py` rule: Census once per
  place).
- Editing `.py` restarts the user's `--reload` server: check no job is running first.

## 8. Left to the builder

Prompt wording; how the candidate list is trimmed if very long (largest totals first, at most
~150 figures); the exact `scope_text` wording; where in the KPI router the new endpoints sit;
test layout.
