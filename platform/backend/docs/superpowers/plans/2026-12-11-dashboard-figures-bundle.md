# Merged tables stop growing (figures bundle) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `dashboard_master` and `dashboard_state` get a fixed shape (address columns + one `figures` JSON column). Merge never runs `ALTER TABLE` again, and every reader gets the same figures as before.

**Architecture:** A new module `app/modules/merging/store.py` owns both tables. It packs a frame into rows on write and unpacks rows into one column per figure on read. The three shared doors (`persist_dataframe`, `load_dataframe`/`load_page`, `warehouse_rows.read_rows`) and the two direct readers (`survey._read_dashboard`, `state_dashboard.load`) hand these two tables to the store, so none of their callers change. Existing data is moved by the migration itself: `alembic upgrade head` copies every survey into the new shape, checks each one, and only then drops the old tables, all in one transaction. Nothing else has to be run on a server.

**Tech Stack:** Python 3.10, SQLAlchemy 2.0.35 Core, pandas, Postgres JSONB (SQLite JSON in tests), Alembic, pytest.

**Spec:** `docs/superpowers/specs/2026-12-11-dashboard-figures-bundle-design.md`

## Global Constraints

- Never apply the migration (no `alembic upgrade` / `downgrade`) on any database, the local one included. The user does it. Tests that build their own throwaway database are fine.
- Commits: no `Co-Authored-By` or "Generated with" lines. Do not push.
- Work on `test_main`, as recent features did. No commit may touch `app/static/ui/` (the test portal stays on `test_main` and feature commits get cherry-picked).
- No git worktrees.
- Every `.py` edit restarts the user's `--reload` server and fails any job it is running. From Task 3 on, that server (still on the old tables) refuses to read merged data with the shape message until the user applies the migration. Tell the user this before starting Task 3.
- Tests: `venv/bin/python -m pytest` (the venv is `venv/`, not `.venv/`). The whole suite runs on SQLite, so the store must work there too.
- Figure names stay exactly as today: frames pass through `dataset_crud.safe_column_names` before packing (63-byte cut, `_1` suffixes).
- No number on the Dashboard, in a report, KPI, Nima answer or Auto refresh snapshot may change (spec §4).

**Corrections to the spec, decided here (Task 1 edits the spec to match):**

| Spec said | Plan does | Why |
|---|---|---|
| `_ingested_at` TEXT | `DateTime` (TIMESTAMP) | Today's column is TIMESTAMP, and `persist_dataframe` stamps a datetime. |
| `_dataset_id` VARCHAR(16) | `Text` | Today's column is TEXT. |
| Figures "in the order they were written" | Figures ordered by `store.figure_order`: `*_census`, then `*_hmis`, then `web_*`, then the rest, each group by name | JSONB does not keep key order. This group order matches what a merge writes today. |
| (silent) | A datetime figure (`ingested_at_hmis`) reads back as ISO text | JSON has no datetime type. Nothing reads that figure as a date. |
| (silent) | A filter value that is a number also matches its float spelling (`5` matches stored `5.0`) | Today `population_census = '5'` matched 5.0. |

## Review Focus

1. **Production's `unique_id` is text** (`"101.0"`; see `tests/agent/query/test_view.py::test_district_ids_stored_as_text`). The migration must turn it into a number, and must stop (changing nothing) on a survey with a non-number rather than writing an empty value. Tested in Task 5.
2. **A reader needs a column the survey doesn't have** (spec §9). Today other surveys' empty columns came along, so `df["persons_aged_0_to_6_census"]` worked by accident. Task 4 pads the frame with every Census/HMIS name the code mentions and compares answers.
3. **Odd figure names in filters and sorting**: quotes, `%`, Devanagari `web_t…` names, a 63-byte name. They must reach SQL only as bound values, never pasted into the SQL text. Tested in Task 2.
4. **Number filters from a query string**: `?population_census=5` against a stored `5.0`, and `?unique_id=1028` against the DOUBLE column. Tested in Task 2.
5. **New code started before the migration is applied**: every door (read, write, page) must refuse with the shape message, and a refused write must leave the survey's old rows (the delete is in the same transaction). Tested in Task 1 (store) and Task 3 (merge).

---

### Task 1: The store: table shapes, write, read, shape check, parity

**Files:**
- Create: `app/modules/merging/store.py`
- Create: `tests/merging/__init__.py`, `tests/merging/test_store.py`
- Modify: `docs/superpowers/specs/2026-12-11-dashboard-figures-bundle-design.md` (§6, §7: apply the corrections table above)

