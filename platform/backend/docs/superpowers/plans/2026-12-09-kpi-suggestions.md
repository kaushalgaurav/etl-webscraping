# Suggested KPIs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Admins add KPIs by picking from up to 10 checked suggestions (gpt-oss picks figure pairs, our code checks and computes); an added KPI is a Dashboard figure everywhere; all KPI model calls move to gpt-oss and run as background jobs.

**Architecture:** New table `dash_kpis` (suggested/added rows). New module `app/modules/kpi/suggestions.py` (candidates, prompt, checks, store) run by job `kpi_suggest`. `dashboard_report.service.load_context` appends added KPIs as `Figure(added=True)`; `dashboard.context.cache_key` includes the added set so the Dashboard and Nima's query view reload. `kpi/dynamic.py` and `kpi/claude_client.py` call `app/llm`; `/kpi/generate` and `POST /kpi` become jobs `kpi_generate` / `kpi_prompt`.

**Tech Stack:** FastAPI, SQLAlchemy + Alembic, pandas, `app/llm` (gpt-oss, `json_reply`), pytest with `FakeLlm`.

**Spec:** `docs/superpowers/specs/2026-12-09-kpi-suggestions-design.md`

## Global Constraints

- Never apply migrations; generate one and report its file + command.
- `app/llm` only; never `response_format`; tests inject `FakeLlm` via `llm.client.set_client`.
- The model never produces a number; all values from `summary.scope_values`.
- Suggestion = `numerator ÷ denominator × scale`, scale ∈ {1, 100, 1000, 100000}; pairs per spec §5.1.
- Up to 10 kept, never padded; ×100 share ≤ 100; ≥ 3 places with a value; denominator total > 0.
- Added KPIs: id `kpi_<32 hex>`, `added=True`, `derived=False`, skipped by `default_cards` / `default_headline`; max 30 per survey.
- Daily shared token limit → 429 with Nima's wording on all three KPI calls.
- Editing `.py` reloads the user's server: no job running before edits.

## Review Focus

- Survey with HMIS + Website in different years: a Website ÷ Website pair is checked at the latest period both have (Task 3 test `test_pair_checked_at_its_own_period`).
- Model returns ids not in the list, a repeat of an existing figure, a share over 100, or junk JSON: dropped/counted, never 500 (Task 3 tests).
- Added KPI's columns gone after a re-merge: Dashboard/Nima/reports skip it; `/kpi/dashboard` row `available: false` with reason (Task 4 test `test_added_kpi_missing_columns`).
- Migration not applied: suggestion/add endpoints 503; Dashboard unaffected (Task 4 test `test_without_table`).
- Adding a KPI doesn't change default cards/headline (Task 4 test `test_added_not_in_defaults`).

---

### Task 1: model + migration
Files: `app/models/dashboard.py` (`DashKpi`), `app/models/__init__.py`, `alembic/versions/<rev>_dash_kpis.py` (autogenerate, then trimmed to this table only).
- [ ] Columns per spec §5.3 (+ `numerator_key`, `denominator_key`).
- [ ] `alembic revision --autogenerate -m "dash_kpis"`; read it; keep only `dash_kpis`.

### Task 2: gpt-oss for Auto-generate and Ask, as jobs
Files: `app/modules/kpi/dynamic.py`, `app/modules/kpi/claude_client.py` (renamed role: `prompt_client`, keeps models), `app/modules/kpi/router.py`, `app/modules/kpi/jobs.py` (new: run functions), `app/modules/jobs/service.py` (dispatch `kpi_generate`, `kpi_prompt`, `kpi_suggest`), `app/modules/agent/limits.py` (`check_tokens(db)`), tests `tests/kpi/test_kpi_jobs.py`.
- [ ] Tests: FakeLlm reply → job result has computed kpis; unknown column rejected; LlmUnavailable → job failed with Nima's wording; token limit reached → 429 before queueing.
- [ ] `POST /kpi` and `POST /kpi/generate` return 202 `{job_id, status}`; result = the old response body.

### Task 3: suggestions
Files: `app/modules/kpi/suggestions.py`, router endpoints (`POST/GET /kpi/suggestions`, `POST /kpi/added`, `DELETE /kpi/added/{id}`), tests `tests/kpi/test_suggestions.py` (uses `tests/dashboard/helpers.context()`).
- Interfaces: `candidates(ctx) -> list[Figure]`; `view_for(ctx, num, den) -> (Slice, place|None)`; `evaluate(ctx, proposal, existing_pairs) -> dict | None (reason)`; `run(db, survey_id, job_id) -> dict`.
- [ ] Tests: allowed/refused pairs; duplicate of named/derived/added pair dropped; share > 100 dropped; < 3 places dropped; keeps ≤ 10 in model order; new run replaces `suggested`, keeps `added`; add only by stored id; 409 twice / past 30; delete.

### Task 4: added KPIs in the Dashboard
Files: `dashboard_report/figures.py` (`Figure.added`, public, defaults skip), `dashboard_report/service.py` (append), `dashboard/meaning.py` (stable_key), `dashboard/context.py` (cache key), `dashboard/prepare.py` (skip added), `kpi/router.py` `/kpi/dashboard` `added` rows; tests `tests/kpi/test_added_dashboard.py`.
- [ ] Tests: added KPI in `/dashboards/{id}/figures` and usable as `indicator` in `/view` with the same value as `/kpi/dashboard`; not in defaults; missing columns; without table; cache reload after add/delete.

### Task 5: docs, real-model check, commit
- [ ] Frontend guide Part C; CLAUDE.md; `.env.example`; test portal (own commit).
- [ ] Run Auto-generate + suggestions on surveys 101/102 against the real model (if the key works); report counts.
- [ ] Full test suite; commit (feature) + commit (ui).
