# Nima Answers by Writing a Query: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Nima answers data questions by writing a read-only SQL query against an in-memory, trap-free view of one survey; code checks and runs it; a test set generated for any survey measures the result.

**Architecture:** A per-survey view (4 tables + a figure catalogue) is built from the dashboard's prepared `Context` and cached per merge. Two tools (`describe_data`, `run_query`) replace `list_columns` / `find_indicator` / `aggregate` when `PLATFORM_AGENT_DATA_TOOLS=query`. Queries run in DuckDB (external access off, time and memory capped) after parse-tree checks for the known traps. An evaluation package generates questions per type with answers from an independent pandas reference, and the eval runner scores them.

**Tech Stack:** Python 3.10, FastAPI, pandas, DuckDB (new), LangGraph (existing turn graph), pytest.

**Spec:** `docs/superpowers/specs/2026-12-08-nima-query-design.md`

## Global Constraints

- Model: gpt-oss-120b on Bedrock via `app/llm/client.py`; never send `response_format`; 45 s per reply; at most 8 tool calls (`tooling.MAX_TOOL_CALLS`).
- The number guard (`llm/guard.py`) and place check (`llm/places.py`) run on every reply; query results are facts.
- Scope (partner, user, survey) comes from the request; a query sees only that survey's view.
- No database migrations. No writes from a query. DuckDB: `enable_external_access=false`, `memory_limit='512MB'`, `threads=2`, 10 s limit.
- Result rows: at most 200 kept, at most 50 sent to the model, plus the total count.
- `PLATFORM_AGENT_DATA_TOOLS` = `lookups` (default until the eval says otherwise) or `query`.
- Tests never call the real model (`FakeLlm`). Run tests with `venv/bin/python -m pytest` from `platform/backend/`.
- Never commit test-portal files (`app/static/ui/`) on deployment branches; no Claude attribution lines in commits; the user pushes.
- Every number in a sentence comes from code; Census is 2011 and lives only in `places`; HMIS periods are cumulative within a financial year.

## Review Focus

1. The model uses an original column id (`inst_del_hmis`) or a misspelt name instead of a view name → the error lists the closest view names (Task 1 test `test_unknown_column_suggests_view_names`).
2. A survey with only state-level sources (no district frame) → the view has `state_figures` and `figures` only, and `describe_data` still works (Task 2 test `test_state_only_survey_view`).
3. `SELECT *` on a 400-column table → refused with "pick the columns you need" before results overflow the 6,000-character tool limit (Task 4 test `test_wide_result_is_refused`).
4. A place filter that matches nothing because of case or spelling (`district = 'patna'`) → "no rows" plus the closest known names (Task 4 test `test_no_rows_suggests_place_names`).
5. A query whose result is empty or all NULL → Nima gets an explicit "no data" result, not an empty list it might fill in (Task 4 test `test_empty_result_says_no_data`).

---

### Task 1: Safe query engine

**Files:**
- Create: `app/modules/agent/query/__init__.py`, `app/modules/agent/query/engine.py`
- Modify: `requirements.txt` (add `duckdb==<the version pip installs>`)
- Test: `tests/agent/query/__init__.py`, `tests/agent/query/test_engine.py`

**Interfaces:**
- Produces: `class QueryRefused(Exception)` (message shown to the model); `@dataclass QueryResult(columns: list[str], rows: list[dict], total_rows: int, truncated: bool)`; `run(tables: dict[str, pd.DataFrame], sql: str, *, max_rows: int = 200, seconds: float = 10) -> QueryResult`; `parse(sql: str) -> dict` (DuckDB's `json_serialize_sql` tree; raises `QueryRefused` for anything that isn't one SELECT); `MAX_MODEL_ROWS = 50`.

