# Nima answers by writing a query: design

Date: 2026-12-08. Status: draft for review.
Scope: the assistant's data answers (`app/modules/agent/`), and a test set that measures them.
Related: agent spec `2026-11-23-etl-agent-design.md` §9, LangGraph design `2026-11-30-agent-langgraph-design.md`.

## 1. Why

Nima answers data questions with one maths lookup (`aggregate`: add up or average one
figure, overall or per state/district, one period). Testing on survey 101 found a new
failure with almost every new kind of question, each patched separately:

| Question | Failure |
|---|---|
| Top 10 districts by deliveries | lookup cut the list at 50 unsorted rows; model sorted itself |
| Lowest literacy states | model invented literate ÷ illiterate |
| % home deliveries nationally | averaged district percentages (6.14% vs true 5.37%) |
| Districts with > 10,000 live births: average sex ratio | no way to filter; Nima gave up |

The user's point (2026-12-08): we can't list every scenario in advance, and there is no
golden set of questions. A fixed menu of lookups will always miss the next kind of
question. Plain RAG (retrieve rows, let the model read) can't add up 609 districts or rank
them, so it is not the answer for numbers either.

Chosen approach (user, 2026-12-08): **the model writes a query; our code checks it and
runs it on a clean, safe view of the survey's data**. RAG stays for meanings and run
history. A test set is generated for any survey and grows from real questions.

## 2. Goals, non-goals, anti-goals

Goals
- Answer any question the survey's merged data can answer (filters, rankings, shares,
  comparisons between years, rates from two figures, counts of places, averages over a
  group), without adding a new lookup per question type.
- The same numbers as the dashboard and reports for the same figure, place and period.
- Every number is computed by code; every answer says how it was worked out.
- Works on any survey (Census / HMIS / Website / live feeds in any mix) with no
  per-survey work.
- Measured: pass rate per question type, per survey, from a test set that anyone can
  regenerate and extend.

Non-goals
- New data sources, new merges, changes to what the dashboard shows.
- Survey creation and monitoring flows (separate capabilities, later).
- Answers in other languages.
- Portal (Laravel) redesign; at most one optional field to show the method.

Anti-goals (a failure even if it "works")
- The model writing a number itself.
- A query reaching anything but the one survey's view: another survey, the database,
  files, the network.
- Silently wrong totals from known traps: Census counted once per row instead of once
  per district; HMIS percentages averaged across places; cumulative HMIS periods added
  together.
- An answer whose method can't be checked by a person.

## 3. Constraints (already decided)

- Model: gpt-oss-120b on Bedrock Mantle (Mumbai), via `app/llm/client.py`. Never send
  `response_format`. 45 s per reply (`llm_chat_turn_seconds`), at most 8 tool calls.
- The number guard (`llm/guard.py`) and place check (`llm/places.py`) stay on every reply.
- Scope (partner, user, survey) comes from the request, never the model.
- Changes are only proposed and applied on Approve (unchanged).
- Migrations are generated, never applied by us. This design needs none.
- Project rule change: CLAUDE.md says the model never writes SQL. With this design it
  writes a read-only query that code validates and runs; it still never produces a number.
  CLAUDE.md is updated accordingly.

## 4. Approaches considered

| | A. Fixed lookups (today) | B. Plain RAG over rows | **C. Model writes a query (chosen)** |
|---|---|---|---|
| New kinds of question | each needs a new lookup | reads, can't calculate | anything the data can answer |
| Who calculates | code | the model | code |
| Main risk | gives up or improvises | wrong totals | a wrong query (column, formula, period) |
| Controls | — | weak | safe view, rules checked before running, method shown |

A: the failures above. B: 609 districts don't fit in a prompt (survey 101 is ~2.4M
tokens) and models can't add hundreds of numbers. C chosen by the user.

