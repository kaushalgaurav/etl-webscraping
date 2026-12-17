# Merged tables stop growing: figures in one bundle column (design)

Date: 2026-12-11. Status: approved; built (plan `docs/superpowers/plans/2026-12-11-dashboard-figures-bundle.md`).

## 1. Why

`dashboard_master` (district rows) and `dashboard_state` (state rows) are each **one Postgres
table shared by every survey**. Merge writes every figure as a column of its own (`*_census`,
`*_hmis`, `web_<table>_<indicator>`), adding it with `ALTER TABLE … ADD COLUMN` the first time any
survey brings it (`crud/dataset.persist_dataframe`). Nothing ever removes a column, and Postgres
keeps counting a removed one toward its limit of 1,600 until the table is rebuilt.

Merge refuses to pass 1,400 columns (`merging/web_join.check_column_budget`). So one survey's new
figures use up room every other survey shares, and once the table is full **no survey can merge a
new figure** (a re-merge adding no column still passes). Locally, on 2026-12-11:

| Table | Columns | Of which |
|---|---|---|
| `dashboard_master` | 983 | 83 Census, 399 HMIS, 484 Website, 17 other |
| `dashboard_state` | 44 | live-feed figures, some twice under two spellings |

A typical uploaded sheet brings 20–60 figures, so file uploads (spec
`2026-12-10-file-upload-design.md`, to be built after this) would fill the room left within 10–20
sheets across all surveys. The user called this "a very serious issue" (2026-12-11).

Two more faults of the same design: names are cut to 63 bytes, Postgres's limit
(`marginal_agricultural_labourers_population_0_3_months_both_sexe` lost its `_census`), and a
renamed Website table leaves its old columns behind, empty.

## 2. Goals

- `dashboard_master` and `dashboard_state` get a **fixed shape**: address columns plus one
  `figures` column holding the row's figures as name → value. No `ALTER TABLE` ever again, no
  column limit, no survey able to block another.
- Every reader gets the same figures as today, under the same names and with the same values, for
  every figure the survey has: Dashboard, PDF reports, KPIs, Nima, Auto refresh snapshots, Merge's
  "Clean merged data", the portal's Merged Data page, CSV exports. The one change is §9: other
  surveys' empty columns no longer come along.
- Rows stay visible to a person with a database tool (pgAdmin, DBeaver, psql): one row per
  district per period, figures readable by name (§10). This is why the user chose this approach.
- Existing merged data is moved over without re-running any merge, checked survey by survey.

## 3. Non-goals

- The Census and HMIS warehouse tables (`census_*`, `hmis_*`): unchanged (user, 2026-12-11: "I am
  talking about the dashboard_master and dashboard_state only").
- Lifting the 63-byte cut on names (it would rename some figures and orphan settings stored under
  their ids; a later, separate choice).
- Changing what Merge computes, or any API's request or answer shape.
- The file upload work (its own spec, built after this one).

## 4. Anti-goals (a failure even if it works)

- Any number on the Dashboard, in a report, a KPI or a Nima answer that differs from before.
- Losing a survey's merged data during the move, or a move that can't be undone.
- A second copy of the merge logic: only storage changes.
- A caller that silently gets the packed `figures` column instead of one column per figure.

## 5. Approaches considered

1. **One compressed file (Parquet) per survey, in one `bytea` row.** Measured: 5.6 MB for all
   surveys (vs 31 MB today), largest survey read in 0.10 s. Not chosen (user, 2026-12-11): a
   database tool would show one row of bytes per survey, and the user checks merged data with their
   own SQL queries.
2. **Numbered columns `f0001…f1400` with a legend per survey.** Surveys stop blocking each other,
   but one survey is still capped at ~1,400 figures and SQL is unreadable without the legend.
3. **Address columns + one bundle column of figures.** **Chosen by the user (2026-12-11)**, for
   Census, HMIS and Website figures alike inside these two tables: rows stay browsable in SQL.

Ruled out: a table per survey (the "n tables" problem the user rejected), one value per row for
everything (millions of rows rebuilt into columns on every read), clearing out unused columns now
and then (only buys time).

**Measured on local data (read-only, 2026-12-11), largest survey (5,483 rows, 416 figures):**

| | Today | Bundles |
|---|---|---|
| Disk, all surveys | 31 MB | ~55 MB before Postgres's own compression (likely 20–30 MB after) |
| Turning a survey's rows into a table in memory | 0.58 s | ~0.2 s JSON parse + 0.2 s to table, plus the transfer |

## 6. The new shape

**`dashboard_master`**

| Column | Type | Note |
|---|---|---|
| `id` | BIGINT, primary key | new; the tables had none |
| `survey_id` | INTEGER, indexed | |
| `_dataset_id` | TEXT, indexed | the merge record card, as today |
| `_ingested_at` | TIMESTAMP | as today |
| `unique_id` | DOUBLE PRECISION, nullable | district key, as today (written as float by `widen_numeric_dtypes`) |
| `year` | TEXT, nullable | as today |
| `figures` | JSONB on Postgres, JSON elsewhere | `{name: value}`; empty values left out |

**`dashboard_state`**: `id`, `survey_id` (indexed), `_dataset_id` (indexed), `_ingested_at`,
`state_id`, `state_name`, `year`, `figures`; same rules.

- Every other column of today's tables goes in `figures`, text ones included (`state_name_census`,
  `period_hmis`, `level_census`, …): JSON keeps a number a number and text text. A date figure (`ingested_at_hmis`) is stored, and
  read back, as ISO text: JSON has no date type, and nothing reads that figure as a date.