**Interfaces:**
- Produces (all in `app/modules/merging/store.py`):
  - `FIGURES_COL = "figures"`
  - `ADDRESS: dict[str, tuple[str, ...]]`:
    - `dashboard_master`: `("survey_id", "_dataset_id", "_ingested_at", "unique_id", "year")`
    - `dashboard_state`: `("survey_id", "_dataset_id", "_ingested_at", "state_id", "state_name", "year")`
  - `class StoreError(ValueError)`: bad input (unknown table, a row without `survey_id`).
  - `class StoreShapeError(RuntimeError)`: the table still has the old wide shape.
  - `SHAPE_MESSAGE`, formatted with `table`: `"{table} still has the old shape (one column per figure). Apply migration d7a3c51e9f20: alembic upgrade head"`
  - `def is_store_table(name: str | None) -> bool` (equals `merging_schema.is_layer_table`)
  - `def table_for(name: str) -> sqlalchemy.Table`
  - `def check_shape(conn, name: str) -> bool`: False = table missing; True = new shape; raises `StoreShapeError` when the table exists without `figures`. Only a True result is cached, keyed `(str(conn.engine.url), name)`.
  - `def write(conn, name: str, df: pd.DataFrame) -> int` (rows written)
  - `def read(conn, name: str, *, survey_id: int | None = None, dataset_ids: list[str] | None = None) -> pd.DataFrame`
  - `def figure_order(names: Iterable[str]) -> list[str]`
  - `def compare(old: pd.DataFrame, new: pd.DataFrame) -> list[str]`: parity problems, `[]` = same.

**Table shapes:** Core `Table`s on a private `MetaData()` in `store.py`, not on `Base.metadata`.
- Columns:
  - `id`: `BIGINT_ID` from `app/models/web_base.py`, primary key, autoincrement
  - `survey_id`: `BigInteger`, not null
  - `_dataset_id`: `Text`
  - `_ingested_at`: `DateTime`
  - `unique_id` / `state_id`: `Float`, nullable
  - `state_name`: `Text`
  - `year`: `Text`
  - `figures`: `JSON().with_variant(JSONB(), "postgresql")`, not null
- Indexes: `ix_<table>_bundle_survey_id` and `ix_<table>_bundle_dataset_id`. These names can't clash with anything on the renamed old tables.

- [ ] **Step 1: Write the failing tests** in `tests/merging/test_store.py`. Each test uses its own survey id, and writes go through `db.connection()`:

```python
LONG = "marginal_agricultural_labourers_population_0_3_months_both_sexes_census"  # > 63 bytes

def frame(survey_id):
    df = pd.DataFrame({
        "unique_id": [1028.0, 1034.0], "year": ["2019-2020", None],
        "district_name_census": ["Patna", "Gaya"],          # text stays text
        "deliveries_hmis": [10, 20],                          # int -> float on read
        "pct_x_hmis": [55.5, float("nan")],                   # NaN left out
        "inf_hmis": [float("inf"), 1.0],                      # inf left out
        "flag_web": [True, None],                             # bool stays bool
        "ingested_at_hmis": pd.to_datetime(["2026-12-01 10:00", "2026-12-02 11:00"]),
        LONG: [1.0, 2.0],
    })
    df = dataset_crud.safe_column_names(df)
    df["_dataset_id"], df["_ingested_at"], df["survey_id"] = "abc123", utcnow(), survey_id
    return df

def test_round_trip_same_figures(db):
    # write(frame(s)) then read(survey_id=s): columns == address + figure_order(figures)
    # deliveries_hmis float64 [10.0, 20.0]; district_name_census ["Patna","Gaya"]
    # pct_x_hmis [55.5, NaN]; inf_hmis [NaN, 1.0]; year ["2019-2020", None]
    # ingested_at_hmis ["2026-12-01T10:00:00", "2026-12-02T11:00:00"]
    # the cut LONG name (first 63 bytes) is a column; no "id" column

def test_empty_values_not_stored(db):
    # raw SELECT figures for the 2nd row has no "pct_x_hmis" and no "flag_web" key

def test_read_only_own_figures(db):
    # survey A has figure "a_hmis", survey B "b_hmis": read(A) has no "b_hmis" column

def test_read_by_dataset_ids(db):
    # two writes with _dataset_id "d1" / "d2": read(dataset_ids=["d2"]) gives only d2's rows

def test_no_alter_table(db):
    # after writing 2,000 distinct figure names, inspect(conn).get_columns("dashboard_master")
    # names == ["id", *ADDRESS["dashboard_master"], "figures"] (any order)

def test_row_without_survey_refused(db):
    # frame without survey_id -> StoreError, nothing written

def test_state_table_round_trip(db):
    # dashboard_state frame (state_id, state_name, year, web_nha_cards_cards) reads back equal

def test_old_shape_refused(tmp_path):
    # own SQLite engine; pd.DataFrame({"survey_id":[1],"unique_id":[1.0],"x_hmis":[2.0]})
    #   .to_sql("dashboard_master", ...)
    # check_shape, read and write each raise StoreShapeError whose message
    # contains "d7a3c51e9f20" and "alembic upgrade head"; the old table is unchanged

def test_missing_table_reads_empty(tmp_path):
    # own SQLite engine: check_shape False; read() -> empty frame; write() creates the table

def test_json_text_accepted(db):
    # a row whose figures value is a JSON *string* (as a raw copy might leave it) reads back as columns

def test_figure_order():
    assert figure_order(["web_b", "z", "b_hmis", "a_census", "a_hmis", "web_a"]) == \
        ["a_census", "a_hmis", "b_hmis", "web_a", "web_b", "z"]

def test_compare_finds_differences():
    # same frames -> []; one changed value, a missing column, one row fewer -> a problem each
    # old datetime figure vs new ISO text -> []; old unique_id "101.0" (text) vs new 101.0 -> []
    # old all-empty column absent from new -> []
```