- [ ] **Step 1: Install and pin DuckDB.** Run `venv/bin/pip install duckdb`, then add the installed version to `requirements.txt` as `duckdb==X.Y.Z`. Expected: `venv/bin/python -c "import duckdb"` succeeds.
- [ ] **Step 2: Write the failing tests** in `test_engine.py`:
  - `test_select_runs_over_registered_tables`: `run({"t": df(a=[1,2,3])}, "SELECT SUM(a) AS s FROM t").rows == [{"s": 6}]`.
  - `test_only_one_select_is_allowed`: each of `"DROP TABLE t"`, `"SELECT 1; SELECT 2"`, `"COPY t TO 'x.csv'"`, `"ATTACH 'x.db'"`, `"PRAGMA version"`, `"INSTALL httpfs"`, `"SET threads=8"` raises `QueryRefused`.
  - `test_no_files_or_network`: `"SELECT * FROM read_csv('/etc/hosts')"` and `"SELECT * FROM 'https://example.org/x.csv'"` raise `QueryRefused`.
  - `test_unknown_table_is_refused`: `"SELECT * FROM dashboard_master"` raises `QueryRefused` whose message names the registered tables.
  - `test_unknown_column_suggests_view_names`: on table `hmis` with column `institutional_deliveries`, `"SELECT SUM(inst_del_hmis) FROM hmis"` raises `QueryRefused` containing `institutional_deliveries`.
  - `test_rows_are_capped`: 500-row table, `SELECT a FROM t` → `len(rows) == 200`, `total_rows == 500`, `truncated is True`.
  - `test_slow_query_is_stopped`: a cross join of three 10,000-row tables with `seconds=0.5` raises `QueryRefused` mentioning "took too long" within 3 s.
- [ ] **Step 3: Run them** — `venv/bin/python -m pytest tests/agent/query/test_engine.py -v`. Expected: FAIL (module missing).
- [ ] **Step 4: Implement `engine.py`.** A fresh `duckdb.connect(":memory:", config={"enable_external_access": False, "memory_limit": "512MB", "threads": 2})` per call; `parse` via `SELECT json_serialize_sql(?)` and refuse when `error` is true or `statements` ≠ 1 or the node isn't a SELECT; collect table names from `BASE_TABLE` nodes and refuse names not in `tables` (also any `TABLE_FUNCTION`); register frames with `con.register`; run on a worker thread and `con.interrupt()` after `seconds`; on a DuckDB binder error for a column, add up to 5 `difflib.get_close_matches` view column names. Values converted with `json_safe_records`-style rules (NaN → None, numpy → Python).
- [ ] **Step 5: Run the tests.** Expected: PASS.
- [ ] **Step 6: Commit** — `git add requirements.txt app/modules/agent/query tests/agent/query && git commit -m "feat(agent): safe in-memory query engine (DuckDB)"`.

### Task 2: The survey view and its figure catalogue

**Files:**
- Create: `app/modules/agent/query/view.py`, `app/modules/agent/query/naming.py`
- Test: `tests/agent/query/test_view.py`