Within C, three ways to run the query:
- **DuckDB in process over in-memory tables (chosen, builder's call):** the query only
  sees the tables we register; external access off; same SQL in dev (SQLite) and prod
  (Postgres); fast on these sizes (largest survey: 5,528 rows).
- SQL on the real database with a read-only role and views: needs DB roles and per-survey
  views, differs between SQLite and Postgres, and one mistake exposes other surveys.
- A restricted JSON query format: easiest to check, but it is a fixed menu again.

## 5. The design

### 5.1 Nima's view of a survey

Built in memory per survey from the same prepared data the dashboard uses
(`dashboard_report.service.load_context` / `dashboard.context.get_context`, cached and
keyed by the latest merge), so figures, place names, district ids, literacy bases and
HMIS percentage formulas are the dashboard's. Four tables plus a catalogue:

| Table | One row per | Holds |
|---|---|---|
| `places` | district | state, district, Census 2011 figures (once per district), Census rates the dashboard defines (literacy rates, sex ratio…) as ready columns |
| `hmis` | district × HMIS period | year (`2019-2020`), period (`Apr–Mar`, `Apr–Jun`…), HMIS counts, HMIS's own district percentages |
| `web` | district × year | Website figures (district level), readable names |
| `state_figures` | state × year × figure | live feeds' own state values (never summed from districts) |
| `figures` | figure | name, table, column, unit, kind (count / rate), **how to combine across places**, source, years/periods available, definition |

Rules built into the shape, so the traps can't happen:
- Census sits only in `places`, one row per district: summing it can't double count.
- `hmis` keeps periods apart; the catalogue says HMIS periods are cumulative.
- For each HMIS percentage with a verified formula (`constants/hmis_pct_formulas.py`) the
  catalogue gives the combine rule `SUM(<numerator>) / SUM(<denominator>) * 100`; for others
  "average of districts only (no true total)".
- Column names are readable snake_case taken from the figure labels (for example
  `institutional_deliveries`, `pct_home_deliveries`), unique within the survey and stable
  for the same merged column. The catalogue maps each to the original column id.
- Places are joined by district id; `state` and `district` are canonical names (crosswalk).
- **Previous years (builder's call, follows the dashboard):** HMIS's own previous-year
  columns (`<col>_prev_hmis`) become rows of the earlier year in `hmis`, marked
  `from_previous_columns = true`, so "change since last year" works when only one year was
  fetched (as the dashboard does). When that earlier year was also fetched, the fetched
  rows win and the derived ones are dropped.
- **Flagged values (builder's call, follows `dashboard/trust.rankable`):** values stay as
  they are (totals include them, as on the dashboard), and each table gets a `<figure>_flag`
  column (`over_100`, `negative`, or empty). The catalogue says rankings, filters, best /
  worst and counts of places leave flagged values out; the check in 5.3 enforces it.
- **Live-feed state values (builder's call, follows the dashboard):** a state's value for a
  live-feed figure is the source's own figure in `state_figures`, never a sum of its
  districts in `web`. The catalogue says so for those figures; 5.3 refuses the sum.

### 5.2 Tools

The three data lookups `list_columns`, `find_indicator`, `aggregate` are replaced by:

- `describe_data(text?)`: the tables with row counts, periods and years present, states
  present, and the catalogue entries matching `text` (word and meaning search, the
  existing RAG store), each with its combine rule. Without `text`: the tables and the
  most-used figures.
- `run_query(sql, explain)`: `explain` is one plain sentence of the method ("districts with
  more than 10,000 live births in 2019-20, then the average sex ratio at birth"). Returns
  up to 50 rows, the total row count, the columns, and the `explain` text back.

Refresh, run history, sources and change proposals keep their tools unchanged.

### 5.3 Checks before a query runs (code)

Refused with a message the model can act on:
- Anything but one `SELECT` / `WITH … SELECT` statement; any table not in the view; file,
  URL, extension, `PRAGMA`, `ATTACH`, `COPY`, `INSTALL`, `SET` and similar. DuckDB runs with
  external access disabled, a memory cap and a 10 s limit.
- Known traps, checked on the parsed query:
  - `AVG` or `SUM` of **any rate** over several places when the catalogue has a
    total-over-total rule for it (HMIS percentages with a verified formula, Census rates such
    as literacy and sex ratio, Website ÷ Census rates): refused with that rule. (Builder's
    call: the dashboard combines all of these as a ratio of totals, so averaging any of them
    breaks the "same numbers" goal, not only the HMIS case.)
  - Ranking, filtering or counting places on a figure with flagged values without leaving
    them out (`<figure>_flag` empty): refused, naming the flag column.
  - Summing `web` districts of a live-feed figure into a state value when `state_figures`
    has that state and year: refused, pointing to `state_figures`.
  - Aggregating `hmis` without one period (or year) filter when the data holds several
    cumulative periods: refused, naming the periods.
  - Adding a `state_figures` value across states for a rate: refused.
- Results over 200 rows are cut; the model sees at most 50 and the total.

### 5.4 The answer

- The number guard and place check run as today; facts = the query results.
- The reply gets a new optional field `method`: `{explain, sql}` for the last query (or
  each query) the answer used. The answer text ends with one short "How:" line from
  `explain`. The portal may show the SQL under "How this was worked out".
- When the data can't answer (figure absent, wrong level), Nima says so and names what
  the survey does have (from `describe_data`), never a guess.

### 5.5 Instructions to the model

The system prompt describes the four tables, the combine rules, "one period for HMIS",
"Census is 2011, in `places`", and 6–8 worked examples covering: one value, a place's value,
top / bottom N, filter by a condition, share of a total, change between two years, a rate
from two figures (Website ÷ Census), count of places matching.

## 6. Test set

### 6.1 Generated, for any survey

A generator reads a survey's catalogue and writes questions per **question type**, with
expected answers computed by a **separate reference** (plain pandas from `dashboard_master`
with the documented rules, not the view or DuckDB code), so a bug in Nima's view can't
vouch for itself.

What the reference may share with the view (builder's call): the **definitions** (place
names and district ids from `dashboard_report.frame.prepare` / the crosswalk, the formula list
in `hmis_pct_formulas`, the dashboard's figure definitions), because those are the agreed
meaning of the data, already tested on their own. What it must do itself: every
aggregation (once-per-district Census, one HMIS period, totals over totals, rankings without
flagged values, state values from `state_figures`). So a wrong definition is caught by its
own tests; a wrong calculation in the view is caught by the test set.

| Type | Template example |
|---|---|
| single value | What is the total {figure} in India in {period}? |
| place value | What is {figure} in {state} / {district}? |
| ranking | Top / bottom {n} {states/districts} by {figure} |
| filter | Among districts with {figure A} over {x}, what is the average {figure B}? |
| share | What share of India's {count} is in {state}? |
| change | How did {figure} change in {state} between {year 1} and {year 2}? |
| rate | {count} per {1,000} {population} by state |
| count of places | How many districts have {figure} below {x}? |
| definition | What does {figure} measure? |
| not answerable | a figure / place / year the survey doesn't have |

Figures, places, thresholds and years are drawn from the survey's own data with a fixed
seed, so a run can be repeated. Expected answers carry a tolerance (rounding, lakh/crore
wording) and, for lists, the expected places in order.

### 6.2 Real questions

Questions people ask are already stored (`agent_messages`). A short script lists recent
ones; a person adds the good ones, with the expected answer, to the test set. (Thumbs
up / down, when built, feeds the same list.)

### 6.3 Runner

`scripts/run_agent_eval.py` grows: `--survey` (several), `--types`, `--per-type N`,
`--seed`. Each answer is checked for the expected numbers (any wording) and places; the
report gives pass rate per type and per survey, wrong answers with Nima's method beside
the expected one, tokens and cost. Results are saved to a file for comparison between runs.

First run: surveys 101 (Census + HMIS + Website), 5 (HMIS + Website), 102 (Website and
live feeds only), ~10 questions per type per survey. Needs a working Bedrock key and the
user's go-ahead (cost: a few dollars at most at current prices).

## 7. Rollout

- Built next to the current tools; a setting `PLATFORM_AGENT_DATA_TOOLS` = `query` (new) or
  `lookups` (today's), so the same test set can be run on both and compared.
- Default switches to `query` when its pass rate beats `lookups` on the three surveys.
- Today's fixes (rankings by code, ready-made formulas, true HMIS percentages, district ids)
  stay: the view is built from them.

## 8. Decided with the user

- Approach C (model writes the query, code runs it); RAG for meanings and run history.
- Test set generated per survey plus real questions, not hand-written per survey.
- Change of project rule: the model may write a read-only query; it never produces a number.

## 9. Calls made in this document (for the user to check)

- Previous-year HMIS columns become earlier-year rows; fetched years win (5.1).
- Flagged values kept in totals, left out of rankings / filters / counts (5.1, 5.3).
- Live-feed state values only from `state_figures` (5.1, 5.3).
- Averaging refused for every rate the dashboard combines as a ratio of totals (5.3).
- The test reference shares definitions with the view but does every calculation itself (6.1).

## 10. Left to the builder

- DuckDB as the engine, and how the view is cached between replies.
- Readable column naming scheme (stable, unique, from labels).
- How the trap checks parse the query (DuckDB's own parser / `json_serialize_sql`, or a
  SQL parser library).
- The exact prompt wording and examples.
- Generator templates beyond the table above, thresholds and sampling.