- [ ] **Step 2: Run them to make sure they fail.**
  Run: `venv/bin/python -m pytest tests/merging/test_store.py -q`
  Expected: FAIL (`ModuleNotFoundError: app.modules.merging.store`).

- [ ] **Step 3: Implement `store.py`.**
  - **Value kinds:** decide each column's kind once per write, as pandas' `to_sql` would type it. Use `pd.api.types.infer_dtype(series, skipna=True)`:
    - `floating` / `integer` / `mixed-integer-float` / `decimal` → number (`float(v)`); non-finite values are left out
    - `boolean` → `bool`
    - `datetime64` / `datetime` / `date` → `isoformat()` text
    - anything else → `str(v)`
    - `None` / NaN cells are left out
  - **Write:** address values come from the frame's own columns. `unique_id` and `state_id` go through `float`, the rest as they are. A missing address column is NULL, except `survey_id`: if any row lacks it, raise `StoreError`. Insert with `conn.execute(table.insert(), batch)` in batches of 1,000. If `check_shape` returns False, create the table first.
  - **Read:** `SELECT <address>, figures … ORDER BY id`. A `figures` value that is a `str` gets `json.loads`. Build the frame with `pd.DataFrame.from_records`, turn every column whose values are all int/float (not bool) into `float64`, and put the columns in the order address + `figure_order`. Never return `id`. A missing table gives an empty frame with the address columns.
  - **`compare`:**
    - First normalise the old frame: drop its all-empty columns and `id`; `unique_id` / `state_id` via `pd.to_numeric`; datetime figure columns to ISO text.
    - Then require: the same set of columns, the same number of rows, and the same values row by row. Floats must be exactly equal, NaN equals NaN, and text is compared as `str`.

- [ ] **Step 4: Run the tests to make sure they pass.**
  Run: `venv/bin/python -m pytest tests/merging/test_store.py -q`
  Expected: all pass.

- [ ] **Step 5: Apply the corrections table to spec §6/§7, then commit.**

```bash
git add app/modules/merging/store.py tests/merging/ docs/superpowers/specs/2026-12-11-dashboard-figures-bundle-design.md
git commit -m "feat(merging): figures bundle store for dashboard_master and dashboard_state"
```

### Task 2: The store's page reader (Merged Data view, exports)

**Files:**
- Modify: `app/modules/merging/store.py`
- Test: `tests/merging/test_store_page.py`

**Interfaces:**
- Consumes: Task 1's `table_for`, `check_shape`, `figure_order`, `ADDRESS`.
- Produces:
  - `def figure_names(conn, name: str, *, survey_id: int | None = None, dataset_ids: list[str] | None = None, filters: dict | None = None) -> list[str]` (in `figure_order`)
  - `def page(conn, name: str, *, limit: int = 50, offset: int = 0, dataset_ids: list[str] | None = None, filters: dict | None = None, count: bool = True, order_by: list[str] | None = None) -> dict` → `{"layer", "total", "limit", "offset", "returned", "columns", "rows"}`, exactly the keys `warehouse_rows.read_rows` returns.
  - `class StoreReadError(Exception)`. Task 3 makes `warehouse_rows` turn it into `LayerReadError` with the same text.

