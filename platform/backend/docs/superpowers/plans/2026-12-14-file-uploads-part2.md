# File uploads, part 2 (merge and everything after it) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Uploaded tables (part 1) merge into `dashboard_master` as `upload_<table>_<indicator>` figures and are used everywhere Website figures are (Dashboard, PDF reports, KPIs, Nima, Auto refresh), treated the same way but always told apart.

**Architecture:** One small, model-free module, `app/modules/merging/figure_kinds.py`, becomes the single source of truth for "a figure from a table someone gave us": its kind (Website or upload), prefix, group label, place columns, stable-key kind and Nima table name. The ~30 places that test `startswith("web_")`, `== "Website"` or the `web_*` place columns ask it instead. The merge join is generalised over part 1's `TableFamily`, so one code path loads Website and uploaded tables.

**Tech Stack:** Python 3.10, FastAPI, SQLAlchemy 2.0, pandas, DuckDB (Nima's query view).

**Spec:** `docs/superpowers/specs/2026-12-14-file-uploads-design.md` §9, §10, §11 (part 2). Requires part 1 (`docs/superpowers/plans/2026-12-14-file-uploads-part1.md`) built: `upload_*` tables, `family.TableFamily` / `WEB` / `UPLOAD`, `upload_warehouse.service.list_tables`.

## Global Constraints

- Same as part 1: never run alembic upgrade; no Co-Authored-By lines; no push; `test_main`; no `app/static/ui/` in these commits; no worktrees; `venv/bin/python -m pytest`.
- Names (spec §9): figures `upload_<table slug>_<indicator>` with `web_column`'s slug and 63-character rule; place columns `upload_state_name`, `upload_district_name`, `upload_state_id`, `upload_district_id`; figure group `"Uploaded file"` (Hindi `"अपलोड की गई फ़ाइल"`); stable key kind `upload:<table external_id>:<field>`; Nima view table `uploads`; KPI source block names the file.
- Website behaviour and answers unchanged: every existing test passes untouched (except where a test asserts the old helper names it replaces).
- No reader may treat an uploaded figure as Census, HMIS or "other": a missed case must fail a test, not give a number.
- Merge needs two sources; an uploaded table counts as one (spec §9 "How many sources").
- Uploaded tables are district-level only (spec §3): nothing goes to `dashboard_state`.

## Review Focus

1. **A Website table and an uploaded table with the same internal id number** (`web_tables.id == upload_tables.id`): rate pairing and derived-rate figure ids must not treat them as one table. Test added in Task 4.
2. **An uploaded figure in `/kpi/aggregate` or the Dashboard's explorer**: summed once per district per year, never over every row and year. Test added in Task 3.
3. **Districts only an upload has** (no Census, HMIS or Website row): they get their state and district, so state totals and filters include them. Test added in Task 3.
4. **A Website table and an uploaded table with the same name**: `web_x_…` and `upload_x_…` columns, both kept, labels distinct. Test added in Task 2.
5. **A meaning or setting stored for a Website figure** is never applied to an uploaded figure (and the reverse), including after a rename. Test added in Task 5.

---

### Task 1: `figure_kinds`, the single rule

**Files:**
- Create: `app/modules/merging/figure_kinds.py`
- Modify: `app/modules/web_warehouse/family.py` (`TableFamily.figures: TableKind`; `WEB.figures = WEB_KIND`, `UPLOAD.figures = UPLOAD_KIND`)
- Test: `tests/merging/test_figure_kinds.py`

**Interfaces:**
- Produces (no database or model imports):
  - `@dataclass(frozen=True) class TableKind: key: str; prefix: str; group: str; key_kind: str; view_table: str; state_name: str; district_name: str; state_id: str; district_id: str` with property `place_columns -> tuple[str, ...]`.
  - `WEB_KIND = TableKind("web", "web_", "Website", "web", "web", "web_state_name", "web_district_name", "web_state_id", "web_district_id")`; `UPLOAD_KIND = TableKind("upload", "upload_", "Uploaded file", "upload", "uploads", "upload_state_name", "upload_district_name", "upload_state_id", "upload_district_id")`; `KINDS = (WEB_KIND, UPLOAD_KIND)`.
  - `kind_of(column: str) -> TableKind | None` (prefix match); `is_place_column(column) -> bool`; `is_table_figure(column) -> bool` (a kind, not a place column); `kind_of_group(group: str | None) -> TableKind | None`; `is_table_group(group) -> bool`; `PLACE_COLUMNS: frozenset[str]`; `STATE_NAME_COLUMNS` / `DISTRICT_NAME_COLUMNS: tuple[str, ...]` (Website first).
  - `table_column(kind: TableKind, table_name: str, indicator: str) -> str` (today's `web_column` body with `kind.prefix`); `merged_column(kind, table_name, indicator) -> str` (snake_case of it). `web_join.web_column` / `merged_column` stay as thin Website wrappers (callers unchanged).

- [ ] **Step 1: Write the failing tests:**

```python
def test_kinds_by_prefix():
    assert kind_of("web_beds_total") is WEB_KIND and kind_of("upload_beds_total") is UPLOAD_KIND
    assert kind_of("beds_hmis") is None and kind_of("population_census") is None
def test_place_columns_are_not_figures():
    assert not is_table_figure("upload_state_name") and is_place_column("web_district_id")
    assert is_table_figure("upload_district_data_beds")
def test_groups():
    assert kind_of_group("Uploaded file") is UPLOAD_KIND and is_table_group("Website")
    assert not is_table_group("HMIS")
def test_table_column_matches_web_column():
    assert table_column(WEB_KIND, "NFHS-5 district", "anc_4") == web_join.web_column("NFHS-5 district", "anc_4")
    assert table_column(UPLOAD_KIND, "NFHS-5 district", "anc_4").startswith("upload_nfhs_5_district_")
def test_long_names_cut_to_63():   # 200-char table name: len <= 63, two indicators give different names
```

- [ ] **Step 2: Run them to make sure they fail.** Run: `venv/bin/python -m pytest tests/merging/test_figure_kinds.py -q -p no:warnings`. Expected: FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Write `figure_kinds.py`; make `web_join.web_column` / `merged_column` call it; add `figures` to `TableFamily`.**
- [ ] **Step 4: Run the new tests and the merge tests.** Run: `venv/bin/python -m pytest tests/merging tests/web_warehouse -q -p no:warnings`. Expected: all pass.
- [ ] **Step 5: Commit.**

```bash
git add app/modules/merging/figure_kinds.py app/modules/merging/web_join.py app/modules/web_warehouse/family.py tests/merging/test_figure_kinds.py
git commit -m "feat(merging): one rule for figures from Website and uploaded tables"
```

### Task 2: Merge takes `upload_tables`

**Files:**
- Modify: `app/modules/merging/web_join.py` (`load_table_frames`), `app/modules/merging/run.py` (`_join_with_web`, `run_merge`), `app/modules/merging/schemas.py` (`upload_tables`), `app/modules/merging/router.py` (docs only)
- Test: `tests/merging/test_merge_uploads.py`

**Interfaces:**
- Consumes: Task 1; part 1 `family.WEB` / `UPLOAD`, `upload_master` rows.
- Produces:
  - `web_join.load_table_frames(db, survey_id: int, table_ids: list[str], family: TableFamily) -> tuple[list[pd.DataFrame], pd.DataFrame]`: today's `load_web_frames` body over `family.table` / `family.master` / `family.id_column`, columns via `figure_kinds.table_column(family.figures, …)`, place frame columns `family.figures.place_columns`; feed handling only for `WEB`; errors name the kind ("Uploaded table 'x' has no master rows; rebuild its master first."). `load_web_frames(db, survey_id, ids)` = `load_table_frames(..., WEB)` (kept).
  - `join_with_web(census, hmis, web, places=None)` → `places` accepts a list of place frames (one per kind), each left-merged on `unique_id`; the report line counts "N Website table name(s), M uploaded table name(s)".
  - `MergeRequest.upload_tables: list[str] | None` (needs `survey_id`, validator message `"upload_tables needs survey_id."`); description names `/warehouse/upload/tables` and `upload_<table>_<indicator>`.
  - `run_merge`: the district join runs when `web_tables` or `upload_tables` is given; sources = warehouses + Website frames + upload frames; the two-source rule message becomes `"Merging needs at least two sources; survey {s} has {warehouses or 'no warehouse'}, {w} Website table name(s) and {u} uploaded table name(s) ticked."`; the result's source list adds `"upload"` when any.

- [ ] **Step 1: Write the failing tests** (part 1's helpers save an uploaded table and build its master):

```python
def test_census_plus_upload_merges(db):        # upload_<table>_<indicator> in load_dashboard; joined on district + year
def test_two_uploaded_tables_merge(db):
def test_one_uploaded_table_alone_refused(db): # MergeRequestError with "1 uploaded table name(s) ticked"
def test_web_and_upload_same_name(db):         # Review Focus 4: both columns present, distinct, values correct
def test_upload_only_districts_have_places(db):# upload_state_name / upload_district_name filled for them
def test_upload_tables_need_survey():          # MergeRequest(upload_tables=["x"]) -> validation error message
def test_unknown_upload_table_refused(db):     # "Uploaded table 'x' is not part of survey s."
def test_nothing_in_dashboard_state(db):       # an upload-only merge writes no dashboard_state rows
```

- [ ] **Step 2: Run them to make sure they fail.** Run: `venv/bin/python -m pytest tests/merging/test_merge_uploads.py -q -p no:warnings`. Expected: FAIL.
- [ ] **Step 3: Generalise the loader, the join and the run; extend the schema.**
- [ ] **Step 4: Run the merge, Website merge and live-feed tests.** Run: `venv/bin/python -m pytest tests/merging tests/web_warehouse tests/live_feeds tests/workflows/test_merge_safety.py -q -p no:warnings`. Expected: all pass.
- [ ] **Step 5: Commit.**

```bash
git add app/modules/merging/ tests/merging/test_merge_uploads.py
git commit -m "feat(merging): merge uploaded tables as upload_ figures"
```

### Task 3: Counting and places: KPIs, explorer, analytics, frame, refresh metrics, Nima's aggregate tool

**Files:**
- Modify: `app/modules/kpi/aggregation.py` (`is_web` → `figure_kinds.is_table_figure`, `frame_for`), `app/modules/kpi/service.py` (sources: one per kind, `with_web_dimensions` → both kinds' place columns, `with_web_time_slices` → both), `app/modules/kpi/explorer.py` (no change if sources carry `prefix`; verify), `app/modules/analytics/service.py:48`, `app/modules/dashboard_report/frame.py:76-77,138`, `app/modules/workflows/etl/metrics.py:32,144`, `app/modules/merging/store.py` (`figure_order`: `upload_` right after `web_`), `app/modules/agent/capabilities/etl/tools.py:459,480,482`, `app/modules/agent/capabilities/etl/indexing.py:25,33`
- Test: `tests/kpi/test_upload_figures.py`

**Interfaces:**
- Consumes: Task 1 helpers. Produces no new names; every listed site asks `figure_kinds`.
- `kpi/service`: an upload source `{"prefix": "upload_", "place_key": ["unique_id"], "time": ["year"], "label": "Uploaded file"}` added beside `WEB_SOURCE` when the frame has upload figures (the KPI source block names the file through Task 4's table info).

- [ ] **Step 1: Write the failing tests:**

```python
def test_aggregate_counts_upload_once_per_district_year(db):  # Review Focus 2: upload value 5 for Patna 2019-2020 sits
                                                             # on 2 HMIS period rows -> /kpi/aggregate sum == 5
def test_upload_only_district_in_state_totals(db):           # Review Focus 3: Gaya only in the upload -> state Bihar
                                                             # total includes it; dashboard filters list Gaya
def test_frame_prepare_reads_upload_places():                # frame.prepare: state/district from upload_* when no other
def test_refresh_metrics_include_upload_figures():           # compute_metric_rows: source "web"-like rows for upload_ figures,
                                                             # upload_state_name not a metric
def test_analytics_time_column_for_upload():                 # _time_columns("upload_x") == ["year"]
def test_store_figure_order_upload_after_web():
def test_nima_aggregate_tool_one_year_at_a_time(db):         # tools aggregate on an upload_ column is per year
def test_indexing_skips_upload_places():                     # upload_state_name not indexed as a measure; base "upload"
```

- [ ] **Step 2: Run them to make sure they fail.** Run: `venv/bin/python -m pytest tests/kpi/test_upload_figures.py -q -p no:warnings`. Expected: FAIL.
- [ ] **Step 3: Replace each listed check with the `figure_kinds` helper.**
- [ ] **Step 4: Run the KPI, dashboard-report, workflows and agent tests.** Run: `venv/bin/python -m pytest tests/kpi tests/dashboard_report tests/test_dashboard_report.py tests/workflows tests/agent -q -p no:warnings`. Expected: all pass.
- [ ] **Step 5: Commit.**

```bash
git add app/modules/kpi app/modules/analytics app/modules/dashboard_report/frame.py app/modules/workflows/etl/metrics.py app/modules/merging/store.py app/modules/agent/capabilities/etl/tools.py app/modules/agent/capabilities/etl/indexing.py tests/kpi/test_upload_figures.py
git commit -m "feat(uploads): uploaded figures counted once per district per year everywhere"
```

### Task 4: Dashboard and PDF reports: group, labels, rates, notes

**Files:**
- Modify: `app/modules/dashboard_report/figures.py` (`group_of`, `_skip`, `_web_figure` → `_table_figure(kind, …)`, labels strip `kind.prefix`, `_pairable`, `derived_rates` ids, every `group == "Website"`), `app/modules/dashboard_report/webinfo.py` (`table_info` for both kinds), `app/modules/dashboard_report/summary.py:235,420`, `app/modules/dashboard_report/service.py:55-63`, `app/modules/dashboard_report/pdf.py:515`, `app/modules/dashboard_report/i18n.py:149`, `app/modules/dashboard_report/added_kpis.py:76-91`, `app/modules/dashboard/trust.py:84`, `app/modules/dashboard/service.py:279,307-311`, `app/modules/kpi/suggestions.py:109`, `app/modules/upload_warehouse/unmatched.py` (new: unmatched places from `upload_tables.match_summary`)
- Test: `tests/dashboard_report/test_upload_figures.py`

**Interfaces:**
- Consumes: Task 1; part 1 `UploadTable`, `UploadMaster`.
- Produces:
  - `webinfo.TableInfo` (today's `WebInfo` plus `kind: str`); `webinfo.table_info(db, survey_id, columns) -> dict[str, TableInfo]` for both kinds (upload: `site = f"upload:{table.file_name}"`, `undated` from its year, `admin_kind` None); `web_info` kept as the Website-only wrapper.
  - `figures.Figure` keeps its fields; for table figures `table_id` becomes `f"{kind}:{id}"` (string), so `_pairable` (same `table_id`, or same `site` + `undated` / `period_type`) never pairs across kinds or files, and `derived_rates` ids `rate_{formula}__{kind}:{id}` stay unique.
  - `figures.group_of(column) -> str`: `figure_kinds.kind_of(column).group` for table figures.
  - `upload_warehouse.unmatched.unmatched_places(db, survey_id) -> list[str]`; `dashboard_report/service` and `dashboard/service` notes use both sources.
  - i18n: `"Uploaded file": "अपलोड की गई फ़ाइल"`; PDF Census-2011 match note printed when `meta.sources` has either table group.

- [ ] **Step 1: Write the failing tests:**

```python
def test_uploaded_figure_group_and_label(db):    # Figure.group == "Uploaded file"; label "<table> · <figure>" without "upload_"
def test_meta_sources_name_both(db):             # /dashboards/{s}/view meta.sources has "Website" and "Uploaded file"
def test_rates_pair_only_within_one_file(db):    # two counts in one uploaded file -> a derived rate; one count each in
                                                 # two files -> none; upload count + website count -> none
def test_same_integer_ids_do_not_pair(db):       # Review Focus 1: force web_tables.id == upload_tables.id -> no rate,
                                                 # distinct derived-rate ids
def test_pdf_notes_name_the_file(db):            # report summary notes mention "Uploaded file district_data.xlsx";
                                                 # unmatched uploaded places listed
def test_hindi_group_label():                    # i18n of "Uploaded file"
def test_suggestions_pairing_uses_kind(db):      # kpi/suggestions allowed() refuses an upload/website pair
```

- [ ] **Step 2: Run them to make sure they fail.** Run: `venv/bin/python -m pytest tests/dashboard_report/test_upload_figures.py -q -p no:warnings`. Expected: FAIL.
- [ ] **Step 3: Make the listed changes.**
- [ ] **Step 4: Run the dashboard, report and KPI tests.** Run: `venv/bin/python -m pytest tests/dashboard tests/dashboard_report tests/test_dashboard_report.py tests/test_derived_rates.py tests/test_webinfo_figures.py tests/kpi -q -p no:warnings`. Expected: all pass.
- [ ] **Step 5: Commit.**

```bash
git add app/modules/dashboard_report app/modules/dashboard app/modules/kpi/suggestions.py app/modules/upload_warehouse/unmatched.py tests/dashboard_report/test_upload_figures.py
git commit -m "feat(uploads): Dashboard and reports show uploaded figures as their own source"
```

### Task 5: Stable keys and meanings

**Files:**
- Modify: `app/modules/dashboard/meaning.py` (`stable_key`, `web_fields` → `table_fields`, `current_*`, `record_*`), `app/modules/dashboard/prepare.py:118-126,151,183,196-205`, `app/modules/dashboard/config.py:85-86` (verify), `app/modules/dashboard_report/added_kpis.py:58,103-105`, `app/modules/kpi/suggestions.py:259-261,315-316,379`, `app/modules/merging/web_join.py` (`column_labels` for both kinds)
- Test: `tests/dashboard/test_upload_keys.py`

**Interfaces:**
- Produces:
  - `meaning.table_fields(db, survey_id) -> dict[str, str]`: merged column → `"<key_kind>:<table external_id>:<field>"` for both kinds (recorded after each merge in `dash_column_keys`, then current names); `web_fields` kept as a wrapper returning the `web:` entries only where callers need Website-only.
  - `meaning.stable_key(figure, fields)`: `fields[figure.id]` when present (already carries `web:` / `upload:`); derived rates `rate:<concept>:<kind>:<external>`.
  - `added_kpis` / `suggestions`: a key is a table key when it starts with `web:` or `upload:`.
  - `web_join.column_labels(db, survey_id, columns)` covers uploaded tables (`<table> · <figure>`).

- [ ] **Step 1: Write the failing tests:**

```python
def test_upload_figure_key_survives_rename(db):  # hide an uploaded figure (PATCH config); rename its table (part 1 PATCH);
                                                 # merge again -> still hidden
def test_web_meaning_never_on_upload(db):        # Review Focus 5: a Website and an uploaded table sharing external-id text
                                                 # pattern and field name; a person's label on the Website figure does not
                                                 # reach the uploaded one (and the reverse)
def test_keys_recorded_after_merge(db):          # dash_column_keys has "upload:<id>:<field>" entries
def test_added_kpi_on_upload_figure(db):         # an added KPI on an uploaded figure resolves after a rename
```

- [ ] **Step 2: Run them to make sure they fail.** Run: `venv/bin/python -m pytest tests/dashboard/test_upload_keys.py -q -p no:warnings`. Expected: FAIL.
- [ ] **Step 3: Make the listed changes.**
- [ ] **Step 4: Run the dashboard and KPI tests.** Run: `venv/bin/python -m pytest tests/dashboard tests/kpi tests/dashboard_report -q -p no:warnings`. Expected: all pass.
- [ ] **Step 5: Commit.**

```bash
git add app/modules/dashboard app/modules/dashboard_report/added_kpis.py app/modules/kpi/suggestions.py app/modules/merging/web_join.py tests/dashboard/test_upload_keys.py
git commit -m "feat(uploads): stable keys and meanings for uploaded figures"
```

### Task 6: Nima's `uploads` table

**Files:**
- Modify: `app/modules/agent/query/view.py` (`BASE`, `_table_of`, pairs, builder `uploads()`, `names()`, frames, flags/breaks, `get_view`), `app/modules/agent/query/checks.py:283,297,327,568-580`, `app/modules/agent/query/hygiene.py:108`, `app/modules/agent/query/engine.py:158`, `app/modules/agent/capabilities/etl/query_prompt.py:50,63,205-210,244`, `app/modules/agent/capabilities/etl/query_tools.py:166`, `app/modules/agent/capabilities/etl/tools.py:170,204`, `app/modules/agent/capabilities/etl/prompt.py:23`
- Test: `tests/agent/query/test_upload_view.py`

**Interfaces:**
- Produces: view table `uploads` (district × year: `PLACE_COLUMNS + ["year"]` + uploaded figures), described in `describe_data` as "figures from uploaded files"; every rule for `web` (one year per aggregate, districts table, flags, breaks, coverage cautions, small bases) applies to `uploads` (a module-level `TABLE_FIGURE_TABLES = ("web", "uploads")` in `view.py`, used by `checks` / `hygiene`); `tools._source_of` returns `"upload"` for the group; the prompt's examples mention `uploads`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_view_has_uploads_table(db):          # get_view(...).tables["uploads"] has the figure, district_id, year
def test_web_table_has_no_upload_figures(db):
def test_aggregate_over_years_refused(db):    # run_query "SELECT SUM(x) FROM uploads" across two years -> the web-table
                                              # year rule refuses it; with WHERE year = '2019-2020' it runs
def test_describe_data_labels_source(db):     # describe_data lists the figure under "uploaded files"
def test_flagged_values_rule(db):             # an upload % over 100 needs <flag> IS NULL in rankings, as for web
```

- [ ] **Step 2: Run them to make sure they fail.** Run: `venv/bin/python -m pytest tests/agent/query/test_upload_view.py -q -p no:warnings`. Expected: FAIL.
- [ ] **Step 3: Make the listed changes.**
- [ ] **Step 4: Run every agent test.** Run: `venv/bin/python -m pytest tests/agent -q -p no:warnings`. Expected: all pass.
- [ ] **Step 5: Commit.**

```bash
git add app/modules/agent tests/agent/query/test_upload_view.py
git commit -m "feat(agent): Nima reads uploaded figures from their own uploads table"
```

### Task 7: Auto refresh carries uploaded tables

**Files:**
- Modify: `app/modules/workflows/etl/steps.py:144-147` (merge request adds `upload_tables`), `app/modules/workflows/etl/config.py:134-140` (the two-source rule moves to `validate.py`, where the survey's tables can be counted), `app/modules/workflows/etl/validate.py` (counts mergeable uploaded tables), `app/modules/workflows/etl/report.py:273` (section "Uploaded files (not refreshed)"), `app/modules/agent/capabilities/etl/sample.py` (spec §10 answer for an uploaded source is not needed: uploads are not sources; verify nothing reaches it)
- Test: `tests/workflows/test_refresh_uploads.py`

**Interfaces:**
- Produces: `steps.merge` sends `upload_tables = [t["upload_table_id"] for t in upload_warehouse.service.list_tables(db, survey_id) if t["mergeable"]]`; `validate.validate_against_db` raises the existing "A dashboard needs at least two sources" message (now also counting uploaded tables) instead of the config model; the report lists uploaded tables by name and file under "Uploaded files (not refreshed)".

- [ ] **Step 1: Write the failing tests:**

```python
def test_refresh_merge_keeps_uploaded_figures(db):  # a run's merge step request has upload_tables; after the run the
                                                    # dashboard still has the upload_ figures
def test_hmis_plus_upload_is_enough(db):            # a refresh with one HMIS source and one uploaded table validates
def test_one_source_still_refused(db):              # one HMIS source, no uploads -> the two-sources message
def test_report_lists_uploaded_files(db):           # run report has "Uploaded files (not refreshed)" with the file name
def test_uploads_never_fetched(db):                 # no fetch step touches upload tables (no request for them)
```

- [ ] **Step 2: Run them to make sure they fail.** Run: `venv/bin/python -m pytest tests/workflows/test_refresh_uploads.py -q -p no:warnings`. Expected: FAIL.
- [ ] **Step 3: Make the listed changes.**
- [ ] **Step 4: Run every workflow test.** Run: `venv/bin/python -m pytest tests/workflows -q -p no:warnings`. Expected: all pass.
- [ ] **Step 5: Commit.**

```bash
git add app/modules/workflows tests/workflows/test_refresh_uploads.py
git commit -m "feat(workflows): Auto refresh merges uploaded tables and lists them"
```

### Task 8: End to end, same answers, docs

**Files:**
- Test: `tests/uploads/test_end_to_end.py`
- Modify: `tests/merging/test_same_answers.py` (the padding includes 50 `upload_other_table_<n>` names), `CLAUDE.md` (uploads section: merge, names, group, Nima table, Auto refresh), spec status line

**Interfaces:** none new.

- [ ] **Step 1: Write the test:** one survey with Census + HMIS + one Website table + two uploaded tables (one file, two sheets) through Save → Clean → master → Merge; then `POST /dashboards/{s}/view` (uploaded figures with group "Uploaded file"), `POST /dashboard-report/summary` (notes name the file), `/kpi/aggregate` on an uploaded figure (per district per year), `get_view(db, s).tables["uploads"]`, and a refresh run's merge. Plus the same-answers check with the wider padding.
- [ ] **Step 2: Run it.** Run: `venv/bin/python -m pytest tests/uploads/test_end_to_end.py tests/merging/test_same_answers.py -q -p no:warnings`. Expected: pass (fix any reader it shows to be missed, with a test in that reader's own file).
- [ ] **Step 3: Update CLAUDE.md and the spec status ("parts 1–2 built").**
- [ ] **Step 4: Run the full suite.** Run: `venv/bin/python -m pytest -q -p no:warnings`. Expected: all pass.
- [ ] **Step 5: Commit.**

```bash
git add tests/uploads/test_end_to_end.py tests/merging/test_same_answers.py CLAUDE.md docs/superpowers/specs/2026-12-14-file-uploads-design.md
git commit -m "test(uploads): end to end from upload to Dashboard, reports, KPIs and Nima"
```
