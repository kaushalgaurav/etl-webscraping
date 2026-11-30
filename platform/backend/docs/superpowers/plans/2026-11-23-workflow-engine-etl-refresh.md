# Workflow Engine + ETL Refresh Implementation Plan (Plan 1 of 2)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A survey's ETL flow (fetch → clean/master → merge → KPIs → checks → snapshot → report → notify) runs by itself on a daily/weekly schedule, with every run recorded and KPI history kept.

**Architecture:** A generic workflow engine (`app/modules/workflows/`) owns workflows, runs, step records, a scheduler thread, its own 1-thread worker pool, metric snapshots, threshold checks, notifications and a PDF builder. The ETL refresh is the first registered workflow type (`app/modules/workflows/etl/`); its steps call the existing services directly. Later, `monitoring` registers as another type on the same engine. No LLM in this plan (Plan 2 adds the agent and the model-written report summary).

**Tech Stack:** FastAPI, SQLAlchemy 2 (Mapped), Pydantic v2, pandas, reportlab, pytest. Python via `venv/bin/python` in `platform/backend/`.

**Spec:** `docs/superpowers/specs/2026-11-23-etl-agent-design.md` (§6, §7, §8, §10, §11, §15, §16). Plan 2 (agent) covers §9, §12 and the report's model summary.

## Global Constraints

- All commands run from `platform/backend/`. Tests: `venv/bin/python -m pytest <path> -v`.
- **Never apply migrations.** Generate with `venv/bin/alembic revision --autogenerate -m "<msg>"`, read the file, and report its path plus `venv/bin/alembic upgrade head` to the user.
- **Commits only with the user's go-ahead** at execution time; the commit steps below mark where they go.
- The model never produces a number; nothing in this plan calls a model.
- Every KPI aggregation goes through existing code (`kpi/indicators.py`, `kpi/aggregation.py`); never sum census columns over HMIS rows yourself.
- Snapshots are stored **per period, never summed across periods**; headlines use the **latest single period**.
- New tables carry `partner_id: int | None` (nullable, indexed, no FK — the partners table lives elsewhere). Filtering is strict: `partner_id=None` matches only NULL rows (helper `partner_filter(column, partner_id)` in `app/modules/workflows/scope.py`). No `default_partner_id` setting.
- Timezone for schedules: `Asia/Kolkata`. Default schedule times are spread over 01:00–05:00 IST.
- Workflow runs use their **own** `ThreadPoolExecutor(max_workers=1, thread_name_prefix="workflow")`, never the existing 2-worker jobs pool.
- A failed or partial refresh must never replace `dashboard_master` with worse data: merge only when its inputs rebuilt cleanly; `run_merge` already refuses before clearing.
- Engine modules (`workflows/*.py` outside `etl/`) must not import from `workflows/etl/` or name ETL concepts.
- Ids: `String(16)` via `app.models.common.new_id` (same as `Job`), except `metric_snapshots.id` (autoincrement Integer).

## Review Focus

1. **A survey with only one warehouse source and no website table** (merge needs ≥2): saving the workflow must be refused with a clear message, not fail at 2 AM every night. Test in Task 5 (`test_config_rejects_single_source`).
2. **Server restart mid-run, then the next tick**: the run is marked `interrupted`, the workflow is not stuck as "in progress", and the next slot runs once. Test in Task 3 (`test_reap_marks_interrupted_and_allows_new_run`).
3. **"Run now" pressed twice**: the second press gets 409, not a second concurrent run. Test in Task 14 (`test_run_now_twice_conflicts`).
4. **The scheduler waking exactly at the slot time, or after hours of downtime**: no double run at the same instant, one catch-up run, not one per missed slot. Tests in Task 4 (`test_next_run_after_exact_slot_moves_forward`, `test_tick_catch_up_runs_once`).
5. **First-ever run (no previous run) and KPI values that are missing**: checks, diff and report say "first refresh" and show "—" for missing values, never 0. Tests in Task 11 (`test_compare_first_run`) and Task 12 (`test_report_first_run_and_missing_values`).

---

## File Structure

```
app/models/workflow.py                 Workflow, WorkflowRun, WorkflowStep, MetricSnapshot, Notification
app/modules/workflows/__init__.py
app/modules/workflows/registry.py      Step, WorkflowType, register(), get_type()
app/modules/workflows/context.py       RunContext, StepResult
app/modules/workflows/runner.py        start_run(), execute_run(), reap_interrupted_runs(), pool
app/modules/workflows/scheduler.py     next_run_after(), default_slot(), tick(), start(), stop()
app/modules/workflows/snapshots.py     MetricRow, write_snapshots(), load_run_frame(), query()
app/modules/workflows/checks.py        compare_runs(), count_drops()
app/modules/workflows/notifications.py notify(), list_for(), mark_read()
app/modules/workflows/report_pdf.py    ReportTable, ReportSection, build_pdf()
app/modules/workflows/service.py       create/update/get workflow (validation, version, next_run_at)
app/modules/workflows/schemas.py       API request/response models
app/modules/workflows/router.py        /workflows, /notifications endpoints
app/modules/workflows/etl/__init__.py  registers the "etl_refresh" type
app/modules/workflows/etl/config.py    EtlConfig and parts; connector_for()
app/modules/workflows/etl/adopt.py     draft_from_history()
app/modules/workflows/etl/fetch.py     SourceOutcome, fetch_source() (census/csv/api + dispatch)
app/modules/workflows/etl/hmis_refresh.py  refresh_recent_years()
app/modules/workflows/etl/web_refresh.py   refresh_web_source()
app/modules/workflows/etl/metrics.py   period_slices(), compute_metric_rows()
app/modules/workflows/etl/diff.py      build_diff()
app/modules/workflows/etl/report.py    build_sections(), summary_text()
app/modules/workflows/etl/steps.py     the step functions + STEPS tuple
Modify: app/models/__init__.py, app/core/config.py, app/main.py, app/routes/__init__.py, tests/conftest.py
Tests:  tests/workflows/test_*.py  (one file per task, named below)
```