**Rules (spec §8):**
- `limit` is clamped to 1..1000 and `offset` to ≥ 0.
- Default order:
  - master: `_dataset_id, unique_id, year, id`
  - state: `_dataset_id, state_id, year, id`
- An address-column filter is a normal comparison. For `survey_id` / `unique_id` / `state_id`, the value is turned into a number first; a value that isn't a number gives `StoreReadError("Column '<k>' needs a number.")`.
- A figure filter compares the figure as text, through one helper per dialect:
  - Postgres: `figures ->> :key`
  - SQLite: `CAST(json_extract(figures, :path) AS TEXT)`, where `path` = `'$."' + key + '"'` and is bound, not pasted
  - Accepted values: `{value}`, plus `repr(float(value))` when the value parses as a number and the two differ.
- `order_by` on a figure sorts by its JSON value:
  - Postgres: `figures -> :key`
  - SQLite: `json_extract(figures, :path)`
- A figure name that no row of the whole table has → `StoreReadError` with today's wording:
  - unknown filter column: `"Unknown column '<k>'. Available: <first 25> …"`
  - unknown `order_by` name: `"Cannot order by unknown column(s): <names>."`
  - The check is an `EXISTS … WHERE <figure text> IS NOT NULL`, not a full list of names.
- `columns` = address columns (without `id`) + `figure_names` for the same scope and filters, so it is the same on every page. Each row has every name in `columns`; a figure the row lacks is `None`.
- `figure_names`:
  - Postgres: `SELECT DISTINCT jsonb_object_keys(figures) …`
  - SQLite: collect the keys in Python.

- [ ] **Step 1: Write the failing tests** in `tests/merging/test_store_page.py`. They use one survey of 5 rows written with `store.write`: districts 1028/1034/1027/1014/1022, `level_census` "district" ×4 and "state" ×1, `population_census` 5.0/7.0/3.0/9.0/1.0, plus a second survey with a figure `other_only_hmis`.

```python
def test_paging_covers_every_row_once(db):      # limit=2 over offsets 0,2,4 -> 5 distinct rows, total == 5
def test_filter_on_address_column(db):          # filters={"survey_id": s, "unique_id": "1028"} -> 1 row
def test_filter_on_figure_text(db):             # {"survey_id": s, "level_census": "state"} -> 1 row
def test_filter_number_matches_float(db):       # {"survey_id": s, "population_census": "5"} -> 1028's row
def test_order_by_figure_is_numeric(db):        # order_by=["population_census"] -> 1.0, 3.0, 5.0, 7.0, 9.0
def test_order_by_address(db):                  # order_by=["unique_id"] -> ascending ids
def test_other_surveys_figure_gives_no_rows(db):# {"survey_id": s, "other_only_hmis": "1"} -> 0 rows, no error
def test_unknown_name_refused(db):              # filter "nope_hmis" -> StoreReadError "Unknown column 'nope_hmis'"
                                                # order_by ["nope_hmis"] -> "Cannot order by unknown column(s): nope_hmis."
def test_columns_same_on_every_page(db):        # columns of offset 0 and 4 equal; include population_census
def test_count_false(db):                       # count=False -> total is None
def test_odd_names_are_bound(db):
    # figures named 'quote"d_hmis', "pct_50%_hmis", "web_tजिला_beds" and a 63-byte name:
    # filter and order_by on each work, and none raises a SQL error
def test_not_a_number_for_numeric_address(db):  # {"unique_id": "abc"} -> StoreReadError "needs a number"
def test_figure_names_scoped(db):               # figure_names(survey_id=s) excludes other_only_hmis
```

- [ ] **Step 2: Run them to make sure they fail.**
  Run: `venv/bin/python -m pytest tests/merging/test_store_page.py -q`
  Expected: FAIL (`AttributeError: … 'page'`).

- [ ] **Step 3: Implement `figure_names`, `page` and the two dialect helpers in `store.py`.**

- [ ] **Step 4: Run Task 1's and Task 2's tests.**
  Run: `venv/bin/python -m pytest tests/merging -q`
  Expected: all pass.

- [ ] **Step 5: Commit.**

