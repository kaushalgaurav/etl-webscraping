# Clean quality score Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every Clean (Census, HMIS, Website table) measures the data before and after, returns a 0–100 score with four checks, and saves it so Fetched Data can show it later.

**Architecture:** One pure scoring module (`cleaning/quality.py`) counts cells, numbers, rows and places on a frame; counts add up across HMIS datasets; a score is built from before/after counts. Each `build_clean` measures, adds `quality` to its reply and records a `clean_scores` row. A GET endpoint and the Website tables list read the latest.

**Tech Stack:** pandas, SQLAlchemy 2 ORM, Alembic, FastAPI, pytest (SQLite).

**Spec:** `docs/superpowers/specs/2026-12-04-clean-quality-score-design.md`

## Global Constraints

- Blanks and `cleaning.NULL_LIKE` placeholders are empty on both sides.
- Number column = numeric dtype, or text where ≥90% of filled values parse once `,` and `%` are removed.
- Score = round(mean of the checks that apply on **both** sides); a check that applies on one side only is shown, not averaged.
- No migration is applied; the migration follows head `42103d6f5bfb`.
- Missing `clean_scores` table: Clean still returns the score; saving is skipped with a warning.
- Census/HMIS Clean without `survey_id` saves nothing. Web tables always save under their own survey.

## Review Focus

- HMIS clean over many datasets: counts must add up, not average per dataset (test: two datasets of different sizes).
- Empty frame / no number columns / no place columns → check is `None`, score still computed from the rest.
- Missing table (migration not applied) must not fail Clean.
- Live feed clean with no new snapshot records nothing.
- Census/HMIS: measuring must not change what is written to the clean layer (existing tests keep passing).

---

### Task 1: Scoring module

**Files:** Create `app/modules/cleaning/quality.py`; Test `tests/cleaning/test_quality.py`

**Interfaces (produces):**
- `Counts` dataclass: `cells, filled, number_cells, readable, rows, duplicates: int`, `places: dict[tuple, bool]`; `add(other) -> Counts`.
- `measure(df, places: Callable[[DataFrame], dict[tuple,bool]] | None = None) -> Counts`
- `score(before: Counts, after: Counts) -> dict` → `{before, after, change, rows_before, rows_after, checks: {filled|numbers|unique|places: {label, before, after, …}}}` (`unique` adds `removed`, `places` adds `unrecognised`).
- `district_places(df, state_col, district_col, default_state=None)` helper for census/web.

Tests: filled ignores `NA`/`-`; numbers readable 0% for `"1,234"` text, 100% for floats; unique counts duplicates; places; check `None` when no number columns and score averages the rest; `Counts.add` sums.

### Task 2: Table, migration, record/read

**Files:** Create `app/models/clean_score.py`, `alembic/versions/<rev>_clean_scores.py`; Modify `app/models/__init__.py`; add `record(...)`, `latest(...)` to `quality.py`.

`CleanScore(WebTableBase, Base)`, `clean_scores`: `partner_id` (default Nimbli), `survey_id`, `connector` (String 16), `web_table_id` (FK web_tables.id, nullable, index), `score_before`, `score_after`, `checks` JSON, `rows_before`, `rows_after`.
- `record(db, connector, survey_id, quality, web_table_id=None) -> None` (skip when survey None or table missing; commits).
- `history(db, connector, survey_id, web_table_id=None, limit=10) -> list[dict]`.

Tests: record + history round trip; record with table dropped logs and returns.

### Task 3: Census and HMIS build_clean

Measure each dataset's group before `clean_dataframe` and the cleaned frame after (census: before `_resolve_geography`; HMIS: raw group before resolve, cleaned frame limited to the raw's columns). Add counts, `quality` in reply, `record`.
Tests (`tests/cleaning/test_warehouse_quality.py`): seed `census_raw` with a duplicate row and `"NA"` cells → reply quality shows unique 75→100 and a saved row; HMIS two datasets summed.

### Task 4: Website build_clean

Table kind: before = rebuilt frame minus `row_number`; after = cleaned frame with value slots through `parse_number`; places via state/district (total rows skipped). Feed kind: only new rows; nothing new → no record. Per-table `quality` in the reply's `tables[]`; `list_tables` gains `quality` (latest).
Tests in `tests/web_warehouse/test_quality.py`.

### Task 5: Endpoint, docs, test UI

`GET /warehouse/{connector}/quality?survey_id=&table=&limit=` → `{latest, history}`. Docstrings on clean + new route describe the fields for the Laravel team. Test UI: show `quality` after Clean and in the Cleaning column. CLAUDE.md bullet.