- Names stay exactly as today: the frame passes through `safe_column_names` before packing, so the
  63-byte cut and its `_1` suffixes give the same names readers know.
- Non-finite numbers (NaN, ±inf) are left out like empty values (JSON can't hold them; today NaN
  reads back as empty).

## 7. Reading and writing: one module, three doors

A new module **`app/modules/merging/store.py`** owns both tables:

- `write(conn, table, df, *, dataset_id, ingested_at, survey_id)`: frame → rows (address columns
  + `figures`), bulk insert. No `ALTER TABLE`, no `widen_numeric_dtypes`.
- `read(conn, table, *, survey_id=None, dataset_ids=None) -> DataFrame`: rows → one column per
  figure. Numbers come back as float (as today), text as text. A frame holds **only the figures its
  rows carry** (§9). Column order: address columns, then figures in a fixed order (`store.figure_order`: Census, HMIS,
  Website, the rest, each by name); JSONB keeps no key order, and this is the order a merge writes.
- `page(conn, table, *, filters, order_by, limit, offset, dataset_ids, count) -> dict`: one page
  for the row readers (§8), same answer shape as `warehouse_rows.read_rows`.
- `figure_names(conn, table, *, survey_id=None, filters=None) -> list[str]`: every figure name in
  the scope (`SELECT DISTINCT jsonb_object_keys(figures)`; a Python fallback for SQLite).

**The three shared functions hand these two tables to the store**, so their callers don't change:

| Shared function | Callers it covers | Change |
|---|---|---|
| `dataset_crud.persist_dataframe` (when `table_name` is one of the two) | Merge write, `merge_clean` rewrite, `state_dashboard.build` | → `store.write` |
| `dataset_crud.load_dataframe` / `load_page` (when the card's `table_name` is one of the two) | `GET /datasets/{id}/rows`, per-dataset CSV export (`reports/router`, `data/exports/merged/`), `dataset_ids` merges (`merging/run`) | → `store.read` / `store.page` |
| `warehouse_rows.read_rows` (when `layer` is one of the two) | Merged Data view (`GET /datasets/merge`, `/merge/clean`), whole-layer CSV export (`reports/router._export_layer`) | → `store.page` |

Direct readers moved to the store:

| Today | Change |
|---|---|
| `merging/survey._read_dashboard` (every screen via `load_dashboard`) | `store.read` |
| `live_feeds/state_dashboard.load` | `store.read` |
| `merging/web_join.check_column_budget` and its call in `merging/run` | removed (no limit left) |

Unchanged (they only use address columns or `Dataset` rows): `survey.replace_survey` /
`clear_dashboard`, `dataset_crud.clear_survey`, `_is_shared` / `_scope` / `_hide_bookkeeping`,
`workflows/etl/steps` (merge exists?), `scripts/fix_district_ids.py` (line 96:
`SELECT DISTINCT survey_id, unique_id`), `dashboard/context.py`, `kpi/jobs.py`, `kpi/router.py` and
`dashboard_report/service.py` (they look up `Dataset` cards by `table_name`).

## 8. Row readers: Merged Data view and layer export

`store.page` keeps the parameters and answer of `warehouse_rows.read_rows`:

- Paging stays in SQL (`LIMIT`/`OFFSET`; default order `_dataset_id`, `unique_id`, `year`, `id`).
- A filter on an address column is a normal comparison; a filter on a figure looks inside the
  bundle (`figures ->> 'level_census' = :v` on Postgres, via SQLAlchemy's JSON index so SQLite
  tests work too). Values compare as text, as query-string values do today.
- A filter or `order_by` on a figure some row of the table has, but not this survey's, returns no
  rows (as today); a name no row of the table has is refused (as an unknown column is today).
- `order_by` on a figure sorts by the bundle value (numbers as numbers).
- `columns` in the answer = address columns + every figure name of the **whole query**
  (`figure_names` with the same filters), the same on every page.

## 9. Behaviour change: a survey sees only its own figures

Today, reading survey 7 returns all 983 columns, most of them empty because they belong to other
surveys. After the change it returns survey 7's own figures only.

- **Our code:** expected to cope (a column it needs and the survey lacks is "not available").
  §12's checks prove it per survey; any reader that breaks is fixed, not padded.
- **The portal (Laravel):** reads the Merged Data view, which also stops listing other surveys'
  empty columns. Assumed fine (Laravel reads columns by name and a missing one is empty);
  `docs/frontend-guide.md` gets a note. *Assumption to confirm with the portal team.*

## 10. Looking at the data yourself (SQL)

The user checks merged data with their own queries, so the spec keeps that easy:

```sql
-- every row of a survey, figures as one readable column
SELECT unique_id, year, figures FROM dashboard_master WHERE survey_id = 5;

-- chosen figures as normal columns
SELECT unique_id, year,
       figures->>'district_name_census'          AS district,
       (figures->>'population_census')::numeric   AS population,
       (figures->>'home_deliveries_hmis')::numeric AS home_deliveries
FROM dashboard_master WHERE survey_id = 5;

-- one value per line (handy for searching a figure name)
SELECT unique_id, year, f.key AS figure, f.value
FROM dashboard_master, jsonb_each(figures) AS f
WHERE survey_id = 5 AND f.key LIKE '%deliver%';

-- which figures a survey has
SELECT DISTINCT jsonb_object_keys(figures) FROM dashboard_master WHERE survey_id = 5 ORDER BY 1;
```

These examples go in `docs/` (a short "Reading the merged tables" note) and in CLAUDE.md.

## 11. Moving existing data

The move happens inside the migration itself (user, 2026-12-11: "I won't remember what needs to be
made on server"), so `alembic upgrade head` is the only step on any server.

1. **Migration `d7a3c51e9f20` (hand-written; Alembic's autogenerate ignores `dashboard_*`):**
   - checks every `unique_id` / `state_id` in the old tables is a number (production holds them
     as text, `"101.0"`); a value that isn't stops the migration before anything is touched;
   - renames each old table to `<table>_wide_old` and creates the new one (§6);
   - copies survey by survey (rows without a `survey_id` are skipped and counted: no screen can
     show them), reads each survey back and compares it with the old rows (§12), printing one
     line per survey;
   - drops the old tables once every survey matched.
   Any problem raises, and Alembic's one transaction (Postgres DDL included) leaves the database
   exactly as it was. The packing rules are copied into the migration, not imported, so later
   changes to the app can't change what it does.
2. **Undo:** `alembic downgrade -1` rebuilds the wide tables from the bundle the same way
   (checked per survey; refused past 1,590 figures, Postgres's limit less the address columns).
3. **Production:** deploy the code, then `alembic upgrade head`, as for every migration. Stopping
   the server first is advised; a merge started during the move waits on the table lock.
4. **New code against the old shape** (migration not applied yet): the store checks the table's
   shape once per process and refuses with "apply migration d7a3c51e9f20: alembic upgrade head"
   instead of reading wrong data. No dual-read code.
5. `migrate_sqlite_to_postgres.py`: unchanged. It copies the app's own tables and `ds_*` tables
   only, and never copied `dashboard_*` (nor `census_*` / `hmis_*`), so the bundle doesn't touch it.

## 12. Tests and checks

- **Parity (the main check):** for every survey, the old table's rows (empty columns dropped)
  equal `store.read`'s frame: same columns, same values, same types. Run by the migration and as
  a unit test on a hand-made frame with numbers, text, empty cells, NaN and a 63-byte name.
- **Same answers before and after** for a test survey with Census + HMIS + Website and one with
  Website only: `/dashboard-report/summary`, `POST /dashboards/{id}/view`, `/kpi/aggregate`,
  `/kpi/dashboard`, Nima's query view tables, Auto refresh snapshots.
- **No limit:** a merge bringing 2,000 new figures succeeds and leaves other surveys untouched.
- **Row readers:** paging, filters on an address column and on a figure, `order_by` both kinds,
  a figure only another survey has (no rows), an unknown name (refused), `columns` stable across
  pages; `GET /datasets/{id}/rows` on a merge card; both CSV exports.
- **dashboard_state:** live-feed state values read back the same; Nima's `state_figures` unchanged.
- **Old shape:** new code against an unmigrated table refuses with the message in §11.6.
- The full test suite passes (it runs on SQLite: the store must work there too).

## 13. Left to the builder

Exact function signatures, JSON-vs-JSONB per dialect, extra indexes (a GIN index on `figures` is
not needed at today's sizes), the migration's batching, the bulk insert method, and how the
shape check is cached.