```bash
git add app/modules/merging/store.py tests/merging/test_store_page.py
git commit -m "feat(merging): paged, filterable reads of the figures bundle"
```

### Task 3: Switch every door over to the store

All doors switch in one task: the moment writes go to the bundle, a reader still running `SELECT *` would get the packed column (anti-goal §4).

**Files:**
- Modify:
  - `app/crud/dataset.py` (`persist_dataframe` ~l.177-199, `append_dataframe` ~l.265, `load_dataframe` ~l.355, `load_page` ~l.367)
  - `app/crud/warehouse_rows.py` (`read_rows`, top of the function)
  - `app/modules/merging/survey.py` (`_read_dashboard`)
  - `app/modules/live_feeds/state_dashboard.py` (`load`)
  - `app/modules/merging/run.py`: remove the `check_column_budget` call (~l.228-235); in `run_clean`, keep `survey_id` (~l.58)
  - `app/modules/merging/web_join.py`: delete `check_column_budget`
  - `app/modules/web_warehouse/schema.py`: delete `MAX_DASHBOARD_COLUMNS`
- Modify tests:
  - `tests/web_warehouse/test_merge.py`: delete `test_column_budget_refuses`, `test_refused_merge_keeps_survey_rows` and `test_budget_allows_merge_adding_no_columns`
  - `tests/web_warehouse/test_years.py:28`: drop the `MAX_DASHBOARD_COLUMNS` half of the assert
  - `tests/live_feeds/test_merge_feeds.py`: the `SELECT … FROM dashboard_state` / `dashboard_master` reads become `store.read`
- Create test: `tests/merging/test_switch_over.py`

**Interfaces:**
- Consumes: `store.write`, `store.read`, `store.page`, `store.check_shape`, `store.is_store_table`, `store.StoreReadError`.
- Produces: no new names. Every existing caller keeps its signature.

**Wiring:**
- **`persist_dataframe`:** when `table_name` is given and `store.is_store_table(dataset.table_name)`, call `store.write(conn, dataset.table_name, safe_df)` in place of the widen / `ALTER` / `to_sql` branch. Stamping stays as it is.
- **`append_dataframe`:** for a store table, use `store.write`. Row count stays `+= len(df)`; column count is `df.shape[1]`.
- **`load_dataframe`:** for a store table, use `store.read(conn, table, dataset_ids=[dataset.id])`, then `_hide_bookkeeping`.
- **`load_page`:** for a store table, use `store.page(conn, table, limit=…, offset=…, dataset_ids=[dataset.id])`. Return `(total, _hide_bookkeeping(DataFrame(rows, columns=columns)))`.
- **`warehouse_rows.read_rows`:**
  - When `merging_schema.is_layer_table(layer)` and the layer is allowed: if `store.check_shape` is False, raise `LayerReadError("<layer> does not exist yet — build it first.")`. Otherwise return `store.page(...)` with the same arguments, turning `StoreReadError` into `LayerReadError`.
  - Import `store` inside the function: `store` imports from `warehouse_rows`, so a top-level import would be circular.
- **`survey._read_dashboard`:** if `check_shape` is False, raise the existing "does not exist yet" error. Then use `store.read(conn, DASHBOARD_TABLE, survey_id=survey_id)`. The empty-frame error stays as it is.
- **`state_dashboard.load`:** if `check_shape` is False, return `pd.DataFrame()`. Otherwise return `store.read(conn, DASHBOARD_STATE_TABLE, survey_id=survey_id)`.
- **`run_clean`:** drop only `DATASET_COL` and `INGESTED_COL`, not `SURVEY_COL`. A clean of all surveys then keeps each row's survey instead of writing rows with no survey, which the store now refuses.

- [ ] **Step 1: Write the failing tests** in `tests/merging/test_switch_over.py`. Use the helpers from `tests/web_warehouse/test_merge.py` (`new_survey`, `census`, `hmis`, `web`), or their equivalents.