**Interfaces:**
- Consumes: `dashboard.context.get_context(db, survey_id) -> Context` (prepared `df`, `state_df`, `figures`); `dashboard_report.frame` (`STATE`, `DISTRICT`, `PERIOD_LABELS`, `previous_year`); `constants.hmis_pct_formulas.formula`; `dashboard.trust` flag rules (`over_100` for `%` figures > 100, `negative` for counts < 0).
- Produces: `@dataclass ViewFigure(name, table, column, label, unit, kind, combine, source, years, definition, flag_column: str | None)` (named apart from the dashboard's `Figure`); `@dataclass SurveyView(survey_id, tables: dict[str, pd.DataFrame], figures: list[ViewFigure], hmis_periods: dict[str, list[str]], live_state_figures: set[str])`; `build_view(ctx: Context) -> SurveyView`; `get_view(db, survey_id) -> SurveyView` (LRU 4, keyed like `dashboard.context.cache_key`); `naming.column_names(labels: dict[str, str]) -> dict[str, str]` (original id → readable unique snake_case ≤ 60 chars, not an SQL keyword).
- Table columns (exact): `places(state, district, district_id, <census figures…>, <census rates…>)`; `hmis(state, district, district_id, year, period, from_previous_columns, <figures…>, <figure>_flag…)`; `web(state, district, district_id, year, <figures…>, <figure>_flag…)`; `state_figures(state, year, figure, value)`; `figures(name, table, label, unit, kind, combine, source, years, definition)`.
- `combine` values (exact strings): `"sum"`; `"sum over places (Census, once per district)"`; `"SUM(<num>) / SUM(<den>) * <scale>"` (view names, with `places.` / `web.` prefixes when the two are in different tables); `"average of districts only (no true total)"`; `"source's own state values: state_figures"`.

- [ ] **Step 1: Write the failing tests** (hand-made `Context` built with `dashboard_report.figures.catalog(frame.prepare(df))` on a 3-district frame: Census counts incl. literacy columns, HMIS 2019-20 `MonthUpToMarch` + `MonthUpToJune` with `_prev_hmis` columns, one Website year, and a `state_df` with one live figure):
  - `test_census_once_per_district`: `len(view.tables["places"]) == 3` and its population sum equals the frame's distinct-district sum.
  - `test_hmis_keeps_periods_apart_with_labels`: `set(hmis["period"]) == {"Apr–Jun", "Full year (Apr–Mar)"}`.
  - `test_previous_year_rows`: `hmis` has `2018-2019` rows with `from_previous_columns == True` built from `_prev_hmis`; when the frame also holds fetched 2018-2019 rows, only the fetched ones remain.
  - `test_flags`: a district with `pct_inst_del_hmis = 112` has `<name>_flag == "over_100"`; others NULL.
  - `test_combine_rules`: the home-delivery % figure's `combine == "SUM(home_deliveries) / SUM(total_reported_deliveries) * 100"` (names from `naming`); literacy rate's combine uses `population_aged_7_and_above`; an HMIS % without a formula says `"average of districts only (no true total)"`.
  - `test_state_figures_long_and_marked_live`: `state_figures` has one row per state × year × figure and the figure is in `view.live_state_figures`.
  - `test_names_are_readable_unique_and_stable`: two calls give the same names; no duplicates; no name is an SQL keyword.
  - `test_state_only_survey_view` (Review Focus 2): `ctx.df = None` → tables `state_figures` and `figures` only.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement `naming.py` and `view.py`.** Previous-year rows: for each fetched (district, year, period) take `<col>_prev_hmis` values into year `frame.previous_year(year)`; drop them where a fetched row exists for that (district, year, period). Census rates in `places` are per-district values of the dashboard's ratio figures (`num / den * scale`), with their num/den columns also present. `get_view` caches like `dashboard/context.py`.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Build the view for surveys 101, 5 and 102 on the local DB** (read-only): `venv/bin/python -c "from app.db.session import SessionLocal; from app.modules.agent.query.view import get_view; [print(s, {k: v.shape for k, v in get_view(SessionLocal(), s).tables.items()}) for s in (101, 5, 102)]"`. Expected: no error; `places` ≈ 640 rows for 101.
- [ ] **Step 6: Commit** — `git commit -m "feat(agent): per-survey query view and figure catalogue"`.

### Task 3: Trap checks on the parsed query

**Files:**
- Create: `app/modules/agent/query/checks.py`
- Test: `tests/agent/query/test_checks.py`

**Interfaces:**
- Consumes: `engine.parse`, `SurveyView`.
- Produces: `check(view: SurveyView, sql: str) -> None` (raises `engine.QueryRefused` with a fix the model can apply).

- [ ] **Step 1: Write the failing tests** (on the Task 2 test view):
  - `test_averaging_a_rate_is_refused`: `SELECT AVG(pct_home_deliveries) FROM hmis WHERE period='Full year (Apr–Mar)'` → refused, message contains the figure's `combine`. Same for `SUM`, and for `AVG(literacy_rate) FROM places`.
  - `test_rate_per_district_is_allowed`: `SELECT district, pct_home_deliveries FROM hmis WHERE period='Full year (Apr–Mar)'` and `... AVG(x) ... GROUP BY district` pass.
  - `test_hmis_needs_one_period`: `SELECT SUM(institutional_deliveries) FROM hmis` → refused naming both periods; with `WHERE period = 'Full year (Apr–Mar)'` passes; `period IN ('Apr–Jun','Full year (Apr–Mar)')` with `SUM` is refused.
  - `test_flagged_values_left_out_of_rankings`: `ORDER BY pct_institutional_deliveries DESC LIMIT 5` when that figure has flags → refused naming `<name>_flag`; with `WHERE <name>_flag IS NULL` passes. Plain `SUM` of a count with flags passes (totals keep them).
  - `test_live_state_value_not_summed_from_districts`: `SELECT state, SUM(<live figure>) FROM web GROUP BY state` → refused pointing to `state_figures`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement `check`.** Walk the parse tree: aggregate `FUNCTION` nodes (`avg`, `sum`, `mean`, `median`) whose `COLUMN_REF` children name a rate figure with a ratio `combine` → refused unless the SELECT's GROUP BY includes `district` or `district_id`; any aggregate over `hmis` → the WHERE must hold `period` compared with `=` to one constant when `view.hmis_periods` has a year with several periods; `ORDER BY` / WHERE comparisons / `COUNT` on a flagged figure → WHERE must reference its flag column; `SUM` of a `live_state_figures` column from `web` with `state` in GROUP BY or WHERE → refused.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat(agent): refuse known traps in Nima's queries"`.

### Task 4: `describe_data` and `run_query` tools in the chat turn

**Files:**
- Create: `app/modules/agent/capabilities/etl/query_tools.py`, `app/modules/agent/capabilities/etl/query_prompt.py`
- Modify: `app/core/config.py` (`agent_data_tools: Literal["lookups", "query"] = "lookups"`), `app/modules/agent/capabilities/etl/tools.py` (split `DATA_LOOKUPS` / `OTHER` tuples; `TOOLS` picks by setting), `app/modules/agent/capabilities/etl/prompt.py` (data line from the view in query mode), `app/modules/agent/graph.py` (collect `methods`; `finish` appends the "How:" line), `app/modules/agent/loop.py` (`AgentReply.method: list[dict] | None`), `docs/frontend-guide.md` (section 9: `method`), `.env.example`, `CLAUDE.md` (agent section; the "never writes SQL" rule becomes "writes a read-only query that code checks and runs")
- Test: `tests/agent/test_query_tools.py`

**Interfaces:**
- Consumes: `view.get_view`, `checks.check`, `engine.run`, `rag.store.get_store` (meaning search over `figures` labels).
- Produces: tools `describe_data(text?: str)` → `{summary, tables: [{name, rows, columns_count}], periods, states_count, figures: [{name, table, label, unit, kind, combine, years}]}` (≤ 40 figures); `run_query(sql: str, explain: str)` → `{summary: explain, method: {explain, sql}, columns, rows (≤ 50), total_rows, truncated, note?}`; `AgentReply.method = [{explain, sql}, …]` in call order.

- [ ] **Step 1: Write the failing tests** (FakeLlm, the Task 2 test view patched into `get_view`, `settings.agent_data_tools = "query"`):
  - `test_query_mode_offers_the_two_tools`: the model is offered `describe_data` and `run_query`, not `aggregate`.
  - `test_answer_from_a_query_with_method`: scripted `run_query` call then answer → reply text ends with `How: <explain>`; `reply.method == [{"explain": …, "sql": …}]`; the number guard accepts numbers from the rows.
  - `test_refused_query_goes_back_to_the_model`: a trap query returns `{"error": …}` with the fix; a second scripted query succeeds.
  - `test_wide_result_is_refused` (Review Focus 3): `SELECT * FROM hmis` → error "pick the columns you need" when more than 30 columns would come back.
  - `test_no_rows_suggests_place_names` (Review Focus 4): `WHERE district = 'patna'` with no rows → `note` contains `Patna`.
  - `test_empty_result_says_no_data` (Review Focus 5): all-NULL single row → `note` says there is no data for it and `rows == []`.
  - `test_lookups_mode_unchanged`: with the default setting the old three tools are offered.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** `query_prompt.py` holds the rules text (four tables, combine rules, one HMIS period, Census in `places`, flags out of rankings, state values from `state_figures`, write `explain` in plain words, say so when the data can't answer) and 8 worked examples: one value, a place's value, top/bottom N, filter by condition, share of a total, change between two years, rate from two figures across `web` and `places`, count of places matching. Place-name hint: when a WHERE compares `state`/`district` to a string and no rows return, add `difflib` close matches from the view.
- [ ] **Step 4: Run the tests, then the whole agent suite** — `venv/bin/python -m pytest tests/agent -q`. Expected: all pass.
- [ ] **Step 5: Commit** — `git commit -m "feat(agent): describe_data and run_query tools behind PLATFORM_AGENT_DATA_TOOLS"`.

### Task 5: Independent reference and question generator

**Files:**
- Create: `app/modules/agent/evaluation/__init__.py`, `app/modules/agent/evaluation/reference.py`, `app/modules/agent/evaluation/generate.py`, `scripts/generate_agent_tests.py`
- Test: `tests/agent/evaluation/__init__.py`, `tests/agent/evaluation/test_reference.py`, `tests/agent/evaluation/test_generate.py`

**Interfaces:**
- Consumes (definitions only, per spec 6.1): `survey.load_dashboard`, `dashboard_report.frame.prepare`, `hmis_pct_formulas`, `dashboard_report.figures.catalog` (labels, units, kinds, ratio specs). Must not import `agent.query`.
- Produces: `reference.Reference(df_prepared, state_df, figures)` with `total(figure_id, *, state=None, year=None, period=None) -> float | None`, `by_place(figure_id, level, *, state=None, year=None, period=None) -> dict[str, float]` (flagged values out), `share(figure_id, state, …) -> float`, `count_where(figure_id, op, threshold, level, …) -> int`, `filtered_average(figure_id, where_figure, op, threshold, …) -> float`, `change(figure_id, state, year_a, year_b, period) -> tuple[float, float]`; `generate.Case` dict schema: `{id, survey_id, type, question, expect_values: [float], expect_places: [str] | None, ordered: bool, tolerance: float, expect_unanswerable: bool, keywords: [str]}`; `generate.cases(db, survey_id, per_type: int, seed: int) -> list[dict]`; types exactly: `single_value, place_value, ranking, filter, share, change, rate, count_places, definition, not_answerable`.

- [ ] **Step 1: Write the failing tests** on a hand-made frame with known answers:
  - `test_census_counted_once`: population total equals the distinct-district sum though each district has an HMIS row and a Website row.
  - `test_true_share_not_average`: home-delivery % for the state = `SUM(home)/SUM(total)*100` (9.17 on the 1000/9000, 50/950, 50/950 frame from `tests/test_hmis_pct_formulas.py`), not 6.67.
  - `test_ranking_leaves_flags_out`: a 112% district is absent from `by_place` of a `%` figure.
  - `test_live_state_value_from_state_df`: a live figure's state total equals the `state_df` value, not the district sum.
  - `test_generator_is_repeatable_and_covers_types`: `cases(…, per_type=2, seed=7)` twice → equal; every type present when the survey has the data for it; questions name figures by label, places by canonical name.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** Thresholds for `filter` / `count_places` = the median of the figure's district values (so answers are neither empty nor everything); `change` only when two years exist (fetched or previous-year columns); `not_answerable` asks for a figure label not in the survey or a year it lacks; tolerance 0.5% relative for counts, 0.05 points for rates. `scripts/generate_agent_tests.py --survey 101 5 102 --per-type 10 --seed 1` writes `tests/agent_eval/generated/survey_<id>.yaml`.
- [ ] **Step 4: Run the tests, then generate** for 101, 5, 102. Expected: tests PASS; three YAML files; spot-check that 101's literacy and home-delivery answers are 61.8 (Bihar) and 5.37.
- [ ] **Step 5: Commit** — `git commit -m "feat(agent): per-survey test set with an independent reference"`.

### Task 6: Scoring and the eval runner

**Files:**
- Create: `app/modules/agent/evaluation/check.py`, `scripts/list_agent_questions.py`
- Modify: `scripts/run_agent_eval.py`
- Test: `tests/agent/evaluation/test_check.py`

**Interfaces:**
- Consumes: `generate.Case`, `llm.guard._matches` (numbers with lakh / crore / %).
- Produces: `check.score(case: dict, reply_text: str) -> tuple[bool, list[str]]`; runner flags `--files`, `--types`, `--per-type`, `--out results.json`; report = pass rate per type per survey, failures with Nima's `method` beside the expected value, tokens and cost.

- [ ] **Step 1: Write the failing tests:**
  - `test_number_in_any_wording`: expected 18,016,890 passes for "1,80,16,890", "18,016,890", "1.80 crore"; fails for "1.9 crore".
  - `test_rate_tolerance`: expected 5.37 (tolerance 0.05 points) passes for "5.37%", "5.37 %" and "5.4%"; fails for "6.14%".
  - `test_ordered_places`: expected `["Pune", "Murshidabad", "Thane"]` ordered passes only in that order.
  - `test_unanswerable`: passes when the reply has no figure numbers and says it isn't available; fails when it gives a number.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement `check.py`; extend the runner** to read old `questions.yaml` items unchanged and generated cases; `list_agent_questions.py --survey N --since YYYY-MM-DD` prints recent user questions with Nima's answers and methods, for a person to copy good ones into `tests/agent_eval/real_questions.yaml` (same case schema).
- [ ] **Step 4: Run the tests and a dry run** — `venv/bin/python scripts/run_agent_eval.py --files tests/agent_eval/generated/survey_101.yaml --per-type 1 --dry-run` (prints the cases it would ask, no model call). Expected: 10 cases listed.
- [ ] **Step 5: Full suite** — `venv/bin/python -m pytest -q -m "not browser"`. Expected: all pass.
- [ ] **Step 6: Commit** — `git commit -m "feat(agent): score answers and run the per-survey test set"`.

## After the plan (needs the user)

Real-model runs, each with the user's go-ahead and a working Bedrock key:
`PLATFORM_AGENT_DATA_TOOLS=lookups venv/bin/python scripts/run_agent_eval.py --files tests/agent_eval/generated/*.yaml --out lookups.json`, then the same with `query --out query.json`; compare pass rates per type and survey; switch the default to `query` only if it wins.
