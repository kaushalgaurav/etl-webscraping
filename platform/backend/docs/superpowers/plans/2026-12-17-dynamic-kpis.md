# Dynamic KPIs page: implementation plan

> For agentic workers: run inline with superpowers:executing-plans (user's standing choice). Steps use `- [ ]`.

**Goal:** Dashboard KPIs and Template Indicators follow each survey's own data (any source); Compute stays as is.
**Architecture:** Build on the Dashboard's figure list (`dashboard.context.get_context`, `meaning.load`, `suggestions.views`); a new after-merge job matches the 227 template indicators to survey figures (rules, then assistant); matches stored in `dash_template_matches`.
**Tech stack:** FastAPI, SQLAlchemy, pandas, `app/llm` (`json_reply`, `FakeLlm` in tests), pytest.
**Spec:** `docs/superpowers/specs/2026-12-17-dynamic-kpis-design.md`

## Decisions this plan assumes (change before "start" if wrong)
- Year in an indicator name: match anyway, show `year_note` ("Template asks for 2019-20; this value is for 2023-24"); only a different survey round (NFHS-4 vs NFHS-5, Census 2011) blocks.
- Who corrects matches: anyone with edit access to the survey (`edit()`), like Merge / Add KPI.
- Values: `suggestions.views` fallback kept (latest period with a value; `scope_text` names it).
- No-unit indicators: unit kind read from the name; unknown kind matches only on a near-exact name.
- `survey_id` stays a query/body param (survey-from-note is a separate, API-wide follow-up).

## Global constraints
- No model at view time; the model sees names/units only, never values.
- Every roll-up through `kpi/aggregation.py` / `scope_values`; same number as the Dashboard.
- Website vs upload via `merging/figure_kinds.py`, never `startswith("web_")`.
- Migration generated only; user applies it. Missing table = recipes-only view + warning, PATCH 503.
- Each new route gets a `RULES` entry; commits without Claude attribution lines; stage only this work's files (predictive-estimates changes stay uncommitted); branch `feat/dynamic-kpis` in the same repo.

## Review focus
- Survey with nothing merged: every new endpoint 404, never 500 (test in Tasks 1, 6).
- Hidden figure (Configure) must not appear in indicators or key_figures (Task 1).
- Table renamed after a match/correction: match still found via stable key (Task 7).
- Figure gone after a re-merge: stored match shows `not_in_survey`, not a crash (Task 6).
- Assistant names an index out of range or a unit-conflicting pair: dropped silently (Task 5).

---

### Task 0: Spec catches up
- [ ] Add the five decisions above to the spec (§5.1 drop "views must be brought in line"; §5.4 round-only block + `year_note`; §5.4 unit-from-name; §5.7 `edit()`), commit.

### Task 1: Shared figure rows + `GET /kpi/indicators`
Files: create `app/modules/kpi/survey_figures.py`; modify `app/modules/kpi/router.py`, `app/core/access_rules.py`; test `tests/kpi/test_survey_figures.py`.
Produces: `source_text(f: Figure, info: dict[str, TableInfo]) -> str` ("Census 2011" | "HMIS" | "Website: <site>" | "Uploaded file: <name>"); `formula_text(f: Figure) -> str`; `figure_rows(db, survey_id: int, figures: list[Figure]) -> list[dict]` (fields per spec §5.1); `indicators(db, survey_id, theme: str|None, source: str|None) -> dict` = `{survey_id, themes: {name: count}, indicators: [...]}`.
- [ ] Tests (Website-only survey fixture as in `tests/kpi/test_added_dashboard.py`): every visible figure listed once; a hidden figure absent; `source` starts "Website: "; a card figure's `value` equals its card value from `POST /dashboards/{s}/view`; theme counts sum to row count; unknown survey → 404.
- [ ] Run, see fail; implement (hidden via `service.load_config` + `_visible`; values via `suggestions.views`, `scope_text`); route `GET /kpi/indicators` → `view()`; run pass; commit.

### Task 2: `key_figures` on `GET /kpi/dashboard`
Files: modify `survey_figures.py`, `router.py`; test `tests/kpi/test_key_figures.py`.
Produces: `key_figures(db, survey_id) -> list[dict]`: cards (`config.cards` else `figs.default_cards`) → other `named` → `derived` → `added`; each id once.
- [ ] Tests: order as above on a Census+HMIS survey; Website-only survey has non-empty `key_figures` all `available`; `kpis` and `added` responses unchanged (compare to a snapshot taken before the change).
- [ ] Fail → implement → pass → commit.

### Task 3: Match storage
Files: modify `app/models/dashboard.py` (+ `app/models/__init__.py`); create `app/modules/kpi/template_store.py`; generate migration `alembic revision --autogenerate -m "dash_template_matches"` (read it; do not apply); test `tests/kpi/test_template_store.py`.
Produces: model `DashTemplateMatch` (columns per spec §5.6, plus `year_note`); `Match` dataclass `(indicator_id, figure_key, how, evidence, year_note=None, fingerprint=None)`; `load(db, survey_id) -> list[DashTemplateMatch] | None` (None = table missing, warn once); `replace_auto(db, survey_id, matches: list[Match])` (rewrites rule/assistant rows, never person rows); `set_person(db, survey_id, indicator_id, figure_key: str | None, user: str | None)`; `clear_person(db, survey_id, indicator_id)`.
- [ ] Tests: `replace_auto` keeps person rows; `set_person(None)` stores a rejection; missing table → `load` None.
- [ ] Fail → implement → pass → commit.

### Task 4: Rule matching
Files: create `app/modules/kpi/template_match.py`; test `tests/kpi/test_template_rules.py`.
Produces: `unit_kind(text: str) -> str | None` ("pct" | "count" | "per" | None); `rounds(text) -> set[str]` (e.g. {"NFHS-5"}); `years(text) -> set[str]`; `clean_name(name) -> str`; `rule_ok(entry: dict, figure: Figure, info: dict[str, TableInfo]) -> bool` (unit + round check, shared with Task 5); `rule_matches(entries: list[dict], figures: list[Figure], labels: dict[str,str], info: dict[str, TableInfo]) -> list[Match]`.
- [ ] Tests: NFHS-5 "Percentage of Institutional births…" ↔ upload "Institutional births %" in file "NFHS-5 factsheet.xlsx" → match, evidence "same name and unit"; same figure never fills the NFHS-4 indicator; % indicator vs count figure → no match; "TB deaths HMIS (2019-20)" ↔ figure "TB deaths" with years 2023-2024 → match with `year_note`; unknown unit + loose name → no match; identity rows (State/District) never matched.
- [ ] Fail → implement → pass → commit.

### Task 5: Assistant step + job `kpi_template_match`
Files: modify `template_match.py`, `app/modules/jobs/service.py` (dispatch), `app/modules/dashboard/prepare.py` (`enqueue_after_merge`, own try/except, skip if queued), `router.py` (`POST /kpi/template/match` → 202, `edit()`); test `tests/kpi/test_template_job.py`.
Produces: `assistant_matches(entries, figures, labels, info) -> list[Match]` (one `json_reply` per ≤60 indicators, answers by index, each checked by `rule_ok(entry, figure, info) -> bool`); `run(db, survey_id, job_id=None) -> dict` `{rule, assistant, kept_person, unmatched}`.
- [ ] Tests (FakeLlm): valid pair stored `how=assistant`; out-of-range index and unit-conflicting pair dropped; no key → job succeeds, 0 assistant; person row untouched; unchanged fingerprints → no second model call; merge queues the job once.
- [ ] Fail → implement → pass → commit.

### Task 6: `GET /kpi/template`
Files: create `app/modules/kpi/template_view.py`; modify `router.py`, `access_rules.py`; test `tests/kpi/test_template_view.py`.
Produces: `template(db, survey_id, theme: str|None, coverage: str|None) -> dict` `{survey_id, summary: {theme: {coverage: n}}, indicators: [...]}`; `RECIPE_FIGURE: dict[str, str]` (recipe id → Dashboard figure id, e.g. population → KPI-01, literacy → KPI-03); recipes without one roll up via `aggregation`.
- [ ] Tests: Census+HMIS survey: population `coverage=recipe`, value == KPI-01 card value; Census-only: infant mortality `not_in_survey`, reason "HMIS isn't merged in this survey"; NFHS upload survey: institutional births `matched` and beats the HMIS proxy; person match beats recipe; stored match whose figure is gone → `not_in_survey`; missing table → recipes only; no merge → 404.
- [ ] Fail → implement → pass → commit.

### Task 7: Corrections `PATCH /kpi/template/matches`
Files: modify `router.py`, `access_rules.py`, `app/core/owners.py` if needed; test `tests/kpi/test_template_corrections.py`.
Body `{survey_id, indicator_id, figure_id: str | null | "auto"}`; `edit()`; 404 unknown indicator/figure; 503 table missing.
- [ ] Tests: "wrong match" survives a re-run; "pick another" survives a re-merge and a Website table rename; "auto" hands back to rules; view-only note → 403.
- [ ] Fail → implement → pass → commit.

### Task 8: Docs + full run
- [ ] `docs/dashboard-frontend-guide.md` §22 (`key_figures`) + new section (indicators, template view, corrections); `docs/frontend-guide.md` §11 rows (checked by `test_frontend_guide_lists_every_rule`); CLAUDE.md KPI paragraph.
- [ ] `venv/bin/python -m pytest` (this checkout's environment is `venv/`, not `.venv/`) → all pass; tell user the migration file and `alembic upgrade head`; commit.