```python
def test_merge_writes_bundle_and_reads_back(db):
    # census+hmis merge for survey s; load_dashboard(db, s) has deliveries_hmis and
    # total_population_census; the table's real columns are only id + address + figures

def test_merge_2000_new_figures(db):
    # monkeypatch survey.load_master: census frame with 2,000 extra figure columns.
    # run_merge succeeds; load_dashboard(s) has all 2,000; another survey's rows,
    # written before, read back unchanged (store.compare == [])

def test_refused_write_keeps_old_rows(db, monkeypatch):
    # merge s once; monkeypatch store.write to raise StoreShapeError; run_merge raises;
    # db.rollback(); load_dashboard(s) has the first merge's rows

def test_dataset_rows_endpoint_on_merge_card(db):
    # GET /datasets/{merge dataset id}/rows?limit=2 -> total == rows written, 2 rows,
    # no "_dataset_id" key, figure values present

def test_merged_data_view(db):
    # GET /datasets/merge?survey_id=s&limit=2&level_census=district -> rows filtered,
    # "columns" has no other survey's figures, survey_id filter still int

def test_layer_csv_export(db):
    # reports' layer export for dashboard_master, survey s: CSV row count == rows; header holds a figure name

def test_dataset_ids_merge_reads_merge_card(db):
    # run_merge with dataset_ids=[merge card id, other ds_ card] loads the merge card's
    # frame through load_dataframe (one column per figure)

def test_clean_all_surveys_keeps_survey_ids(db, monkeypatch):
    # load_dashboard -> frame of surveys 1 and 2; clear_dashboard -> 0;
    # capture persist_dataframe's df: its survey_id values are [1, 2] per row

def test_state_dashboard_round_trip(db):
    # state_dashboard.build then load: same state_id/year/figure values as state_frame()
```

- [ ] **Step 2: Run them to make sure they fail.**
  Run: `venv/bin/python -m pytest tests/merging/test_switch_over.py -q`
  Expected: FAIL. For example, the table still gains columns, and `load_dashboard` returns a `figures` column.

- [ ] **Step 3: Make the wiring changes listed above, and the test-file edits listed under Files.**

- [ ] **Step 4: Run the whole suite.**
  Run: `venv/bin/python -m pytest -q`
  Expected: all pass. A failure in a reader that wanted another survey's empty column is a §9 case: fix the reader to treat the column as "not available"; never pad the frame.

- [ ] **Step 5: Update CLAUDE.md.**
  - "Merge and Dashboard": replace "Merge refuses past 1,400 `dashboard_master` columns." with: "`dashboard_master` / `dashboard_state` have a fixed shape: address columns + a `figures` JSON bundle (`merging/store.py`); no column limit."
  - "Two storage models", `dashboard_master`: add one line saying every reader goes through `store`, and that a survey's frame holds only its own figures.
  - Live feeds "Merge": "dashboard_state (dynamic, …)" becomes "dashboard_state (one row per state per year, figures in its bundle)".

- [ ] **Step 6: Commit.**

```bash
git add app/crud/dataset.py app/crud/warehouse_rows.py app/modules/merging/ app/modules/live_feeds/state_dashboard.py app/modules/web_warehouse/schema.py tests/ CLAUDE.md
git commit -m "feat(merging): merged tables read and write through the figures bundle; no column limit"
```

### Task 4: Same answers before and after (spec §9, §12)

**Files:**
- Create: `tests/merging/test_same_answers.py`
- Modify: only the readers this test shows to break (§9).

**Interfaces:**
- Consumes:
  - `store.read` / `store.write` (Task 1); `persist_dataframe` (Task 3)
  - `tests/dashboard/helpers.merged_frame()` and `state_frame()`
  - `app.modules.dashboard.context.invalidate(survey_id)`
  - `app.modules.agent.query.view._cache` (call `.clear()`)
  - `app.modules.agent.query.view.get_view`
  - `app.modules.workflows.etl.metrics.compute_metric_rows`

**What the test does:**
- **Two surveys:**
  - Survey A: `merged_frame()` (Census + HMIS) plus one `web_…` column.
  - Survey B: Website only (a `web_…` column, `unique_id`, `year`) plus `state_frame()` rows in `dashboard_state`.
  - Write both with `persist_dataframe` (merge connector, so a merge card exists).
- **"Today" mode:** monkeypatch `store.read` to add every column in `PADDING` that the frame lacks, all empty.
  - `PADDING` holds every `[a-z0-9_]+_(census|hmis)` name found in the source text of `app/constants/kpi_catalog.py`, `app/constants/dashboard_kpis.py` and `app/constants/hmis_pct_formulas.py`, plus 50 `web_other_table_<n>` names.
  - Padding this way mimics today's read, where other surveys' columns came along empty.