---

### Task 1: Tables and settings

**Files:**
- Create: `app/models/workflow.py`
- Modify: `app/models/__init__.py` (export the five models), `app/core/config.py` (settings below), `tests/conftest.py` (env line below)
- Test: `tests/workflows/__init__.py`, `tests/workflows/test_models.py`

**Interfaces:**
- Produces (columns are the contract for every later task):
  - `Workflow`: `id`, `type: str(32)`, `partner_id: int|None` (index), `survey_id: int|None` (index), `name: str`, `config: JSON`, `schedule: JSON` (`{"kind": "daily"|"weekly"|"manual", "time": "HH:MM", "weekday": 0-6|None}`), `next_run_at: datetime|None` (index), `enabled: bool=True`, `version: int=1`, `source_state: JSON={}` (per-source `{key: {"last_fetched_at": iso, "last_status": str}}`), `created_at`, `updated_at`. Unique `(partner_id, type, survey_id)`.
  - `WorkflowRun`: `id`, `workflow_id` FK, `workflow_version: int`, `trigger: str(16)` (`schedule|manual`), `status: str(16)` (`queued|running|succeeded|partial|failed|interrupted|skipped`), `state: JSON={}`, `summary: JSON|None`, `report_path: Text|None`, `error: Text|None`, `created_at`, `started_at`, `finished_at`.
  - `WorkflowStep`: `id`, `run_id` FK (index), `position: int`, `name: str(64)`, `status: str(16)`, `result: JSON|None`, `warnings: JSON=[]`, `error: Text|None`, `started_at`, `finished_at`.
  - `MetricSnapshot`: `id: Integer autoincrement`, `run_id` FK (index), `workflow_id: str(16)` (index), `metric_key: str(128)`, `metric_name: Text`, `group_level: str(16)` (`india|state|district|<other>`), `group_key: str(128)|None`, `group_label: Text|None`, `period: str(32)`, `period_order: int`, `value: Float|None`, `unit: str(32)|None`, `source: str(32)`, `flags: JSON|None`. Composite index `(workflow_id, metric_key, group_level, period)`.
  - `Notification`: `id`, `partner_id`, `user_id: str(64)|None` (None = everyone in the partner), `kind: str(32)`, `title: Text`, `body: Text`, `link: JSON|None`, `read_at: datetime|None`, `created_at`.
  - Settings (env prefix `PLATFORM_`): `workflow_scheduler_enabled: bool = True`, `workflow_tick_seconds: int = 60`, `workflow_timezone: str = "Asia/Kolkata"`, `reports_dir: Path = EXPORTS_DIR / "reports"`.
  - `tests/conftest.py` sets `os.environ["PLATFORM_WORKFLOW_SCHEDULER_ENABLED"] = "false"` beside the other env lines.

- [ ] **Step 1: Write the failing test**

```python
def test_workflow_rows_round_trip(db):
    wf = Workflow(type="etl_refresh", partner_id=None, survey_id=7, name="S7",
                  config={}, schedule={"kind": "manual", "time": None, "weekday": None})
    db.add(wf); db.commit()
    run = WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="manual", status="queued")
    db.add(run); db.commit()
    db.add(MetricSnapshot(run_id=run.id, workflow_id=wf.id, metric_key="KPI-01",
                          metric_name="Total Population", group_level="india",
                          period="all", period_order=0, value=None, source="dashboard"))
    db.commit()
    assert db.get(Workflow, wf.id).source_state == {}
    assert db.query(MetricSnapshot).one().value is None

def test_one_workflow_per_type_per_survey(db):
    ...two Workflow rows with same (partner_id, type, survey_id) -> pytest.raises(IntegrityError)
```

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/workflows/test_models.py -v`. Expected: FAIL (ImportError).
- [ ] **Step 3: Implement** the models and settings exactly as listed.
- [ ] **Step 4: Run** the test. Expected: PASS. Also run `venv/bin/python -m pytest -q` (whole suite still passes).
- [ ] **Step 5: Generate the migration** `venv/bin/alembic revision --autogenerate -m "workflow engine tables"`. Open it; it must create only the five tables and their indexes (no drops). Do **not** run `upgrade`. Note its path for the final report.
- [ ] **Step 6: Commit** `feat(workflows): tables for workflows, runs, steps, snapshots, notifications`

---

### Task 2: Engine registry and run context

**Files:**
- Create: `app/modules/workflows/__init__.py`, `registry.py`, `context.py`
- Test: `tests/workflows/test_registry.py`

**Interfaces:**
- Produces:
  - `StepResult` (dataclass): `status: Literal["succeeded","partial","failed","skipped"]`, `result: dict = {}`, `warnings: list[str] = []`, `error: str | None = None`.
  - `RunContext` (dataclass): `db: Session`, `workflow: Workflow`, `run: WorkflowRun`, `config: BaseModel` (validated), `state: dict` (shared between steps; saved to `run.state` at the end), `previous_run: WorkflowRun | None` (latest earlier run of this workflow with status `succeeded`/`partial`), `steps_so_far: list[tuple[str, StepResult]]`, `progress: Callable[[str], None]`; method `status_so_far() -> str` using the run-status rule in Task 3.
  - `Step` (frozen dataclass): `name: str`, `fn: Callable[[RunContext], StepResult]`, `on_failure: Literal["stop","continue"] = "stop"`, `always: bool = False` (runs even after a stop).
  - `WorkflowType` (frozen dataclass): `name: str`, `config_model: type[BaseModel]`, `steps: tuple[Step, ...]`.
  - `register(wt: WorkflowType) -> None` (re-registering the same name replaces it), `get_type(name: str) -> WorkflowType` (raises `UnknownWorkflowType(KeyError)`), `registered() -> list[str]`.

- [ ] **Step 1: Write the failing tests** `test_register_and_get`, `test_unknown_type_raises`, `test_status_so_far` (steps `[succeeded, partial]` → `"partial"`; `[succeeded, failed(stop)]` → `"failed"`).
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/workflows/test_registry.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Registry is a module-level dict. Run-status rule (shared with Task 3), as a function `overall_status(results: list[tuple[Step, StepResult]]) -> str`: any failed step whose `on_failure == "stop"` → `failed`; else any `failed` or `partial` → `partial`; else `succeeded` (all-`skipped` counts as `succeeded`).
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(workflows): type registry and run context`

