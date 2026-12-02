# Dynamic Dashboard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A backend-owned, data-driven dashboard: `/dashboards/{survey_id}/…` returns ranked findings, cards and only the panels the data supports, each panel as ready-to-draw ECharts 5.6 JSON, with per-survey configuration and AI-suggested figure meaning.

**Architecture:** New module `app/modules/dashboard/` built on the existing `dashboard_report` context (figures catalog, slices, explorer aggregation). A pure pipeline per request: scope values → trust flags → findings → panel rules → chart builders → response. AI runs only in a `dashboard_prepare` background job after merges; stored meaning and configuration live in three new `dash_*` tables.

**Tech Stack:** FastAPI, SQLAlchemy 2, pandas, Alembic, pytest; ECharts 5.6.0 option JSON (no JS on our side); `app/llm` client (gpt-oss on Bedrock) for meaning suggestions.

**Spec:** `docs/superpowers/specs/2026-12-02-dynamic-dashboard-design.html` (read §6–§14 before any task; section numbers below refer to it).

## Global Constraints

- Run everything from `platform/backend/`. Python is `venv/bin/python` (there is no `.venv`). Tests: `venv/bin/python -m pytest <path> -q`.
- Never apply migrations (`alembic upgrade` / `manage.py migrate`). Write the migration file only.
- New tables use the prefix `dash_` (Alembic's `include_object` hides `dashboard_*`). Use the `WebTableBase` id pattern (`app/models/web_base.py`) and a required `partner_id` with default `app.core.partner.default_partner_id` (as in `app/models/workflow.py`).
- No model call during `/view`, `/panel`, `/filters`, `/figures`, `/config`, `export.csv`, maps. Model calls only in `dashboard_prepare`. Never send `response_format`; use `app.llm.jsonreply.json_reply`. Tests inject `FakeLlm` via `app.llm.client.set_client` and never call the real model.
- All aggregation goes through `kpi.explorer.aggregate` (via `dashboard_report` helpers). The dashboard module never sums or averages a figure column itself, except the descriptive statistics in §8 (quantiles, median, MAD, Spearman ρ) computed on per-place values returned by the explorer.
- Every chart `option` is plain JSON: `json.dumps(option, allow_nan=False)` must succeed; no callables; hover text pre-formatted into a data dimension and referenced as `"{@tip}"`; clickable items carry `"filter": {...}`. Missing values are `None`.
- ECharts version string `"5.6.0"` (constant `ECHARTS_VERSION` in `charts/palette.py`).
- Chart panels carry `option` only; only the data-table panel carries `rows` (spec §3.2, decided 2026-12-02).
- Flagged values stay in totals (card/state/India values unchanged); they are excluded from rankings, movers, gaps to parent and findings; a card with flagged inputs carries `{"type": "over_100", "text": "Includes N values above 100%"}`.
- Thresholds are the spec's starting values (§7.1, §8.1, §9); define each once as a module-level constant.
- Commits: feature files only (this repo has unrelated untracked files: `data/`, `.playwright-mcp/`, `scraping_apis_details.txt` — never add them). Message: subject + body, **no Co-Authored-By / Generated-with lines**. Use `git add <explicit paths>`, never `git add -A`.
- Don't modify `app/static/ui/*` (test-portal, test_main only).
- Editing `.py` files restarts the user's `--reload` server; nothing to do about it, just don't start/stop servers.

## Review Focus

1. **A survey with only state-level sources** (`ctx.df is None`, only `dashboard_state` rows): `/filters` and `/view` must work (no district panels, state map/rankings for 5+ states) — test in Task 8.
2. **A filter combination with no data** (state chosen whose values are all missing in the period, or a district of another state): 422 with a clear message, never a 500 or an empty 200 — test in Task 2 and Task 8.
3. **Figures with ids that change** (Website table renamed → new `web_…` column id): stored overrides keyed by stable key must still apply — test in Task 3.
4. **NaN/inf from pandas reaching JSON** (empty groups, division by zero in ρ or IQR = 0): response must serialise with `allow_nan=False` — test in Task 5 and Task 7.
5. **Very large scopes** (600+ districts at India level): district-level panels must respect caps (heatmap ≤ 40 places, ranking top/bottom 10 when > 25) and stay under the explorer's `MAX_GROUPS` — test in Task 6.

---

## File map

| File | Responsibility |
|---|---|
| `app/modules/dashboard_report/summary.py` (modify) | Extract `scope_values()` from `build()`; `build()` calls it. |
| `app/modules/dashboard/__init__.py` | Module docstring. |
| `app/modules/dashboard/scope.py` | `Filters`, `Scope` dataclasses; resolve filters against a context. |
| `app/modules/dashboard/context.py` | LRU cache around `dashboard_report.service.load_context`. |
| `app/modules/dashboard/filters.py` | Filter options with counts. |
| `app/modules/dashboard/meaning.py` | Resolve label/direction/theme/kind/base with precedence; stable figure keys. |
| `app/modules/dashboard/trust.py` | Trust flags per figure and place. |
| `app/modules/dashboard/stats.py` | Quantiles, IQR, MAD z, Spearman ρ, histogram bins (NaN-safe). |
| `app/modules/dashboard/charts/palette.py` | Colours, `ECHARTS_VERSION`, label contrast. |
| `app/modules/dashboard/charts/*.py` | One builder per chart type → ECharts option dict. |
| `app/modules/dashboard/rules.py` | Panel rulebook + never rules → list of `Panel`. |
| `app/modules/dashboard/findings.py` | Detectors, near-duplicates, scoring, sentences. |
| `app/modules/dashboard/cards.py` | Cards with flags. |
| `app/modules/dashboard/config.py` | Per-survey configuration (versioned). |
| `app/modules/dashboard/prepare.py` | `dashboard_prepare` job + AI meaning suggestions. |
| `app/modules/dashboard/service.py` | `view()`, `panel()`, `export_csv()`, `map_geojson()`. |
| `app/modules/dashboard/schemas.py` | Pydantic request models. |
| `app/modules/dashboard/router.py` | Endpoints, prefix `/dashboards`. |
| `app/models/dashboard.py` | `DashFigureMeta`, `DashConfig`, `DashPrepareRun`. |
| `alembic/versions/<rev>_dynamic_dashboard_tables.py` | Hand-written migration, `down_revision = "a7c3e91d4b20"`. |
| `app/constants/indicator_dictionary.py` (modify) | Optional `theme`, `base`, `reported_only`, `steps` per concept. |
| `app/routes/__init__.py`, `app/models/__init__.py`, `app/modules/jobs/service.py`, `app/modules/workflows/etl/steps.py` (modify) | Register router/models; job dispatch; enqueue after merge. |
| `tests/dashboard/helpers.py` | Shared hand-made frames and `context()` builder. |
| `tests/dashboard/test_*.py` | One test file per task. |

---

### Task 1: Extract `scope_values()` (values per place for a scope) from the report summary

**Files:**
- Modify: `app/modules/dashboard_report/summary.py` (the value-computing block of `build`, currently ~lines 129–240)
- Create: `tests/dashboard/__init__.py`, `tests/dashboard/helpers.py`
- Test: `tests/dashboard/test_scope_values.py`; existing `tests/test_dashboard_report.py` must stay green

**Interfaces:**
- Produces (in `dashboard_report/summary.py`):
```python
@dataclass
class ScopeValues:
    level: str                                  # "state" | "district"
    overall: dict[str, float | None]            # figure id -> value for the whole scope
    previous: dict[str, float | None]           # figure id -> previous value (None if no previous)
    places: dict[str, dict[str, float | None]]  # figure id -> {place name: value}
    previous_places: dict[str, dict[str, float | None]]
    parent: dict[str, float | None]             # India value when scope is a state; {} at India
    reporting: dict[str, int]
    prev_mode: dict[str, str | None]            # as today: "columns" | "slice" | "state_year" | None
    place_states: dict[str, str]                # place name -> its state (district level), {} at state level

def scope_values(ctx: Context, current: fr.Slice, place: str | None,
                 figures: list[figs.Figure], level: str | None = None) -> ScopeValues
```
  `level=None` keeps today's behaviour (state places at India, district places inside a state). `level="district"` at India scope groups by `[state, district]`; the place name is `"<district>, <state>"` and `place_states` maps it to its state. State-only figures (`dashboard_state`) fill `places` only at state level.
- `helpers.py` produces `merged_frame() -> pd.DataFrame` with **6 states × 2–3 districts** (real crosswalk ids/names from `app/constants/district_crosswalk.tsv`), Census columns once per district, HMIS `pct_inst_del_hmis` (one district at 112.0 to exercise `over_100`), `pct_anc4_hmis`, `deliveries_hmis` (count), `pct_inst_del_prev_hmis`, two years × two periods (`MonthUpToJune`, `MonthUpToMarch`) for 2018-2019 and 2019-2020; and `context(df=None, state_df=None) -> Context` built like `tests/test_dashboard_report.py::context`. Also `state_frame() -> pd.DataFrame` (a `dashboard_state`-shaped frame: `state_name`, `year`, one `web_…` rate column for 6 states).

- [ ] **Step 1: Write failing tests** in `tests/dashboard/test_scope_values.py`:
  - `test_india_scope_state_places`: `scope_values(ctx, fy_2019, None, [fig("pct_inst_del_hmis")])` → `level == "state"`, `set(places["pct_inst_del_hmis"])` == the 6 state names, `parent == {}`.
  - `test_state_scope_district_places_and_parent`: place = one state → district names only, `parent["pct_inst_del_hmis"]` equals the India `overall` from the India call.
  - `test_district_level_at_india`: `level="district"` → keys like `"Patna, Bihar"`, `place_states["Patna, Bihar"] == "Bihar"`, count = all districts.
  - `test_previous_from_prev_columns`: `prev_mode["pct_inst_del_hmis"] == "columns"` and `previous_places` filled.
  - `test_state_only_figure_from_dashboard_state`: with `state_df=state_frame()` and `df=None`, the web figure's `places` has 6 states.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/dashboard/test_scope_values.py -q` → FAIL (`ImportError: scope_values`).
- [ ] **Step 3: Implement** `ScopeValues` and `scope_values` by moving the existing block out of `build()` (same explorer calls, same prev modes, same `india` rule: parent only when ≥ 2 states report). Make `build()` call `scope_values(ctx, current, place, figures)` and read from it. Keep helper names `_prev_spec`, `_columns_needed`, `_state_figures` as they are.
- [ ] **Step 4: Run** `venv/bin/python -m pytest tests/dashboard/test_scope_values.py tests/test_dashboard_report.py -q` → all PASS.
- [ ] **Step 5: Commit**
```bash
git add app/modules/dashboard_report/summary.py tests/dashboard/__init__.py tests/dashboard/helpers.py tests/dashboard/test_scope_values.py
git commit -m "refactor(dashboard): scope_values() gives per-place values for any scope and level"
```

---

### Task 2: Module skeleton — filters, scope, context cache, `GET /dashboards/{id}/filters`

**Files:**
- Create: `app/modules/dashboard/__init__.py`, `scope.py`, `context.py`, `filters.py`, `schemas.py`, `router.py`, `service.py` (only `filters()` for now)
- Modify: `app/routes/__init__.py` (import + `include_router(dashboard_router)` next to `dashboard_report_router`)
- Test: `tests/dashboard/test_filters.py`

**Interfaces:**
- Consumes: `dashboard_report.service.load_context`, `frame.default_slice/find_slice/slices`, `Context.places()`.
- Produces:
```python
# scope.py
@dataclass(frozen=True)
class Filters:
    period: str | None = None; state: str | None = None; district: str | None = None
    level: str | None = None; theme: str | None = None; indicator: str | None = None
    @classmethod
    def from_dict(cls, d: dict | None) -> "Filters"
    def to_dict(self) -> dict

@dataclass(frozen=True)
class Scope:
    period: fr.Slice; state: str | None; district: str | None
    level: str            # "state" | "district"
    name: str             # "All India" | state | "<district>, <state>"
    sub_level: str        # level of the places shown inside the scope

class FilterError(ValueError): ...
def resolve(ctx: Context, filters: Filters) -> Scope   # raises FilterError (→ 422)

# context.py
def get_context(db: Session, survey_id: int) -> Context   # LRU size 4 keyed by (survey_id, latest merged dataset id or None, config version)
def invalidate(survey_id: int) -> None

# filters.py
def options(ctx: Context, filters: Filters, themes: dict[str, str]) -> dict
```
  `options()` returns `{"periods": [{"key","label","count"}], "states": [{"name","count"}], "districts": [{"name","count"}], "levels": [...], "themes": [{"name","count"}], "indicators": [{"id","label","theme"}], "defaults": Filters.to_dict()}`. `count` = number of places (states: districts with any value; periods: figures with any value). Options with count 0 are omitted. Default state: All India, unless **all** rows (district rows and `state_df` rows) are in one state (spec §11). Default level: `state` at India, `district` inside a state.
- Router: `router = APIRouter(prefix="/dashboards", tags=["dashboards"])`; `GET /{survey_id}/filters` takes the filters as query params (`period`, `state`, `district`, `level`, `theme`, `indicator`); 404 when `load_context` raises `SummaryError`.

- [ ] **Step 1: Failing tests** (`tests/dashboard/test_filters.py`, use `helpers.context()` directly for unit tests; API test uses `tests.web_warehouse.helpers.new_survey` + `tests.web_warehouse.test_merge.merged` like `tests/test_dashboard_report.py::test_endpoints_options_summary_and_report_job`):
  - `test_defaults_all_india_state_level`, `test_one_state_survey_defaults_to_that_state` (frame filtered to one state, empty `state_df`), `test_mixed_survey_stays_all_india` (one-state district frame + 6-state `state_frame()`), `test_districts_listed_only_for_chosen_state_with_counts`, `test_resolve_unknown_state_or_district_of_other_state_raises_filter_error`, `test_unknown_period_raises`, `test_api_filters_200_and_404_for_unmerged_survey`.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/dashboard/test_filters.py -q` → FAIL.
- [ ] **Step 3: Implement** the files above. `service.filters(db, survey_id, filters)` = `filters.options(get_context(...), filters, themes={})` (themes filled in Task 3).
- [ ] **Step 4: Run** the test file → PASS; also `venv/bin/python -m pytest tests/test_dashboard_report.py -q` → PASS.
- [ ] **Step 5: Commit** (`git add` the new files, `app/routes/__init__.py`, the test) — `feat(dashboard): /dashboards module with data-driven filter options`.

---

### Task 3: Figure meaning, dictionary fields, tables and migration

**Files:**
- Modify: `app/constants/indicator_dictionary.py` (add optional fields to the concept dataclass and seed values), `app/models/__init__.py`
- Create: `app/models/dashboard.py`, `alembic/versions/c91d2e7a5f30_dynamic_dashboard_tables.py`, `app/modules/dashboard/meaning.py`
- Test: `tests/dashboard/test_meaning.py`, extend `tests/test_indicator_dictionary.py` with one test for the new fields

**Interfaces:**
- Dictionary: concept gains `theme: str | None = None`, `base: str | None = None` (concept id or figure/column id of the count the rate is a share of), `reported_only: bool = False`, `reference: dict | None = None`, `steps: tuple[str, ...] = ()`. Seed: themes for the 28 KPIs from `dashboard_kpis.KPIS[...]["domain"]`; `base` for KPI-10/KPI-11 → `KPI-26`, KPI-12/13 → `anc_reg_hmis` where present; `reported_only=True` for KPI-21, KPI-22, KPI-27, KPI-28 (and their HMIS columns); one `steps` path over existing figure ids only: `("anc_reg_hmis", "anc_4plus_hmis", "KPI-26")`.
- Models (`app/models/dashboard.py`), all with `WebTableBase` columns + `partner_id`:
  - `DashFigureMeta` (`dash_figure_meta`): `survey_id` int indexed, `figure_key` str(200), `fingerprint` str(64), `label`/`label_how`, `direction`/`direction_how`, `theme`/`theme_how`, `kind`/`kind_how` (all nullable str), `step_order` JSON nullable; unique (`survey_id`, `figure_key`).
  - `DashConfig` (`dash_config`): `survey_id` unique, `version` int default 1, `config` JSON default `{}`, `updated_by` str nullable.
  - `DashPrepareRun` (`dash_prepare_runs`): `survey_id`, `job_id` str nullable, `merged_dataset_id` int nullable, `status` str, `profile` JSON nullable, `figures` int default 0, `ai_calls` int default 0, `error` text nullable.
- Migration: hand-written (do not autogenerate), `revision = "c91d2e7a5f30"`, `down_revision = "a7c3e91d4b20"`, creates the three tables with their indexes/uniques; `downgrade` drops them.
- `meaning.py`:
```python
HOW = ("person", "dictionary", "assistant", "default")   # precedence, highest first
@dataclass
class Meaning:
    figure_id: str; key: str; label: str; direction: str; theme: str | None; kind: str
    base: str | None; reported_only: bool; reference: dict | None; steps: tuple[str, ...]
    how: dict[str, str]          # field -> where it came from
def stable_key(figure: Figure, web_tables: dict[str, str]) -> str
    # web figure -> "web:<web table external_id>:<field>"; derived rate -> "rate:<formula>:<external_id>"; else figure.id
def resolve(figures: list[Figure], stored: dict[str, dict], web_tables: dict[str, str]) -> dict[str, Meaning]
    # stored: figure_key -> {label,label_how,direction,...} from dash_figure_meta
def load(db: Session, survey_id: int, figures: list[Figure]) -> dict[str, Meaning]
    # reads dash_figure_meta + web_tables mapping; if the table is missing (migration not applied), logs a warning once and uses dictionary/defaults only
def themes(meanings: dict[str, Meaning]) -> dict[str, str]   # figure id -> theme (fallback: source table name for Website, group for others)
```
  Precedence per field: person > dictionary > assistant > figure's own value (`Figure.direction`, `Figure.kind`, `Figure.label`) as `default`.

- [ ] **Step 1: Failing tests** (`tests/dashboard/test_meaning.py`): `test_dictionary_beats_assistant_and_person_beats_dictionary`, `test_unknown_figure_defaults_neutral_with_how_default`, `test_stable_key_for_web_figure_survives_rename` (two different column ids from the same table external id/field resolve to the same key and pick up the same stored override), `test_base_and_reported_only_from_dictionary` (KPI-10 base `KPI-26`, KPI-21 reported_only), `test_load_without_tables_falls_back` (monkeypatch the query to raise `sqlalchemy.exc.ProgrammingError` → dictionary values, no exception).
  - In `tests/test_indicator_dictionary.py`: `test_new_optional_fields_default_empty_and_seeded`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** dictionary fields, models (+ import in `app/models/__init__.py` so test DB creates them), migration file, `meaning.py`. Wire `themes` into `service.filters` (Task 2's `themes={}` becomes `meaning.themes(meaning.load(...))`).
- [ ] **Step 4: Run** `venv/bin/python -m pytest tests/dashboard tests/test_indicator_dictionary.py tests/test_dashboard_report.py -q` → PASS.
- [ ] **Step 5: Commit** — `feat(dashboard): figure meaning with precedence, dictionary fields, dash_* tables (migration not applied)`.

---

### Task 4: Statistics helpers and trust flags

**Files:**
- Create: `app/modules/dashboard/stats.py`, `app/modules/dashboard/trust.py`
- Test: `tests/dashboard/test_stats_trust.py`

**Interfaces:**
```python
# stats.py — all ignore None/NaN; return None when undefined (n too small, zero spread)
def clean(values: dict[str, float | None]) -> dict[str, float]
def quantiles(xs: list[float]) -> tuple[float, float, float] | None      # q1, median, q3 (inclusive method)
def mad_z(xs: dict[str, float]) -> dict[str, float]                       # robust z = 0.6745*(x-median)/MAD; {} if MAD == 0
def spearman(a: dict[str, float], b: dict[str, float]) -> tuple[float | None, int]   # (rho, n shared places)
def five_number(xs: list[float]) -> list[float] | None                    # min, q1, median, q3, max
def bins(xs: list[float]) -> list[tuple[float, float, int]]               # edges of 10 below 70, then 5 up to 100 for % data; else 8 equal bins

# trust.py
@dataclass(frozen=True)
class Flag:
    type: str; text: str; places: tuple[str, ...] = ()
def place_flags(meaning: Meaning, unit: str, places: dict[str, float | None]) -> dict[str, list[str]]
    # place -> ["over_100" | "negative" | "outlier"]; over_100 only for unit "%" ; outlier = |mad_z| >= 3.5
def figure_flags(meaning, figure, values: ScopeValues, scope: Scope, unmatched: list[dict]) -> list[Flag]
    # over_100 ("Includes N values above 100%"), negative, low_coverage (< 50% of scope places have a value),
    # reported_only (text from reference if present else "Reported by facilities only."), no_period (figure.undated or period_type == "running_total" with no previous)
def rankable(values: dict[str, float | None], flags: dict[str, list[str]]) -> dict[str, float]
    # drops None, over_100, negative (outliers kept)
```
- Constants: `OVER = 100.0`, `OUTLIER_Z = 3.5`, `LOW_COVERAGE = 0.5`.

- [ ] **Step 1: Failing tests**: `test_spearman_known_value` (perfectly monotone → 1.0; n), `test_spearman_too_few_or_constant_returns_none`, `test_mad_zero_spread_gives_empty`, `test_bins_percent_edges`, `test_over_100_flag_counts_and_rankable_excludes`, `test_low_coverage_flag`, `test_reported_only_text_with_and_without_reference`, `test_no_nan_anywhere` (inputs with `float("nan")` → outputs pass `json.dumps(..., allow_nan=False)`).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement** (pure Python/`statistics`; no pandas needed). **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — `feat(dashboard): descriptive statistics and trust flags`.

---

### Task 5: Chart builders (ECharts option JSON)

**Files:**
- Create: `app/modules/dashboard/charts/__init__.py`, `palette.py`, `bars.py`, `map.py`, `heatmap.py`, `treemap.py`, `scatter.py`, `boxplot.py`, `funnel.py`, `line.py`, `histogram.py`
- Test: `tests/dashboard/test_charts.py`

**Interfaces:** each builder returns an ECharts option `dict`; inputs are already-computed, already-formatted values (builders do no aggregation). Item shape for clickable data: `{"name": …, "value": …, "filter": {...}, "tip": "…"}` or value arrays with a `tip` dimension.
```python
# palette.py
ECHARTS_VERSION = "5.6.0"
SEQUENTIAL = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
DIVERGING = ["#c42a2b", "#f19b9b", "#efefef", "#84b9f3", "#1757ac"]
GOOD, BAD, NEUTRAL, ACCENT, ACCENT_LIGHT = "#0aac23", "#dc3c3d", "#9c9c9c", "#257de0", "#84b9f3"
def label_on(fill: str) -> str            # "#ffffff" on dark fills, "#191919" on light (relative luminance < 0.4 → white)

# bars.py
def ranked_bars(items: list[dict], unit: str, reference: tuple[str, float] | None, highlight: str | None = None) -> dict
    # items: {name, value, text, tip, filter, flagged}; sorted ascending by caller; reference = ("India", 93.8) → dashed markLine
def diverging_bars(items: list[dict], unit_text: str) -> dict        # items: {name, value, text, tip, filter, verdict} verdict→GOOD/BAD/NEUTRAL
def grouped_bars(categories: list[str], series: list[dict]) -> dict  # current vs previous; series: {name, values}
def breakdown_bars(items: list[dict], unit: str, stacked: bool) -> dict
def dot_plot(items: list[dict], unit: str, reference: tuple[str, float] | None) -> dict   # alternative to ranked_bars
# map.py
def choropleth(map_name: str, items: list[dict], low: float, high: float, low_text: str, high_text: str) -> dict
# heatmap.py
def place_indicator_heatmap(places: list[str], indicators: list[dict], cells: list[dict]) -> dict
    # cells: {x, y, score 0-100, text, tip, filter, flagged}; piecewise 5 bands on score; flagged → BAD border
def relationship_heatmap(labels: list[str], cells: list[tuple[int, int, float]]) -> dict   # rho; DIVERGING −1..1
def place_period_heatmap(places: list[str], periods: list[str], cells: list[dict]) -> dict
# treemap.py
def treemap(nodes: list[dict]) -> dict        # nodes: {name, value, filter, children:[...]}; leafDepth 1; zoomToNode
# scatter.py
def scatter(points: list[dict], x_name: str, y_name: str, medians: tuple[float, float] | None) -> dict   # points: {name, x, y, size|None, tip, filter, label: bool}
# boxplot.py
def boxplot(rows: list[tuple[str, list[float]]]) -> dict   # (state, five numbers); filter {"state": name}
# funnel.py
def funnel(steps: list[dict]) -> dict          # steps: {name (pre-formatted incl. value and %), value}; caller guarantees non-increasing
# line.py
def trend(categories: list[str], series: list[dict], unit: str, note: str | None) -> dict   # series: {name, values, filter_by_index}
def bump(periods: list[str], series: list[dict]) -> dict   # rank lines, inverse y
# histogram.py
def histogram(bins: list[tuple[float, float, int]], unit: str, level_word: str) -> dict
```
  Copy the visual decisions proven in the demo (see `docs/superpowers/specs/…design.html` §13.6): text/axis colours never set (theme owns them); label colours inside filled cells set per item via `label_on`; `grid` margins wide enough for place names (left 150 for horizontal bars).

- [ ] **Step 1: Failing tests** (`tests/dashboard/test_charts.py`): one test per builder asserting (a) `json.dumps(opt, allow_nan=False)` works, (b) no value in the tree is callable, (c) clickable items carry `filter`, (d) one specific property: `ranked_bars` has a `markLine` at the reference value; `diverging_bars` colours (+ → GOOD, − → BAD, neutral verdict → NEUTRAL); `choropleth` series `map == map_name`; heatmap flagged cell has `itemStyle.borderColor == BAD`; `label_on("#0e3d7e") == "#ffffff"` and `label_on("#cce3fd") == "#191919"`; `funnel` keeps given order (`"sort": "none"`).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — `feat(dashboard): ECharts option builders (plain JSON, click filters, theme-neutral text)`.

---

### Task 6: Panel rules (Explore section)

**Files:**
- Create: `app/modules/dashboard/rules.py`
- Test: `tests/dashboard/test_rules.py`

**Interfaces:**
```python
@dataclass
class Panel:
    key: str            # "explore.<type>" (stable across filters; used by config)
    type: str           # rulebook name: trend | ytd_trend | current_vs_previous | map | ranking | share | movers |
                        # distribution | spread | place_period | rank_over_time | place_indicator |
                        # relationship | cross_section | breakdown | funnel | table
    section: str        # "explore" | "act" | "finding"
    title: str; why: str; figures: list[str]
    size: str           # "half" | "full" | "tall"
    height: int
    option: dict | None = None
    rows: list[dict] | None = None        # only type == "table"
    alternatives: list[str] = field(default_factory=list)
    interactions: dict = field(default_factory=dict)
    flags: list[dict] = field(default_factory=list)
    maps: list[str] = field(default_factory=list)
    def public(self) -> dict          # drops None option/rows

@dataclass
class Inputs:            # everything the rules need for one indicator in one scope
    ctx: Context; scope: Scope; figure: Figure; meaning: Meaning
    values: ScopeValues                 # for this figure (+ base figure if any)
    trend: list[tuple[fr.Slice, float | None]]   # values per slice (distinct periods or ytd windows)
    ytd_windows: list[tuple[str, list[tuple[str, float | None]]]]   # per year: [(window label, value)]
    district_values: ScopeValues | None # level="district" values when scope is India and district data exists
    place_flags: dict[str, list[str]]; figure_flags: list[Flag]

def explore_panels(inp: Inputs, chart_overrides: dict[str, str]) -> list[Panel]
```
- Rules and thresholds exactly as spec §7.1/§7.2 (constants at module top: `MIN_PLACES = 5`, `MIN_DIST = 15`, `MIN_SHARED = 10`, `RHO_CROSS = 0.4`, `RANK_TRIM = 25`, `HEAT_PLACES = 40`, `HEAT_INDICATORS = 12`, `MAP_MIN_SHARE = 0.5`, `BUMP_MAX = 20`). Order = §7.1 table order. Map names: India scope `"in-states"`; state scope `"in-<state_id>-districts"` (state id via `district_crosswalk.lookup_state`). Map only when `geo.outline(place)` knows the scope and the never rules pass. Counts: ranking + treemap (share); map only if `meaning.base` gives a per-1,000 view — **out of scope for now: counts never get a map** (document in `why`). `chart_overrides` = `{panel key: chosen alternative}` from config; unknown alternative ignored.
- `why` strings are short rule statements, e.g. `"Rate, 6 states with values, outlines available → shaded map"`.

- [ ] **Step 1: Failing tests** (`tests/dashboard/test_rules.py`, building `Inputs` from `helpers.context()`):
  - `test_rate_india_scope_gets_map_ranking_movers_table` (types in that order, each option JSON-safe).
  - `test_one_period_no_trend_no_movers` (single-slice frame).
  - `test_ytd_windows_give_ytd_trend_not_rank_over_time`.
  - `test_count_gets_ranking_and_treemap_never_map`.
  - `test_over_100_place_not_in_ranking_or_movers_but_in_table` (table `rows` include it with `flags`).
  - `test_state_scope_map_is_district_map_name`.
  - `test_fewer_than_5_places_no_map_no_ranking`.
  - `test_ranking_trims_to_top_and_bottom_10_over_25_places` and `test_place_indicator_heatmap_capped_at_40_places` (synthetic 60-place `ScopeValues`).
  - `test_chart_override_switches_ranking_to_dot_plot_and_unknown_ignored`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — `feat(dashboard): panel rulebook with never rules for the Explore section`.

---

### Task 7: Findings — detectors, near-duplicates, scoring, sentences; "where to act"

**Files:**
- Create: `app/modules/dashboard/findings.py`
- Test: `tests/dashboard/test_findings.py`

**Interfaces:**
```python
@dataclass
class Finding:
    key: str; type: str; sentence: str
    numbers: list[dict]            # {"text", "value", "of"}
    score: float; parts: dict      # {"size","reach","reliability"}
    figures: list[str]; filters: dict
    panel: Panel                   # section="finding", small proof chart from Task 5 builders
    def public(self) -> dict

@dataclass
class Candidate:                   # one figure's data for detection in this scope
    figure: Figure; meaning: Meaning; values: ScopeValues
    rankable: dict[str, float]; base_places: dict[str, float] | None   # base count per place if meaning.base
    flags: list[Flag]

def detect(cands: list[Candidate], scope: Scope, dismissed: set[str]) -> list[Finding]   # all types, unranked
def rank(findings: list[Finding], top: int = 5) -> list[Finding]   # ≤2 per figure, ≤2 per type, tie order per spec §8.3
def near_duplicate(a: Candidate, b: Candidate, rho: float | None) -> bool
def act_panels(cands: list[Candidate], scope: Scope) -> list[Panel]   # "Behind on many" heatmap + "people affected" bars
```
- Types and tests exactly as spec §8.1 (constants: `IQR_K = 1.5`, `Z_STANDOUT = 2.0`, `MIN_STANDOUT_PLACES = 8`, `GAP_PTS = 5.0`, `GAP_REL = 0.10`, `CHANGE_PTS = 1.0`, `CHANGE_REL = 0.05`, `WORSENED_SHARE = 0.30`, `TOP3_SHARE = 0.40`, `TOP20_SHARE = 0.50`, `RHO_TOGETHER = 0.5`, `DUP_RHO = 0.95`, `BOTTOM_FIFTH = 0.2`, `MANY = 3`, `WARN_SHARE = 0.10`). Detectors read `cand.rankable` (flagged values excluded), never `values.places` directly, except "data warning" and "concentration" (counts; flagged negatives still excluded).
- Score per §8.3; `reliability *= 0.5` when fewer than 10 places. Tie order: `stands_out, change, behind_on_many, people_affected, gap, concentration, moves_together, turning_point, data_warning`.
- Sentences: fixed templates (§8.1) formatted with `dashboard_report.fmt.value` / `fmt.change`; every number written into `sentence` is appended to `numbers`. Finding `key` = `"<type>:<figure ids joined by +>:<scope name>"`; `dismissed` holds `"<type>:<figure ids>"` (scope-free).

- [ ] **Step 1: Failing tests**: one per type with a hand-made `Candidate` (`test_stands_out_lowest_place`, `test_no_stands_out_under_8_places`, `test_gap_to_parent_threshold`, `test_change_biggest_up_and_down`, `test_most_places_worsened`, `test_turning_point_needs_4_distinct_periods`, `test_concentration_top3`, `test_moves_together_and_near_duplicate_excluded` (identical numerator → excluded; ρ 0.97 same theme → excluded), `test_behind_on_many`, `test_people_affected_needs_base`, `test_data_warning_only_over_10_percent`), plus `test_rank_caps_per_figure_and_type`, `test_dismissed_left_out`, `test_flagged_value_never_named_in_a_finding` (a 112% place must not be the "best"), `test_every_number_in_sentence_is_listed` (use `app.llm.guard.unsupported_numbers(sentence, [n["value"] for n in numbers]) == []`), `test_deterministic_order`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** — `feat(dashboard): findings — detectors, near-duplicates, ranking, fixed sentences`.

---

### Task 8: `view()` and endpoints — cards, notes, `/view`, `/panel`, `/figures`, `export.csv`, maps

**Files:**
- Create: `app/modules/dashboard/cards.py`
- Modify: `app/modules/dashboard/service.py`, `router.py`, `schemas.py`
- Test: `tests/dashboard/test_view.py`, `tests/dashboard/test_api.py`

**Interfaces:**
```python
# cards.py
def build_cards(ctx, scope, figures: list[Figure], meanings, values: ScopeValues, flags: dict[str, list[Flag]]) -> list[dict]
    # reuse summary._change/_verdict/fmt; fields as spec §14.2 cards[] + "flags"
# service.py
def view(db: Session, survey_id: int, filters: Filters, sections: list[str] | None = None) -> dict   # spec §14.2 shape
def panel(db: Session, survey_id: int, key: str, filters: Filters, chart: str | None) -> dict
def figures(db: Session, survey_id: int) -> list[dict]      # id, label, theme, direction, kind, how{}, key
def export_csv(db: Session, survey_id: int, filters: Filters) -> bytes   # table panel rows, UTF-8 with BOM
def map_geojson(name: str) -> dict                          # "in-states" | "in-<state_id>-districts" from geo.outline; y negated; feature name = place name
```
- `view` pipeline: `get_context` → `meaning.load` → `config.load` (Task 9; until then `{}`) → `scope.resolve` → candidates (cards + indicator + up to 40 figures by coverage, dictionary matches first) via `scope_values` → trust flags → `findings.detect/rank` → `act_panels` → `rules.explore_panels` for `filters.indicator or headline` → notes (`trust` flags with places, `web_warehouse.unmatched.unmatched_places` for the scope, sources, merged date) → `meta` (`prepared` = latest `DashPrepareRun` succeeded for the current merged dataset; `meaning_pending` = figure ids whose direction is `default`; `config_version`; `generated_at` IST; `echarts`; `maps` = union of panel maps). Response passes `json.dumps(..., allow_nan=False)`.
- Router (all 404 on `SummaryError`, 422 on `FilterError`/`ExplorerError`/unknown panel or chart):
  - `POST /{survey_id}/view` body `ViewRequest{filters: dict = {}, sections: list[str] | None}`
  - `POST /{survey_id}/panel` body `PanelRequest{key: str, filters: dict = {}, chart: str | None}`
  - `GET /{survey_id}/figures`
  - `GET /{survey_id}/export.csv` (query filters) → `text/csv; charset=utf-8`, filename `dashboard_<survey_id>.csv`
  - `GET /maps/{name}.geojson` → `Cache-Control: public, max-age=86400` + ETag. **Declare this route before `/{survey_id}/…` routes.**
  - Docstrings/`summary=` texts in the style of `dashboard_report/router.py`.

- [ ] **Step 1: Failing tests**:
  - `test_view.py`: `test_view_shape_and_json_safe`, `test_flagged_card_value_unchanged_but_flagged` (card value equals `scope_values` overall; flags contain over_100), `test_state_filter_switches_map_to_districts`, `test_state_only_survey_works` (df None + `state_frame()`), `test_no_model_call_during_view` (`set_client(FakeLlm)` whose `chat` raises), `test_same_input_same_output` (ignore `meta.generated_at`), `test_meta_maps_lists_needed_maps`.
  - `test_api.py` (real merged survey via `tests.web_warehouse` helpers like `tests/test_dashboard_report.py::test_endpoints_options_summary_and_report_job`): `test_view_200`, `test_view_404_unmerged`, `test_view_422_bad_state`, `test_panel_chart_switch`, `test_export_csv_has_bom`, `test_map_geojson_in_states_has_features_and_cache_header`, `test_figures_lists_how`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** `venv/bin/python -m pytest tests/dashboard -q` → PASS.
- [ ] **Step 5: Commit** — `feat(dashboard): /view, /panel, /figures, CSV export and map outlines`.

---

### Task 9: Per-survey configuration

**Files:**
- Create: `app/modules/dashboard/config.py`
- Modify: `service.py` (apply config), `router.py`, `schemas.py`
- Test: `tests/dashboard/test_config.py`

**Interfaces:**
```python
@dataclass
class Config:
    version: int; hidden_figures: set[str]; headline: str | None; cards: list[str]
    panels: dict[str, dict]          # panel key -> {"hidden": bool, "pinned": bool, "chart": str | None}
    dismissed: set[str]              # "<type>:<figure keys>"
def load(db, survey_id: int) -> Config            # default Config(version=0, …) when no row or table missing
def save(db, survey_id: int, patch: dict, based_on_version: int, updated_by: str | None) -> Config
    # 409 (ConfigConflict) when based_on_version != current; figure overrides in patch["figures"] write DashFigureMeta rows with *_how="person"; bumps version; context.invalidate(survey_id)
class ConfigConflict(Exception): ...
```
- Patch shape: `{"based_on_version": 3, "updated_by": "user-17", "figures": {"<figure id>": {"label": "...", "direction": "down", "theme": "...", "hidden": true}}, "panels": {"explore.map": {"hidden": true}}, "findings": {"moves_together:a+b": {"dismissed": true}}, "headline": "KPI-10", "cards": [...]}`. Figure ids in the patch are translated to stable keys (`meaning.stable_key`). Cards ≤ 8 (422 above). Direction ∈ up|down|neutral (422 otherwise).
- Endpoints: `GET /{survey_id}/config`, `PATCH /{survey_id}/config` (409 body `{"detail": "...", "version": current}`).
- `view` applies: hidden figures removed everywhere; headline/cards; pinned panels first in their section; hidden panels dropped; `panels[key].chart` passed as `chart_overrides`; dismissed findings.

- [ ] **Step 1: Failing tests**: `test_default_config_version_0`, `test_patch_bumps_version_and_stale_patch_409`, `test_person_direction_flips_verdict_and_survives_reprepare_rows` (write an `assistant` row, then person override; resolve → person), `test_hidden_panel_and_pinned_order_in_view`, `test_bad_direction_or_too_many_cards_422`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** `tests/dashboard` → PASS.
- [ ] **Step 5: Commit** — `feat(dashboard): per-survey configuration with version checks`.

---

### Task 10: `dashboard_prepare` job with AI meaning suggestions

**Files:**
- Create: `app/modules/dashboard/prepare.py`
- Modify: `app/modules/jobs/service.py` (dispatch `dashboard_prepare` in `_run`; enqueue it at the end of a successful `_run_merge_job`, both branches), `app/modules/workflows/etl/steps.py` (enqueue after a successful merge step), `router.py` (`POST /{survey_id}/prepare` → 202 `{"job_id"}`)
- Test: `tests/dashboard/test_prepare.py`

**Interfaces:**
```python
JOB_TYPE = "dashboard_prepare"
PURPOSE = "dashboard_meaning"
MAX_PER_CALL = 60
class FigureGuess(BaseModel):
    id: str; direction: Literal["up", "down", "neutral"] | None = None
    theme: str | None = Field(default=None, max_length=40)
    label: str | None = Field(default=None, max_length=60)
    kind: Literal["count", "rate", "running_total"] | None = None
class Guesses(BaseModel):
    figures: list[FigureGuess]
    steps: list[list[str]] = []        # candidate funnel orders (figure ids)
def fingerprint(figure: Figure, table_name: str | None) -> str     # sha1 of id|label|unit|table
def gaps(meanings: dict[str, Meaning]) -> list[str]               # figure ids with any field whose how == "default"
def suggest(figures: list[Figure], headings: list[str]) -> Guesses | None   # one json_reply call per ≤60 figures; None on any error/no key
def run(db: Session, survey_id: int, job_id: str | None = None) -> dict
    # load context → meanings → gaps → skip figures whose stored fingerprint matches (no new call) → suggest → write DashFigureMeta rows with *_how="assistant" only where how is not "person"/"dictionary" → DashPrepareRun row → context.invalidate → returns {"figures","from_dictionary","from_assistant","pending","ai_calls"}
```
- Prompt: system text says it only classifies names, never produces numbers; user text lists `id | name | unit | source table` lines and the page headings for Website tables (`webinfo` / stored `web_tables` labels when available). No values sent. Drop guesses whose `id` isn't in the request.
- Enqueue helper in `jobs/service.py`: `enqueue("dashboard_prepare", {"survey_id": …})` inside a `try/except` that logs and never fails the merge job. Superseding: if a queued (not running) `dashboard_prepare` for the same survey exists, don't enqueue another.

- [ ] **Step 1: Failing tests**: `test_prepare_writes_assistant_guesses_with_fake_llm` (`FakeLlm` returns JSON for two figures → rows with `direction_how == "assistant"`), `test_person_and_dictionary_never_overwritten`, `test_no_key_or_error_leaves_neutral_and_run_succeeds` (client raises → `pending` count > 0, run status `succeeded`), `test_invalid_guess_values_dropped` (direction "better" → ignored by validation; unknown id ignored), `test_same_fingerprint_no_second_call` (call count 1 across two runs), `test_merge_job_enqueues_prepare` (run a merge job through `jobs.service` in the test DB as existing merge tests do, then assert a `Job` with `job_type == "dashboard_prepare"` exists), `test_prepare_endpoint_202`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** `venv/bin/python -m pytest tests/dashboard tests/workflows -q` → PASS.
- [ ] **Step 5: Commit** — `feat(dashboard): dashboard_prepare job — AI meaning suggestions after each merge`.

---

### Task 11: Docs and full-suite check

**Files:**
- Modify: `CLAUDE.md` (new "### Dynamic dashboard (`modules/dashboard/`)" section under Backend architecture: endpoints, pipeline, no-model-at-view rule, `dash_` tables + migration file name, ECharts-only contract, flagged-values rule), `docs/frontend-guide.md` (short section pointing Laravel to spec §15 and the endpoint list)
- Test: whole suite

- [ ] **Step 1: Run** `venv/bin/python -m pytest -q -p no:cacheprovider` → all PASS (compare against the baseline run before Task 1; any failure that also failed in the baseline is reported, not fixed).
- [ ] **Step 2: Performance smoke** (not a committed test): with the local DB, `PYTHONPATH=. venv/bin/python -c "…service.view(SessionLocal(), 101, Filters())…"` timed twice; report first/warm durations vs targets (≤ 6 s first, ≤ 2 s warm). Read-only; the `dash_*` tables may be missing locally (migration not applied) → meaning falls back, which is expected.
- [ ] **Step 3: Write the docs.**
- [ ] **Step 4: Commit** — `docs(dashboard): CLAUDE.md and frontend guide for the dynamic dashboard`.
- [ ] **Step 5: Report** to the user: migration file `alembic/versions/c91d2e7a5f30_dynamic_dashboard_tables.py` and the command `alembic upgrade head` (they apply it), the commit list (`git log --oneline c4e35cf..HEAD`), and the cherry-pick note (feature commits depend on base commit `95b8589`).