- **"New" mode:** the plain store.
- **Compare:** for each survey, collect these answers in both modes, clearing the two caches before each mode:
  - `POST /dashboard-report/summary`
  - `GET /dashboard-report/options`
  - `POST /dashboards/{id}/view`
  - `GET /dashboards/{id}/filters`
  - `POST /kpi/aggregate`
  - `GET /kpi/dashboard`
  - `get_view(db, id).tables` (each table as records)
  - `compute_metric_rows(load_dashboard(db, id), <default KpiSettings>)`
  - Use the request bodies existing tests send: grep `tests/` for each path.
  - The JSON must be equal after removing only keys named `generated_at`, `created_at` or `cached_at`.

- [ ] **Step 1: Write `test_answers_same_with_and_without_other_surveys_columns`**, parametrised over the eight answers × two surveys, as described above.
- [ ] **Step 2: Run it.**
  Run: `venv/bin/python -m pytest tests/merging/test_same_answers.py -q`
  Expected: all pass. If one fails, the reader it names needed an empty column. Make it handle the missing column the way it already handles "not available", in its own module, and add a one-line test there.
- [ ] **Step 3: Run the whole suite.**
  Run: `venv/bin/python -m pytest -q`
  Expected: all pass.
- [ ] **Step 4: Commit.**

```bash
git add tests/merging/test_same_answers.py app/
git commit -m "test(merging): every screen gives the same answers with only the survey's own figures"
```

### Task 5: Migration that moves the data itself

The user asked (2026-12-11) that the move happen inside the migration, so the only thing to run on a server is `alembic upgrade head`, as for every other migration.

**Files:**
- Create: `alembic/versions/d7a3c51e9f20_dashboard_figures_bundle.py` (`revision = "d7a3c51e9f20"`, `down_revision = "a1476127a2c0"`, the current head)
- Modify: `docs/superpowers/specs/2026-12-11-dashboard-figures-bundle-design.md` §11 (the move is inside the migration; no script; old tables dropped after the check; downgrade rebuilds them) and §12 ("run by the migration")
- Test: `tests/merging/test_bundle_migration.py`

**Interfaces:**
- Produces: revision `d7a3c51e9f20`. Task 1's `SHAPE_MESSAGE` names it.
- Self-contained: the migration writes its columns out and carries its own frozen pack / unpack / compare helpers (private functions in the migration file). It does **not** import `app.modules.merging.store`, so later changes to the app can't change what this migration does. The value rules are the same as Task 1's.