---

### Task 3: Runner and its worker pool

**Files:**
- Create: `app/modules/workflows/runner.py`
- Test: `tests/workflows/test_runner.py` (registers a fake type `"test_flow"` with simple step functions)

**Interfaces:**
- Consumes: Task 1 models, Task 2 `get_type`, `RunContext`, `StepResult`, `overall_status`.
- Produces:
  - `class RunInProgress(Exception)`.
  - `start_run(db, workflow_id: str, trigger: str, *, submit: bool = True) -> WorkflowRun`: if a run of this workflow is `queued`/`running`: for `trigger="schedule"` record a run with status `skipped` and return it; for `manual` raise `RunInProgress`. Otherwise create a `queued` run with `workflow_version = workflow.version` and, when `submit`, hand `execute_run(run.id)` to the pool.
  - `execute_run(run_id: str) -> None`: opens its own `SessionLocal()`, never raises. Validates `workflow.config` with the type's `config_model`, finds `previous_run`, then runs steps in order: writes a `WorkflowStep` row per step (position, timings, result, warnings, error). A step that raises becomes `StepResult("failed", error=str(exc))`. After a `failed`+`stop` step, remaining steps are recorded `skipped` unless `always=True`. Ends with `run.status = overall_status(...)`, `run.state = ctx.state`, `finished_at`. Config invalid → run `failed` with the validation message, no steps.
  - `reap_interrupted_runs(db) -> int`: runs left `queued`/`running` → `interrupted`, `error="Interrupted: the server restarted while this run was going."`.
  - `shutdown() -> None` (cancel pending futures).

- [ ] **Step 1: Write the failing tests**

```python
def test_steps_run_in_order_and_are_recorded(db): ...   # 3 succeeding steps -> run "succeeded", 3 step rows, positions 0..2
def test_stop_failure_skips_rest_but_runs_always_steps(db): ...
    # steps: ok, boom(raises, stop), later(normal), report(always=True)
    # -> run "failed"; statuses ["succeeded","failed","skipped","succeeded"]; boom.error contains the exception text
def test_continue_failure_gives_partial(db): ...
def test_manual_run_while_running_raises(db): ...       # existing run status "running" -> pytest.raises(RunInProgress)
def test_scheduled_run_while_running_is_skipped(db): ... # returns run with status "skipped"
def test_reap_marks_interrupted_and_allows_new_run(db):  # Review Focus 2
    # a "running" run -> reap -> "interrupted"; start_run(..., "manual", submit=False) now succeeds
def test_invalid_config_fails_run_without_steps(db): ...
```
Call `execute_run(run.id)` directly in tests (`submit=False`), not through the pool.

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/workflows/test_runner.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Pool: `_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="workflow")`. `progress` writes the latest message to `run.state["progress"]` and commits under a `threading.Lock`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(workflows): runner with step records, failure policy, reaper`

---

### Task 4: Scheduler

**Files:**
- Create: `app/modules/workflows/scheduler.py`
- Test: `tests/workflows/test_scheduler.py`

**Interfaces:**
- Consumes: `runner.start_run`.
- Produces:
  - `next_run_after(schedule: dict, after: datetime) -> datetime | None`: in `settings.workflow_timezone`; `manual` → None; `daily` → the next `time` strictly after `after`; `weekly` → the next `weekday` (0 = Monday) at `time` strictly after `after`. Returns aware UTC.
  - `default_slot(workflow_id: str) -> str`: `"HH:MM"` between 01:00 and 04:59 IST, from a stable hash of the id (`int(hashlib.sha1(id).hexdigest(), 16) % 240` minutes after 01:00).
  - `tick(db, now: datetime) -> list[str]` (run ids started): for each `enabled` workflow with `next_run_at <= now`, claim it with a conditional `UPDATE workflows SET next_run_at=:new WHERE id=:id AND next_run_at=:old` (skip if 0 rows changed), where `new = next_run_after(schedule, now)` (computed from **now**, so downtime gives one catch-up run), then `start_run(db, id, "schedule")`.
  - `start() -> None` / `stop() -> None`: a daemon thread looping `tick(SessionLocal(), utcnow())` every `settings.workflow_tick_seconds`, waiting on a `threading.Event` so `stop()` returns promptly. `start()` is a no-op when `settings.workflow_scheduler_enabled` is false.

- [ ] **Step 1: Write the failing tests**

```python
IST = ZoneInfo("Asia/Kolkata")
def test_daily_next_slot():
    after = datetime(2026, 11, 23, 1, 0, tzinfo=IST)
    assert next_run_after({"kind": "daily", "time": "02:30", "weekday": None}, after) == datetime(2026, 11, 23, 2, 30, tzinfo=IST)
def test_next_run_after_exact_slot_moves_forward():          # Review Focus 4
    at = datetime(2026, 11, 23, 2, 30, tzinfo=IST)
    assert next_run_after({"kind": "daily", "time": "02:30", "weekday": None}, at) == at + timedelta(days=1)
