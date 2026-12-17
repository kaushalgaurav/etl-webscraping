# Compute Indicators and template themes that follow each survey — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The theme table (`GET /kpi/catalog?survey_id=`), the Template view and `POST /kpi/compute` show only the template themes this survey's data supports, with this survey's counts, and Compute fills each covered template indicator per place with the Dashboard's numbers.

**Architecture:** `template_view` already decides each indicator's coverage; it is split so it also returns, per indicator, the Dashboard figure (or recipe parts) and the period behind the value. A new `kpi/compute_view.py` values those per place with `summary.scope_values` (one call per period). The catalog and the Template view read the same coverage for their theme counts.

**Tech Stack:** FastAPI, pandas, pytest (`.venv/bin/python -m pytest`).

**Spec:** `docs/superpowers/specs/2026-12-17-dynamic-compute-indicators-design.md` (builds on `docs/superpowers/specs/2026-12-17-dynamic-kpis-design.md` §5.3).

## Global Constraints

- No model at request time; every number through `scope_values` / `kpi/aggregation.py` (Census once per place, HMIS within one period).
- No new tables, no migration.
- `/kpi/compute` and `/kpi/catalog` replies: keys added, none removed or renamed.
- Supported theme = ≥1 indicator with coverage `recipe` / `matched` / `proxy` **and a value**; place-name rows (`template_match.is_identity`) never count.
- Counts everywhere: `computed` = recipe + matched, `proxy`, `unavailable` = not_in_survey + unavailable, plus `detail {recipe, matched, proxy, not_in_survey, unavailable}`.
- No-value reason text: `"No value in any period of this survey's data."`
- Auto refresh history (`workflows/etl/metrics.py`) keeps the old `indicators.compute`; don't touch it.
- Every route keeps a `RULES` entry and a `docs/frontend-guide.md` §11 row (tests enforce both).
- Test portal (`app/static/ui/app.js`) changes go in their own commit.
- No Claude attribution lines in commit messages.

## Review Focus