**Upgrade, per table (`dashboard_master`, then `dashboard_state`):**
1. No table → create the new table (Task 1's columns and index names). Done.
2. Table already has `figures` → leave it alone. Done.
3. Otherwise (old wide table):
   - Rename it to `<table>_wide_old` and create the new table.
   - For each `survey_id` in the old table, in ascending order: read its rows (`SELECT * … WHERE survey_id = :s`), turn `unique_id` / `state_id` into numbers, pack them, insert them, read them back, and compare with the old rows.
   - Rows whose `survey_id` is empty can't be addressed by any reader (every reader filters by survey). Skip them and print how many were skipped.
   - Print one line per survey: `dashboard_master survey 5: 5,483 rows, 416 figures copied, check ok`.
   - A non-number id or any difference raises `RuntimeError("dashboard_master survey 5: <problem>. Nothing was changed.")`.
   - After every survey passes, drop `<table>_wide_old`.
- All of this runs in Alembic's one transaction. On Postgres that includes the renames, creates and drops, so a raise leaves the database exactly as it was.
- While it runs, the rename holds the table locked, so a merge started meanwhile waits rather than writing into a half-moved table.

**Downgrade, per table:** the reverse, so undo needs no manual step either.
- Rename the bundle table to `<table>_bundle_old` and create a wide table: address columns + one column per figure name found (DOUBLE PRECISION when every value is a number, BOOLEAN when all bools, else TEXT).
- Unpack every survey into it and compare the same way. If more than 1,590 figure names exist in total, raise "too many figures to go back to the wide table (N); re-merge fewer surveys first".
- Drop `<table>_bundle_old`.

- [ ] **Step 1: Write the failing tests.** Each runs `upgrade()` / `downgrade()` against its own throwaway SQLite file. Use `alembic.runtime.migration.MigrationContext.configure(conn)` with `alembic.operations.Operations.context(...)`, and load the migration module with `importlib`.

```python
def test_upgrade_moves_every_survey(tmp_path):
    # old wide dashboard_master: surveys 5 and 7, numbers, text, empty cells, a datetime figure;
    # old dashboard_state: 2 rows. After upgrade: no *_wide_old table; dashboard_master has
    # exactly id + address + figures; store.read(survey 5) compares equal to the old survey-5 rows
    # (store.compare == []); same for 7 and for dashboard_state
def test_text_unique_ids_become_numbers(tmp_path):   # old unique_id TEXT "101.0" / "1028" -> 101.0 / 1028.0
def test_bad_id_stops_and_changes_nothing(tmp_path):
    # unique_id "abc" -> RuntimeError naming "abc" and "Nothing was changed"; after rollback the
    # old wide table is still dashboard_master with all its rows
def test_rows_without_survey_skipped(tmp_path):      # a row with survey_id NULL is not copied; others are
def test_upgrade_on_empty_database(tmp_path):        # no tables -> both new tables created
def test_upgrade_twice_is_harmless(tmp_path):        # new-shape tables are left as they are
def test_downgrade_rebuilds_wide_tables(tmp_path):
    # upgrade then downgrade: dashboard_master is wide again, one column per figure,
    # numbers DOUBLE and text TEXT, values equal to the original rows
```

- [ ] **Step 2: Run them to make sure they fail.**
  Run: `venv/bin/python -m pytest tests/merging/test_bundle_migration.py -q`
  Expected: FAIL (`FileNotFoundError` for the migration).
- [ ] **Step 3: Write the migration.** Then update spec §11/§12 to match.
- [ ] **Step 4: Run them to make sure they pass.** Then check there is a single head.
  Run: `venv/bin/python -m pytest tests/merging/test_bundle_migration.py -q && venv/bin/alembic heads`
  Expected: pass; `d7a3c51e9f20 (head)`. `alembic heads` only reads files. Do **not** run `alembic upgrade`.
- [ ] **Step 5: Commit.**

```bash
git add alembic/versions/d7a3c51e9f20_dashboard_figures_bundle.py tests/merging/test_bundle_migration.py docs/superpowers/specs/2026-12-11-dashboard-figures-bundle-design.md
git commit -m "feat(merging): migration moving merged data into the figures bundle, checked per survey"
```

### Task 6: SQLite→Postgres copier and docs

**Files:**
- Modify: `migrate_sqlite_to_postgres.py`: for `dashboard_master` / `dashboard_state`, read the source rows (address + `figures`, `json.loads` when the value is text) and `store.write` them into the target. Skip them in the generic `read_sql_table` / `to_sql` loop. A source that still has the old wide shape is refused with `SHAPE_MESSAGE`: migrate the SQLite file first.
- Create: `docs/reading-merged-tables.md` (the SQL examples from spec §10, plus how to read the table in pgAdmin)
- Modify: `docs/frontend-guide.md`: a short note on spec §9 (the Merged Data view lists only the survey's own figures)
- Modify: spec status line → "approved; built (plan 2026-12-11-dashboard-figures-bundle)"
- Test: `tests/merging/test_sqlite_copy.py`

- [ ] **Step 1: Write the failing test** `test_copier_moves_bundle_tables`: a source SQLite file and a target SQLite file. Two surveys are written with `store.write` in the source. After the copier's function for these tables runs, `store.read` on the target equals the source (`store.compare == []`).
- [ ] **Step 2: Run it to make sure it fails.**
  Run: `venv/bin/python -m pytest tests/merging/test_sqlite_copy.py -q`
  Expected: FAIL.
- [ ] **Step 3: Change the copier and write the docs.**
- [ ] **Step 4: Run the whole suite.**
  Run: `venv/bin/python -m pytest -q`
  Expected: all pass.
- [ ] **Step 5: Commit.**

```bash
git add migrate_sqlite_to_postgres.py docs/ tests/merging/test_sqlite_copy.py
git commit -m "feat(merging): SQLite-to-Postgres copy and docs for the figures bundle"
```

### After the last task: hand over to the user

Tell the user, in plain words, the migration file and the only command, for the local database and later for production. It is the same as for any migration: deploy the code first, then run it.

1. Stop the server.
2. Run `venv/bin/alembic upgrade head`. This moves the data, checks every survey and prints one line per survey. If anything differs, it stops and changes nothing.
3. Start the server, open a survey's Dashboard and Merged Data page, and try one SQL query from `docs/reading-merged-tables.md`.

Undo: `venv/bin/alembic downgrade -1` rebuilds the old wide tables from the bundle.

Then ask the portal team to confirm spec §9: the Merged Data view no longer lists other surveys' empty columns.