def test_weekly_next_slot(): ...                             # Monday 2026-11-23 10:00, weekday=2 at 03:00 -> Wed 2026-11-25 03:00 IST
def test_manual_has_no_next(): ...
def test_default_slot_in_window():
    for wid in ("a1", "b2", "c3", "zz"):
        h, m = map(int, default_slot(wid).split(":")); assert 1 <= h <= 4
def test_tick_catch_up_runs_once(db, monkeypatch):           # Review Focus 4
    # next_run_at = now - 3 days, daily; monkeypatch runner submit to no-op
    # tick(now) -> 1 run; second tick(now) -> 0 runs; next_run_at > now
def test_tick_ignores_disabled_and_manual(db): ...
```

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/workflows/test_scheduler.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** with `zoneinfo.ZoneInfo`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(workflows): scheduler with claim-and-advance and catch-up`

---

### Task 5: ETL config model

**Files:**
- Create: `app/modules/workflows/etl/__init__.py` (empty for now), `app/modules/workflows/etl/config.py`
- Test: `tests/workflows/test_etl_config.py`

**Interfaces:**
- Produces:
  - `FetchSource(BaseModel)`: `kind: Literal["fetch"] = "fetch"`, `key: str`, `label: str`, `request: dict` (validated by building `app.modules.ingestion.schemas.FetchRequest(**request)`; its `survey_id` must equal the config's), `refresh: Literal["once","every_run","recent_years"]`, `recent_years: int = 2` (1–5; only meaningful for HMIS).
  - `WebTableMapping(BaseModel)`: `locator: dict`, `name: str`, `place_column: str|None`, `state_name: str|None`, `state_column: str|None`, `year: str|None`, `year_column: str|None`, `indicator_column: str|None`, `columns: list[str]|None` (what `importer._check_item` reads).
  - `WebSource(BaseModel)`: `kind: Literal["web"] = "web"`, `key`, `label`, `page_url: str`, `render: Literal["auto","always","never"] = "auto"`, `tables: list[WebTableMapping]` (≥1), `refresh: Literal["once","every_run"] = "once"`.
  - `MergeSettings`: `connectors: list[Literal["census","hmis"]] | None = None`, `name: str | None = None`.
  - `KpiSettings`: `dashboard_cards: bool = True`, `template_themes: list[str] = []`, `web_indicators: bool = True`, `district_periods: int = 2` (how many latest periods get district-level rows).
  - `ReportSettings`: `enabled: bool = True`, `headline_count: int = 8`, `movers: int = 3`.
  - `CheckSettings`: `row_drop_pct: float = 20`, `kpi_jump_pct: float = 25`.
  - `EtlConfig`: `survey_id: int`, `sources: list[Annotated[FetchSource | WebSource, Field(discriminator="kind")]]`, `merge`, `kpis`, `report`, `checks` (all with defaults). Validators: source keys unique; HMIS `refresh` must be `recent_years` or `once`; **mergeability**: distinct warehouses among sources (`connector_for`) + (1 if any WebSource) must be ≥ 2, else `ValueError("A dashboard needs at least two sources to merge (e.g. Census + HMIS, or HMIS + a website table). This survey has: <list>.")`.
  - `connector_for(request: dict) -> Literal["census","hmis"] | None`: by host, `censusindia.gov.in` → census, `hmis.mohfw.gov.in` → hmis, else None (a `ds_<id>` source; fetched and cleaned but not merged).

- [ ] **Step 1: Write the failing tests** `test_valid_census_hmis_config`, `test_config_rejects_single_source` (Review Focus 1: census only → `ValidationError` whose message contains "at least two sources"), `test_hmis_every_run_rejected`, `test_duplicate_keys_rejected`, `test_survey_id_mismatch_rejected`, `test_hmis_plus_web_is_mergeable`.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/workflows/test_etl_config.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(etl-workflow): config model with refresh policies and merge check`

---

### Task 6: Adopt a survey from its history

**Files:**
- Create: `app/modules/workflows/etl/adopt.py`
- Test: `tests/workflows/test_etl_adopt.py`

**Interfaces:**
- Consumes: `Job`, `Dataset`, `WebTable` models; Task 5 config.
- Produces:
  - `class NothingToAdopt(ValueError)`.
  - `draft_from_history(db, survey_id: int) -> tuple[EtlConfig, dict]` returning the config and a `source_state` dict. Reads `Job` rows with `job_type in ("fetch", "hmis_crawl")`, `status == "succeeded"`, `result["request"]["survey_id"] == survey_id` (filter in Python; JSON operators differ between SQLite and Postgres). **Skips crawl children** (`request.get("replace_survey") is False`). Dedupe key: `host|path|level|state|district|url` (newest job wins). Policies: Census → `once`; HMIS → `recent_years` (2); anything else → `every_run`. Website: `WebTable` rows for the survey grouped by `page_url` → one `WebSource` (`refresh="once"`), one mapping per table (from its `source_locator`, `name`, `place_column`, `state_name`, `state_column`, `year`, `year_column`, `indicator_column`, `kept_columns`→`columns`). `source_state[key] = {"last_fetched_at": job.finished_at.isoformat(), "last_status": "fetched"}`. Raises `NothingToAdopt` when no sources are found. Mergeability errors from `EtlConfig` propagate unchanged.

- [ ] **Step 1: Write the failing tests** (insert `Job` rows with realistic `result.request` payloads, as the fetch job writes them): `test_adopts_census_and_hmis_crawl` (2 sources; policies `once`/`recent_years`; HMIS crawl children ignored), `test_newest_job_wins_per_source`, `test_adopts_web_tables_grouped_by_page`, `test_other_surveys_ignored`, `test_nothing_found_raises`.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/workflows/test_etl_adopt.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(etl-workflow): draft a workflow from a survey's past fetches`

---

### Task 7: Fetching sources (Census / CSV / API, and dispatch)

**Files:**
- Create: `app/modules/workflows/etl/fetch.py`
- Test: `tests/workflows/test_etl_fetch.py`

**Interfaces:**
- Consumes: `app.modules.ingestion.service` imported as `ingestion_service` (module import, so tests monkeypatch `ingestion_service.run_fetch`); Task 8 `refresh_recent_years`, Task 9 `refresh_web_source` (imported inside `fetch_source` to avoid cycles).
- Produces:
  - `SourceOutcome` (dataclass): `key: str`, `status: Literal["fetched","skipped","failed","needs_review"]`, `connector: str | None` (`census|hmis|web|None`), `rows: int = 0`, `dataset_ids: list[str] = []`, `warnings: list[str] = []`, `error: str | None = None`.
  - `is_due(source, source_state: dict) -> bool`: `once` → due only if `source_state.get(key, {}).get("last_status") != "fetched"`; others → True.
  - `fetch_source(db, survey_id: int, source: FetchSource | WebSource, progress) -> SourceOutcome`: routes HMIS `recent_years` → `refresh_recent_years`, WebSource → `refresh_web_source`, everything else → `ingestion_service.run_fetch(db, source.request, progress)`. A raised exception, a `dataset.error`, or non-empty `summary["failed_chunks"]` → `failed` with the message. Never raises.

- [ ] **Step 1: Write the failing tests** `test_once_source_not_due_after_fetch`, `test_census_fetch_ok` (monkeypatched `run_fetch` returns a stub dataset with `row_count=640`, `error=None` → `fetched`, rows 640, connector `census`), `test_fetch_exception_becomes_failed`, `test_failed_chunks_become_failed`.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/workflows/test_etl_fetch.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(etl-workflow): fetch one source with refresh policy`

---

### Task 8: HMIS: re-pull recent years, replacing one year at a time

**Files:**
- Create: `app/modules/workflows/etl/hmis_refresh.py`
- Test: `tests/workflows/test_etl_hmis_refresh.py`

**Interfaces:**
- Consumes: `hmis_reports.plan_branches`, `hmis_reports.source_ref`, `hmis_reports.ROOT/BASE/DEFAULT_REPORT_TYPE`, `ingestion_service.run_fetch`, `hmis_schema.RAW`, `hmis_schema.DATASET_COL`, `Dataset`, `Job`.
- Produces:
  - `delete_dataset_rows(db, table: str, dataset_ids: list[str]) -> int`: deletes rows of a shared layer table whose dataset column is in the list.
  - `refresh_recent_years(db, survey_id: int, request: dict, years: int, progress) -> SourceOutcome`.

  Algorithm (the "replace one year" path the spec requires; new data lands first, old data is deleted only after success):
  1. `branches = plan_branches(request.get("path") or ROOT, request.get("batch_by") or "year", report_type=request.get("report_type", DEFAULT_REPORT_TYPE), last_years=years)`.
  2. For each branch: `ref = source_ref(branch["path"], request.get("file_pattern"))`; `old_ids` = ids of `Dataset` rows with `connector == "hmis_reports"`, this `survey_id`, `source_ref == ref`.
  3. `dataset, summary = run_fetch(db, {"type": "api", "url": request.get("url") or BASE, "path": branch["path"], "name": branch["name"], "survey_id": survey_id, "replace_survey": False, "file_pattern": ..., "max_files_per_chunk": ...}, progress)`.
  4. Branch failed (`dataset.error` or `failed_chunks` or exception) → delete the **new** dataset's rows (`delete_dataset_rows(db, RAW, [dataset.id])` when a dataset exists), keep old rows, record the error.
  5. Branch ok → `delete_dataset_rows(db, RAW, old_ids)`, append `"superseded by <new id>"` to each old dataset's `notes`, and insert a `Job(job_type="fetch", status="succeeded", dataset_id=dataset.id, result={"request": <payload>, "by_workflow": True}, finished_at=now)`, so the portal's own incremental crawl recognises the year as ingested.
  6. Outcome: all branches ok → `fetched`; some failed → `failed` if none succeeded, else `fetched` with warnings naming the failed branches; `connector="hmis"`.

- [ ] **Step 1: Write the failing tests** (monkeypatch `plan_branches` to return 2 branches and `run_fetch` to append fake rows to `hmis_raw` under a new `Dataset`): `test_success_replaces_old_year_rows` (old dataset rows gone, new present, a succeeded `Job` exists for the new dataset), `test_failed_branch_keeps_old_rows` (old rows still present, new partial rows removed, outcome warning names the branch), `test_all_branches_failed_is_failed`.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/workflows/test_etl_hmis_refresh.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Create `hmis_raw` in the test with the columns your fake rows use if the table does not exist yet (layer tables are created on first write, not by `create_all`).
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(etl-workflow): HMIS recent-year refresh that replaces a year only after success`

---

### Task 9: Website sources: re-scan and re-import with the saved mapping

**Files:**
- Create: `app/modules/workflows/etl/web_refresh.py`
- Test: `tests/workflows/test_etl_web_refresh.py`

**Interfaces:**
- Consumes: `scraping.service.create_scan`, `scraping.scan.run_scan`, `ScrapeFinding`, `scraping.importer.run_import`.
- Produces: `refresh_web_source(db, survey_id: int, source: WebSource, progress) -> SourceOutcome`.
  1. `scan = create_scan(db, source.page_url, include_files=True, render=source.render)`; `run_scan(db, scan.key, progress)`.
  2. Match each `WebTableMapping` to a finding of this scan whose `locator == mapping.locator`.
  3. Matched → item `{"finding_id": finding.key, "name": mapping.name, "place_column": ..., "state_name": ..., "state_column": ..., "year": ..., "year_column": ..., "indicator_column": ..., "columns": ...}`; call `run_import(db, scan.key, survey_id, items, progress)` once with all matched items (import replaces the same survey+page+locator+year, per CLAUDE.md).
  4. Outcome: all matched and imported → `fetched` (`connector="web"`); some unmatched → `needs_review` with a warning per unmatched table name ("the page changed; table '<name>' was not found"); scan/import exception or none matched → `failed`. An unsaved scan is left for the existing 24h expiry.

- [ ] **Step 1: Write the failing tests** (monkeypatch `create_scan`, `run_scan`, `run_import`; insert `ScrapeFinding` rows with locators): `test_all_tables_matched_and_imported`, `test_unmatched_table_needs_review` (import called with the matched item only), `test_scan_failure_is_failed`.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/workflows/test_etl_web_refresh.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(etl-workflow): refresh website tables from their saved mapping`

---

### Task 10: KPI metrics by period and level

**Files:**
- Create: `app/modules/workflows/snapshots.py`, `app/modules/workflows/etl/metrics.py`
- Test: `tests/workflows/test_snapshots.py`, `tests/workflows/test_etl_metrics.py`

**Interfaces:**
- Produces (engine, `snapshots.py`):
  - `MetricRow` (dataclass): `metric_key, metric_name, group_level, group_key, group_label, period, period_order, value, unit, source, flags=None`.
  - `write_snapshots(db, run: WorkflowRun, rows: list[MetricRow]) -> int` (bulk insert; NaN → None).
  - `load_run_frame(db, run_id: str) -> pd.DataFrame` (columns = `MetricRow` fields).
  - `query(db, workflow_id: str, *, metric_key=None, group_level=None, group_key=None, period=None, run_id=None, limit=1000) -> list[dict]` (defaults to the workflow's latest snapshotted run when `run_id` is None).
- Produces (ETL, `etl/metrics.py`):
  - `PERIOD_ORDER = ("MonthUpToJune", "UpToSeptember", "UpToDecember", "UpToMarch")` (HMIS values are cumulative year-to-date; never add periods together).
  - `period_slices(df) -> list[tuple[str, int, pd.DataFrame]]`: `(label, order, frame)`, oldest first. With `report_year` and `period` columns → one slice per pair, label `"2024-2025 UpToMarch"`, order = `year_start * 10 + PERIOD_ORDER.index(period)` (unknown period text → sorted after known ones of that year). Without them → `[("all", 0, df)]`.
  - `compute_metric_rows(df, settings: KpiSettings) -> list[MetricRow]`. Per slice: `dashboard_snapshot(slice)` → `india` rows (`metric_key` = `"KPI-01"`…, `source="dashboard"`, `flags={"available": bool, "reason": ..., "data_quality_flag": ...}`); grouped by `state_name_census` → `state` rows; only for the latest `settings.district_periods` slices, `dashboard_by_place(slice)` → `district` rows keyed by `unique_id`. `template_themes` → `indicators.compute(slice, themes)` → district rows (`source="template"`, key = `indicator_id`). `web_indicators` → each column where `aggregation.is_web(column)`: per value of the `year` column, `aggregation.total` over India and per state, and the district value, `source="web"`, `period` = that year (order = year start × 10 + 9).

  Verify on real merged data before relying on it: the period column names in `dashboard_master` after a merge that includes Website tables (`web_join` joins on a shared `year`). If `report_year`/`period` aren't there, slice on what is, and update `period_slices` and its test to match.

- [ ] **Step 1: Write the failing tests**

```python
def test_period_slices_ordered_and_never_combined():
    df = frame(rows for 2 districts x [("2023-2024","UpToMarch"), ("2024-2025","MonthUpToJune"), ("2024-2025","UpToMarch")])
    labels = [s[0] for s in period_slices(df)]
    assert labels == ["2023-2024 UpToMarch", "2024-2025 MonthUpToJune", "2024-2025 UpToMarch"]
    assert all(len(s[2]) == 2 for s in period_slices(df))
def test_census_population_not_multiplied_by_periods():
    # census total_population_both_sexes_census repeated on every period row; KPI-01 india value per slice == sum over districts once
def test_district_rows_only_for_latest_periods(): ...   # district_periods=1 -> district rows only for the newest slice
def test_unavailable_kpi_is_none_not_zero(): ...        # missing column -> value None, flags["available"] is False
def test_web_indicator_per_year(): ...
def test_write_and_query_snapshots(db): ...             # write 3 rows, query(metric_key=...) returns them; NaN stored as None
```
Build the test frames with the real column names from `app/constants/dashboard_kpis.py` (e.g. `total_population_both_sexes_census`).

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/workflows/test_snapshots.py tests/workflows/test_etl_metrics.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(workflows): metric snapshots; ETL KPIs per period and level`

---

### Task 11: Checks and "what changed"

**Files:**
- Create: `app/modules/workflows/checks.py`, `app/modules/workflows/etl/diff.py`
- Test: `tests/workflows/test_checks.py`, `tests/workflows/test_etl_diff.py`

**Interfaces:**
- Produces (engine, `checks.py`), each finding a dict `{"kind", "metric_key", "metric_name", "group_level", "group_key", "group_label", "period", "previous", "current", "change_pct"}`:
  - `compare_runs(current: pd.DataFrame, previous: pd.DataFrame | None, *, jump_pct: float, levels=("india", "state")) -> list[dict]`. Kinds: `jump` (same metric/group/period, both non-null, `abs(change) > jump_pct`), `became_unavailable` (previous non-null, current null), `new_period` (a period in current absent from previous, once per period), `fewer_groups` (distinct `district` group_keys dropped). `previous is None` → `[]`.
  - `count_drops(previous: dict[str, int], current: dict[str, int], *, drop_pct: float) -> list[dict]` (kind `row_drop`, `metric_key` = the source key).
- Produces (ETL, `etl/diff.py`):
  - `build_diff(ctx: RunContext, findings: list[dict]) -> dict`: `{"first_run": bool, "new_periods": [...], "latest_period": str|None, "sources": {"fetched": [...], "skipped": [...], "failed": [{"key","label","error","stale_since"}], "needs_review": [...]}, "kpi_changes": [top N india changes vs the previous run, same period], "findings": findings}`. `stale_since` = that source's `last_fetched_at` from `workflow.source_state`.

- [ ] **Step 1: Write the failing tests** `test_jump_flagged_over_threshold`, `test_small_change_not_flagged`, `test_became_unavailable`, `test_new_period_reported_once`, `test_compare_first_run` (Review Focus 5: `previous=None` → `[]`), `test_row_drop`, `test_diff_first_run_flag_and_failed_source_stale_since`.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/workflows/test_checks.py tests/workflows/test_etl_diff.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(workflows): threshold checks; ETL run diff`

---

### Task 12: PDF report

**Files:**
- Create: `app/modules/workflows/report_pdf.py`, `app/modules/workflows/etl/report.py`
- Test: `tests/workflows/test_report.py`

**Interfaces:**
- Produces (engine): `ReportTable(headers: list[str], rows: list[list[str]])`, `ReportSection(title: str, paragraphs: list[str], tables: list[ReportTable])`, `build_pdf(title: str, subtitle: str, sections: list[ReportSection]) -> bytes` (reportlab platypus, A4, the table style already used in `reports/service.py`, escape `<`, `&` in text).
- Produces (ETL):
  - `fmt(value, unit) -> str`: `None` → `"—"`; `%` → one decimal + `%`; counts → Indian digit grouping (`12,34,567`).
  - `summary_text(diff: dict) -> str`: code-built sentences, e.g. `"First refresh for this survey."` / `"New data: 2025-2026 UpToSeptember. 3 KPIs rose and 2 fell since the last refresh; the largest change was Institutional Deliveries (+6.2%). 1 source failed and is shown with its last good data: HMIS (since 16 Nov 2026)."` Plan 2 adds the model paragraph alongside this.
  - `build_sections(ctx: RunContext, diff: dict, frame: pd.DataFrame) -> list[ReportSection]`, in the order of spec §8: Header facts (survey, run date IST, pipeline version, coverage per source), What's new, Summary (`summary_text`), Headline KPIs (first `headline_count` available `KPI-*` at `india`, latest period: value, change since last refresh, change since previous period), Biggest movers (for those KPIs, top and bottom `movers` states by change vs previous period), Data issues (findings in plain words), Sources and timestamps. A failed run gets only Header, What's new and Data issues.

- [ ] **Step 1: Write the failing tests** `test_build_pdf_returns_pdf_bytes` (starts with `b"%PDF"`), `test_fmt_indian_grouping_and_missing` (`fmt(1234567, "persons") == "12,34,567"`, `fmt(None, "%") == "—"`), `test_summary_text_first_run`, `test_summary_text_mentions_failed_source_and_stale_date`, `test_report_first_run_and_missing_values` (Review Focus 5: sections built with no previous run say "first refresh"; a None KPI renders "—").
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/workflows/test_report.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(workflows): PDF builder; ETL refresh report`

---

### Task 13: ETL steps, type registration, notifications

**Files:**
- Create: `app/modules/workflows/notifications.py`, `app/modules/workflows/etl/steps.py`
- Modify: `app/modules/workflows/etl/__init__.py` (register the type on import)
- Test: `tests/workflows/test_notifications.py`, `tests/workflows/test_etl_run.py` (end to end with fakes)

**Interfaces:**
- Produces (engine): `notify(db, partner_id: int | None, kind: str, title: str, body: str, link: dict | None = None, user_id: str | None = None) -> Notification`; `list_for(db, partner_id: int | None, user_id: str | None, unread_only: bool = False, limit: int = 50) -> list[Notification]` (includes partner-wide rows); `mark_read(db, notification_id: str) -> None`.
- Produces (ETL `steps.py`), each `(ctx) -> StepResult`, and `STEPS` in this order and policy:

| Step | on_failure | always | Does |
|---|---|---|---|
| `fetch_sources` | continue | no | For each due source, `fetch_source`; skip not-due ones. Saves outcomes to `ctx.state["sources"]` and updates `workflow.source_state[key]` (`last_status`, and `last_fetched_at` when fetched). `partial` if any failed/needs_review, `failed` only if every due source failed. |
| `rebuild_layers` | continue | no | Connectors fetched OK this run, minus any connector with a failed source this run → `build_clean(db, survey_id=...)` + `build_master(db, survey_id=...)` from the census/hmis/web warehouse services. `ctx.state["rebuilt"] = [...]`. |
| `merge` | stop | no | If nothing was rebuilt and the survey already has `dashboard_master` rows → `skipped` ("no new data"). Else `run_merge(db, {"survey_id", "connectors": config.merge.connectors, "web_tables": <mergeable web table external ids from web_warehouse.list_tables>, "name": config.merge.name})`; `MergeRequestError` → `failed` with its message. Saves `ctx.state["merge_dataset_id"]`. |
| `compute_metrics` | stop | no | `survey.load_dashboard(db, survey_id)` → `compute_metric_rows` → `write_snapshots`. |
| `check` | continue | no | `compare_runs` vs `previous_run` snapshots + `count_drops` on source rows → `build_diff` → `run.summary = diff`. |
| `report` | continue | **yes** | If `config.report.enabled`: `build_sections` → `build_pdf` → write `settings.reports_dir / f"workflow_{workflow.id}_run_{run.id}.pdf"`; `run.report_path`. On a failed run, build the short report from what exists. |
| `notify` | continue | **yes** | `notify(org, kind=f"refresh_{ctx.status_so_far()}", title="Dashboard refresh <status>: <workflow.name>", body=summary_text(diff or {}), link={"workflow_id", "run_id"})`. |

  `etl/__init__.py`: `register(WorkflowType(name="etl_refresh", config_model=EtlConfig, steps=STEPS))`. `app/modules/workflows/__init__.py` imports `etl` so the type is registered whenever the engine is imported.

- [ ] **Step 1: Write the failing tests**

```python
def test_notify_and_list_org_wide(db): ...
def test_full_run_success(db, fake_services):
    # fake_services monkeypatches fetch_source, build_clean/build_master, run_merge, load_dashboard
    # (returns a small merged frame), so the real steps, snapshots, checks and report run
    # -> run "succeeded"; 7 step rows; snapshots written; report file exists; one notification "refresh_succeeded"
def test_failed_source_gives_partial_and_skips_its_rebuild(db, fake_services):
    # hmis fetch fails -> hmis not rebuilt, census rebuilt, merge runs, run "partial", report names HMIS as stale
def test_merge_failure_fails_run_but_reports_and_notifies(db, fake_services):
    # run_merge raises MergeRequestError -> "failed"; compute_metrics/check "skipped"; report + notify still ran
def test_nothing_new_skips_merge(db, fake_services): ...
def test_once_source_skipped_on_second_run(db, fake_services): ...
```

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/workflows/test_notifications.py tests/workflows/test_etl_run.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(etl-workflow): steps, registration, notifications`

---

### Task 14: Service, API and startup wiring

**Files:**
- Create: `app/modules/workflows/service.py`, `schemas.py`, `router.py`
- Modify: `app/routes/__init__.py` (include the router before `datasets_router`), `app/main.py` (lifespan: after `init_db()`, `reap_interrupted_runs` in a session, then `scheduler.start()`; on shutdown `scheduler.stop()` and `runner.shutdown()`)
- Test: `tests/workflows/test_api.py` (FastAPI `TestClient`; patch `runner.start_run`'s submit to no-op where a run would start)

**Interfaces:**
- Consumes: everything above.
- Produces (`service.py`):
  - `create_workflow(db, *, type: str, partner_id: int | None, survey_id: int | None, name: str, config: dict, schedule: dict, enabled: bool = True) -> Workflow`: validates config with the type's model (422 on error with the validator's message); fills a missing schedule `time` with `default_slot(id)`; sets `next_run_at = next_run_after(schedule, now)`; `IntegrityError` → `WorkflowExists`.
  - `update_workflow(db, workflow: Workflow, *, config=None, schedule=None, enabled=None, name=None) -> Workflow`: validates, bumps `version` when config changes, recomputes `next_run_at`.
  - `get_workflow(db, workflow_id: str, partner_id: str) -> Workflow` (404 when missing or another partner's).
- Produces (endpoints; every one takes optional `partner_id: int` as a query param, and filters by it with `partner_filter`):

| Method & path | Body / params | Returns |
|---|---|---|
| `POST /workflows/etl_refresh/adopt` | `survey_id` | `{"draft": {type, survey_id, name, config, schedule}, "source_state": {...}}` (not saved); 404 on `NothingToAdopt`; 422 on mergeability |
| `POST /workflows` | `{type, survey_id, name, config, schedule, enabled, source_state?}` | workflow (201); 409 if one exists |
| `GET /workflows` | `survey_id?`, `type?` | list |
| `GET /workflows/{id}` | | workflow + `last_run` + `current_merge_dataset_id` (from the latest run's `state`) |
| `PUT /workflows/{id}` | `{config?, schedule?, enabled?, name?}` | workflow |
| `POST /workflows/{id}/run` | | 202 `{run_id}`; **409** on `RunInProgress` |
| `GET /workflows/{id}/runs` | `limit=20` | runs, newest first |
| `GET /workflows/runs/{run_id}` | | run + ordered steps + `summary` |
| `GET /workflows/runs/{run_id}/report.pdf` | | file (404 when none) |
| `GET /workflows/{id}/snapshots` | `metric_key?`, `group_level?`, `group_key?`, `period?`, `run_id?` | `snapshots.query(...)` |
| `GET /notifications` | `user_id?`, `unread_only=false` | list |
| `POST /notifications/{id}/read` | | 204 |

- [ ] **Step 1: Write the failing tests** `test_adopt_then_create_then_get`, `test_create_rejects_single_source_422`, `test_create_twice_409`, `test_run_now_twice_conflicts` (Review Focus 3: first 202, second 409 while the first is `queued`), `test_other_org_gets_404`, `test_report_download_404_without_report`, `test_put_config_bumps_version_and_schedule_sets_next_run`.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/workflows/test_api.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests, then the whole suite `venv/bin/python -m pytest -q`. Expected: all PASS.
- [ ] **Step 5: Smoke check** (no real fetches): `PLATFORM_WORKFLOW_SCHEDULER_ENABLED=false venv/bin/python -m uvicorn app.main:app --port 8001` starts, and `/etl/docs` (or `/docs`) lists the `/workflows` endpoints. Stop the server.
- [ ] **Step 6: Update `CLAUDE.md`** with a short "Workflows (`modules/workflows/`)" section: engine vs `etl/`, own 1-thread pool, scheduler setting, snapshots per period, where reports go.
- [ ] **Step 7: Commit** `feat(workflows): API, startup wiring, docs`

---

## After Plan 1

Report to the user: the migration file path from Task 1 and the command `venv/bin/alembic upgrade head` (they apply it); that the portal team needs the endpoint list in Task 14 and the confirmation in spec §16.1; and that real-data verification of Task 10's period columns is the first thing to check on a real survey. Plan 2 (`2026-11-23-agent-core-etl-capability.md`) builds the chat agent on these endpoints' service functions.