1. A survey with several HMIS periods per year: one value per district (old code gave one record per row and the wide table kept the first) — pinned in Task 4 `test_hmis_periods_give_one_row_per_district`.
2. A `%` value over 100 (Patna's institutional births 112): kept, flagged, not dropped — Task 4 `test_over_100_is_kept_and_flagged`.
3. Portal still sending all 8 themes for a Census-less survey: 200 with a note, never 400 — Task 4 `test_unsupported_theme_is_skipped_with_a_note`.
4. A state-only matched figure in a district survey, and a survey with no district rows at all — Task 4 `test_state_figure_spreads_to_its_districts`, `test_state_only_survey_gives_rows_per_state`.
5. The theme table and Compute disagreeing on counts for the same survey — Task 4 `test_summary_equals_catalog_counts`.

---

### Task 1: Survey-optional access rule for `/kpi/catalog`

**Files:**
- Modify: `app/core/access.py` (`Rule`, `decide`, new `SIGNED_IN_SURVEY`)
- Modify: `app/core/access_rules.py:20`
- Modify: `docs/frontend-guide.md` §11 row for `GET /kpi/catalog`
- Test: `tests/auth/test_access.py`

**Interfaces:**
- Produces: `Rule.survey_if_named: bool = False`; `SIGNED_IN_SURVEY = Rule("signed_in", survey_if_named=True)`.

- [ ] **Step 1: Write the failing test**

```python
def test_signed_in_survey_rule_checks_a_named_survey_only():
    from app.core.access import SIGNED_IN_SURVEY
    assert decide(SIGNED_IN_SURVEY, caller(), facts(), nothing) is None
    assert decide(SIGNED_IN_SURVEY, caller(survey=None), facts(), nothing) is None
    assert decide(SIGNED_IN_SURVEY, caller(survey=5), facts({5}), nothing) is None
    assert decide(SIGNED_IN_SURVEY, caller(survey=5), facts({6}), nothing) == "survey_mismatch"
```
(Match `caller()`'s keyword for the note's survey to the helper at the top of the file.)

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/auth/test_access.py -k signed_in_survey -q` — Expected: FAIL (ImportError).
- [ ] **Step 3: Implement.** In `decide`, a `signed_in` rule with `survey_if_named` returns `"survey_mismatch"` when any named survey isn't the caller's, else `None` (admins pass as before). Set `("GET", "/kpi/catalog"): SIGNED_IN_SURVEY`. Update the §11 row: "any valid note; with `survey_id`, it must be the note's survey".
- [ ] **Step 4: Run** `.venv/bin/python -m pytest tests/auth -q` — Expected: PASS (incl. `test_every_route_has_a_rule`, `test_frontend_guide_lists_every_rule`).
- [ ] **Step 5: Commit** `feat(auth): survey-optional rule — /kpi/catalog checks a named survey`.

### Task 2: Coverage with its figure and period; no value = not_in_survey; only supported themes

**Files:**
- Modify: `app/modules/kpi/template_view.py`
- Test: `tests/kpi/test_template_view.py`

**Interfaces:**
- Produces (used by Tasks 3–4):
  - `NO_VALUE = "No value in any period of this survey's data."`
  - `@dataclass class Cover: row: dict; figure: Figure | None; formula: dict | None; current: fr.Slice | None; identity: bool` — `row` is exactly today's `/kpi/template` row; `figure` = the recipe/matched Dashboard figure; `formula` set (and `figure` None) when the value was rolled up from recipe parts; `current` = the slice the value is for.
  - `@dataclass class Covers: ctx: Context; items: list[Cover]; table_missing: bool`
  - `covers(db, survey_id: int) -> Covers` (raises `SummaryError` like today).
  - `counts(c: Cover) -> bool` — True when `c` makes its theme supported (coverage in recipe/matched/proxy, not identity, `row["value"] is not None`).
  - `supported_themes(items: list[Cover]) -> list[str]` — template order (first appearance in `load_catalog()`).
  - `recipe_value(formula: dict, totals: dict[str, float]) -> float | None` — the arithmetic now inside `_rolled_up` (column / sum / ratio / ratio_over_difference / ratio_of_difference, zero base → None).
  - `template(...)` keeps its signature; built on `covers`.

- [ ] **Step 1: Write the failing tests**

```python
def test_only_supported_themes(db, census_hmis):
    sid, _ = census_hmis
    out = template_view.template(db, sid)
    live = {r["theme"] for r in out["indicators"]
            if r["coverage"] in ("recipe", "matched", "proxy") and r["value"] is not None
            and r["value_text"] != "Place names"}
    assert set(out["summary"]) == live
    assert "Communicable diseases" not in out["summary"]
    assert {r["theme"] for r in out["indicators"]} == live
    assert len(out["indicators"]) == sum(sum(v.values()) for v in out["summary"].values())


def test_recipe_without_any_value_is_not_in_survey(db, census_hmis, monkeypatch):
    sid, _ = census_hmis
    monkeypatch.setattr(template_view, "_rolled_up", lambda ctx, formula: (None, None))
    row = _rows(template_view.template(db, sid))[YOUNG]
    assert row["coverage"] == "not_in_survey" and row["reason"] == template_view.NO_VALUE


def test_recipe_value_arithmetic():
    rv = template_view.recipe_value
    assert rv({"kind": "ratio", "numerator": "a", "denominator": "b", "scale": 100}, {"a": 1, "b": 4}) == 25
    assert rv({"kind": "ratio", "numerator": "a", "denominator": "b"}, {"a": 1, "b": 0}) is None
    assert rv({"kind": "sum", "columns": ["a", "b"]}, {"a": 1, "b": 2}) == 3
```
Replace `test_counts_per_theme` (asserted 227) with `test_only_supported_themes`. Check `test_filters` and the Website-only tests still hold (Demographic has a recipe in `census_hmis`).

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/kpi/test_template_view.py -q` — Expected: the three new tests FAIL.
- [ ] **Step 3: Implement** `covers`, `Cover`, `Covers`, `counts`, `supported_themes`, `recipe_value`, `NO_VALUE`; `_rolled_up` uses `recipe_value`; a recipe/proxy/matched row whose value is None becomes `coverage="not_in_survey"`, `reason=NO_VALUE` (replacing the current recipe-only reason); `template()` filters `summary` and `indicators` to `supported_themes` before the `theme` / `coverage` filters; `summary` counts only those themes.
- [ ] **Step 4: Run** `.venv/bin/python -m pytest tests/kpi -q` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(kpi): template coverage carries its figure and period; themes only where this survey has values`.

### Task 3: `GET /kpi/catalog?survey_id=`

**Files:**
- Modify: `app/modules/kpi/template_view.py` (add `theme_counts`)
- Modify: `app/modules/kpi/router.py` (`kpi_catalog`)
- Test: `tests/kpi/test_catalog_survey.py` (new; reuse `census_hmis` from `tests/kpi/test_template_view.py`)

**Interfaces:**
- Consumes: `covers`, `counts`, `supported_themes` (Task 2).
- Produces: `theme_counts(items: list[Cover]) -> dict[str, dict]` — supported themes only, template order, each `{"computed", "proxy", "unavailable", "detail": {"recipe","matched","proxy","not_in_survey","unavailable"}}`; identity rows not counted. `NO_THEMES = "No template indicator can be filled from this survey's data yet."`

- [ ] **Step 1: Write the failing tests**

```python
def test_catalog_for_a_survey_counts_its_coverage(db, census_hmis):
    sid, _ = census_hmis
    r = client.get("/kpi/catalog", params={"survey_id": sid}).json()
    demo = r["by_theme"]["Demographic"]
    assert demo["computed"] == demo["detail"]["recipe"] + demo["detail"]["matched"]
    assert demo["unavailable"] == demo["detail"]["not_in_survey"] + demo["detail"]["unavailable"]
    assert "Communicable diseases" not in r["by_theme"]
    assert all("coverage" in i for i in r["indicators"])
    assert r["total"] == len(r["indicators"]) == sum(
        v["computed"] + v["proxy"] + v["unavailable"] for v in r["by_theme"].values())


def test_catalog_status_filter_uses_survey_meaning(db, census_hmis):
    sid, _ = census_hmis
    r = client.get("/kpi/catalog", params={"survey_id": sid, "status": "computed"}).json()
    assert r["indicators"] and all(i["coverage"] in ("recipe", "matched") for i in r["indicators"])


def test_catalog_without_survey_is_unchanged():
    r = client.get("/kpi/catalog").json()
    assert r["total"] == 227 and len(r["by_theme"]) == 8 and "coverage" not in r["indicators"][0]


def test_catalog_survey_with_no_supported_theme(db, monkeypatch):
    ctx = h.state_only_context()
    monkeypatch.setattr(dashboard_context, "get_context", lambda db, sid: ctx)
    r = client.get("/kpi/catalog", params={"survey_id": 950_999}).json()
    assert r["by_theme"] == {} and r["note"] == template_view.NO_THEMES and r["indicators"] == []


def test_catalog_nothing_merged_is_404():
    assert client.get("/kpi/catalog", params={"survey_id": new_survey()}).status_code == 404
```
(The state-only survey has no match table rows; if `template_store.load` needs a real survey id, monkeypatch it to `lambda db, s: []`.)

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/kpi/test_catalog_survey.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement.** `kpi_catalog` gains `survey_id: int | None = Query(None, ...)` and `db`. Without it: today's reply. With it: `covers` (404 on `SummaryError`, detail like `/kpi/template`'s), `by_theme = theme_counts(...)`, `indicators` = supported themes' non-identity entries with `coverage` and `reason` from the Cover row; `theme` filter as before; `status` filter maps `computed` → recipe|matched, `proxy` → proxy, `unavailable` → not_in_survey|unavailable; `total` = indicators before filters; `note = NO_THEMES` when `by_theme` is empty. Update the docstring.
- [ ] **Step 4: Run** `.venv/bin/python -m pytest tests/kpi tests/auth -q` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(kpi): GET /kpi/catalog?survey_id= — this survey's themes and counts`.

### Task 4: Compute per place (`kpi/compute_view.py`) and `POST /kpi/compute`

**Files:**
- Create: `app/modules/kpi/compute_view.py`
- Modify: `app/modules/kpi/router.py` (`compute_kpis`, `KpiComputeRequest` descriptions)
- Test: `tests/kpi/test_compute_view.py` (new; reuse `census_hmis` and the Website-only `survey` fixture as `test_template_view.py` imports them)

**Interfaces:**
- Consumes: `covers`, `Cover`, `counts`, `supported_themes`, `theme_counts`, `recipe_value` (Tasks 2–3); `summary.scope_values`.
- Produces:
  - `compute(db, survey_id: int, themes: list[str] | None, shape: str) -> dict` — reply below. Raises `SummaryError` when nothing is merged.
  - `column_names(items: list[Cover]) -> dict[str, str]` — indicator id → wide column name; a name held by two chosen indicators becomes `f"{name} ({theme})"`.
  - `STATE_VALUE_NOTE = "Some columns hold a state's own value on each of its districts (the source gives no district figures): {names}."`
  - `SKIPPED_NOTE = "This survey's data has nothing for theme(s): {names}."`
  - `OVER_100_FLAG = "Over 100% — kept as on the Dashboard's cards; not a coverage level."`; `NEGATIVE_FLAG = "Negative count — kept as on the Dashboard's cards; check the source."`

Reply: `{survey_id, level: "district"|"state", places, summary: {total_indicators, computed, proxy, unavailable, failed: 0, detail}, columns: [{indicator_id, indicator, theme, unit, coverage, source, scope_text, year_note}], values | rows, unavailable: [{id, name, theme, coverage, reason}], failed: [], notes: [...]}`. Long record: `unique_id`, `state_id`, `district_id` (when the frame has `state_id_census` / `district_id_census`), `state_name`, `district_name`, `indicator_id`, `indicator`, `theme`, `value`, `unit`, `status`, `coverage`, `basis`, `scope_text`, and `state_value: true` / `data_quality_flag` only when set. State level: `state_name` only.

How values are found (the part the signature doesn't fix):
- Columns = `counts(c)` covers in the chosen themes (`themes` None → all supported; unknown/unsupported names skipped into `SKIPPED_NOTE`).
- Group columns by `c.current.key`; per group one `scope_values(ctx, c.current, None, figures, level="district")` (district survey) → `places[fid]["<district>, <state>"]`. Map back to a place row by (district, state) from `ctx.df[[unique_id, fr.DISTRICT, fr.STATE]]`.
- A figure with `f.state_only` (or no district values but state values in `ctx.state_df`): `scope_values(ctx, c.current, None, [f])` (level None) → `places[fid][state]`, written on each district of that state with `state_value: True`; its name goes in `STATE_VALUE_NOTE`.
- Rolled-up columns (`c.formula`): value each recipe column as a part figure (as `_rolled_up` builds them) in the same call, then `recipe_value(formula, part_values_of_that_place)`.
- `ctx.df is None` (state rows only): `level="state"`, one row per state from `scope_values(..., level=None)`.
- Flags: unit `%` and value > `trust.OVER` → `OVER_100_FLAG`; a count below 0 → `NEGATIVE_FLAG`. Values rounded to 4 places.
- Wide: one row per place (place columns first), one column per `column_names` name; places ordered by state then district.

- [ ] **Step 1: Write the failing tests**

```python
def _long(db, sid, **kw):
    return compute_view.compute(db, sid, kw.get("themes"), "long")


def _value(out, uid, indicator_id):
    return next(v for v in out["values"] if v["unique_id"] == uid and v["indicator_id"] == indicator_id)


def test_recipe_values_per_district(db, census_hmis):
    sid, _ = census_hmis
    out = _long(db, sid)
    assert out["level"] == "district" and out["places"] == h.N_DISTRICTS
    assert _value(out, 1028, POP)["value"] == pytest.approx(100.0)
    assert _value(out, 1034, YOUNG)["value"] == pytest.approx(10.0)   # rolled up from parts


def test_hmis_periods_give_one_row_per_district(db, census_hmis):
    sid, _ = census_hmis
    rows = compute_view.compute(db, sid, None, "wide")["rows"]
    assert len(rows) == h.N_DISTRICTS and len({r["unique_id"] for r in rows}) == h.N_DISTRICTS


def test_over_100_is_kept_and_flagged(db, census_hmis):
    sid, _ = census_hmis
    v = _value(_long(db, sid), 1028, INST5)
    assert v["value"] == pytest.approx(h.OVER_100) and v["data_quality_flag"] == compute_view.OVER_100_FLAG


def test_matched_website_figure_per_district(db, survey):  # noqa: F811
    template_job.run(db, survey)
    out = _long(db, survey)
    col = next(c for c in out["columns"] if c["indicator_id"] == INST5)
    assert col["coverage"] == "matched" and col["source"] == "Website: health.example.gov.in"
    by_name = {v["district_name"]: v["value"] for v in out["values"] if v["indicator_id"] == INST5}
    assert by_name["Patna"] == pytest.approx(80) and by_name["Gaya"] == pytest.approx(70)
    tb = next(c for c in out["columns"] if c["indicator_id"] == TB)
    assert tb["year_note"] == "Template asks for 2019-20; this value is for 2023-2024"


def test_unsupported_theme_is_skipped_with_a_note(db, census_hmis):
    sid, _ = census_hmis
    out = _long(db, sid, themes=["Demographic", "HRH"])
    assert {c["theme"] for c in out["columns"]} == {"Demographic"}
    assert compute_view.SKIPPED_NOTE.format(names="HRH") in out["notes"]
    none = _long(db, sid, themes=["HRH"])
    assert none["values"] == [] and none["columns"] == []


def test_summary_equals_catalog_counts(db, census_hmis):
    sid, _ = census_hmis
    s = _long(db, sid)["summary"]
    by_theme = client.get("/kpi/catalog", params={"survey_id": sid}).json()["by_theme"]
    for key in ("computed", "proxy", "unavailable"):
        assert s[key] == sum(v[key] for v in by_theme.values())


def test_state_figure_spreads_to_its_districts(db, monkeypatch):
    sid, ctx = next(_ids), h.context(state_df=h.state_frame())
    monkeypatch.setattr(dashboard_context, "get_context", lambda db, s: ctx)
    indicator = _match_state_figure(db, sid, ctx)        # helper below
    out = _long(db, sid)
    patna = _value(out, 1028, indicator)
    assert patna["value"] == pytest.approx(60.0) and patna["state_value"] is True   # Bihar's own value
    assert any(n.startswith("Some columns hold a state's own value") for n in out["notes"])


def test_state_only_survey_gives_rows_per_state(db, monkeypatch):
    sid, ctx = next(_ids), h.state_only_context()
    monkeypatch.setattr(dashboard_context, "get_context", lambda db, s: ctx)
    indicator = _match_state_figure(db, sid, ctx)
    out = compute_view.compute(db, sid, None, "wide")
    assert out["level"] == "state" and len(out["rows"]) == len(h.STATES)


def test_duplicate_names_get_their_theme():
    a = SimpleNamespace(row={"id": "a", "name": "Live births", "theme": "RMNCH"})
    b = SimpleNamespace(row={"id": "b", "name": "Live births", "theme": "Demographic"})
    assert compute_view.column_names([a, b]) == {"a": "Live births (RMNCH)", "b": "Live births (Demographic)"}


def test_compute_endpoint_wide_and_404(db, census_hmis):
    sid, _ = census_hmis
    r = client.post("/kpi/compute", json={"survey_id": sid, "shape": "wide"})
    assert r.status_code == 200 and "rows" in r.json() and "values" not in r.json()
    assert client.post("/kpi/compute", json={"survey_id": new_survey()}).status_code == 404
```
`_match_state_figure(db, sid, ctx) -> str`: find the figure whose `columns == ["web_pmjay_pct_verified"]`, its key from `meaning.load(db, sid, ctx.figures)`, pick the first `load_catalog()` entry with theme `"Infrastructire"`, no formula and not `is_identity`, store `template_store.replace_auto(db, sid, [Match(entry_id, key, "rule", "test")])`, return the entry id.

- [ ] **Step 2: Run** `.venv/bin/python -m pytest tests/kpi/test_compute_view.py -q` — Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `compute_view.py` as above; `compute_kpis` calls `compute_view.compute(db, body.survey_id, body.themes, body.shape)` (404 on `SummaryError` with the same detail as `/kpi/template`); docstring and `themes` description: "template themes; ones this survey's data doesn't support are skipped and named in `notes`". `indicators.compute` stays (Auto refresh uses it).
- [ ] **Step 4: Run** `.venv/bin/python -m pytest tests/kpi tests/auth tests/merging/test_same_answers.py -q` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(kpi): POST /kpi/compute fills covered template indicators per place with the Dashboard's numbers`.

### Task 5: Docs

**Files:**
- Modify: `docs/dashboard-frontend-guide.md` (new §28 after §27; §27.2 note that `summary`/`indicators` now cover supported themes only and the no-value rule)
- Modify: `CLAUDE.md` (KPI note: replace "Compute Indicators is unchanged (fixed Census/HMIS recipes only)")

- [ ] **Step 1:** §28 "Theme table and Compute Indicators follow the survey": `GET /kpi/catalog?survey_id=` (by_theme keys, detail, note, filters), Laravel changes (add `survey_id` to the theme-table call; checkboxes and "(N computable)" = `computed + proxy` from `by_theme`; show `columns[].scope_text` / `year_note`, `notes`; long-form `state_value` / `data_quality_flag`), `POST /kpi/compute` new fields with one short JSON example taken from a real `census_hmis` reply.
- [ ] **Step 2:** CLAUDE.md: "Compute Indicators (`kpi/compute_view.py`) values each covered template indicator per district with `scope_values` at the Template view's period; themes everywhere = only those this survey has values for; Auto refresh's history keeps the old `indicators.compute`."
- [ ] **Step 3: Run** `.venv/bin/python -m pytest tests/auth -q` — Expected: PASS.
- [ ] **Step 4: Commit** `docs: §28 theme table and Compute follow the survey; CLAUDE.md KPI note`.

### Task 6: Test portal

**Files:**
- Modify: `app/static/ui/app.js` (`kpiTabs.compute`, `templateSambodhi`; remove the fixed `THEMES` use in compute)

- [ ] **Step 1:** Compute tab: load `GET /kpi/catalog?survey_id=` first; one checkbox per `by_theme` key labelled `"<theme> (<computed+proxy> computable)"`; `note` when empty; after Compute show `summary` line ("N places · X computed, Y proxy, Z unavailable of T"), `notes`, the table (first 300 rows) and a small column list (`indicator · coverage · scope_text · year_note`).
- [ ] **Step 2:** Template view (Sambodhi): its summary already comes from `/kpi/template`; check it lists only supported themes and the theme drop-down uses the same list.
- [ ] **Step 3:** `node --check app/static/ui/app.js` — Expected: no output.
- [ ] **Step 4: Commit** (separate) `chore(ui): test portal Compute tab follows the survey's themes`.
