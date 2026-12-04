# Insight-first Reports Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reports that lead with insights: overall insights across indicators, where to focus, 2–3 insights per indicator, projections where history allows, and fewer charts.

**Architecture:** A new opt-in `insights` section of `dashboard.service.view()` computed by `dashboard/insights.py` (rules) and `dashboard/projection.py` (pure maths) on the same `Candidate` list the Dashboard's findings use. The report template prints the new pages; `render._charts` keeps only the main indicator's map/ranking/table plus small trend lines and one projection chart.

**Tech Stack:** Python, pandas-free pure functions, existing ApexCharts builders, Jinja2 report template.

**Spec:** `docs/superpowers/specs/2026-12-03-report-insights-design.md`

## Global Constraints

- Branch `test_main`, same repo, no worktrees; commits without Co-Authored-By / "Generated with" lines; never push.
- Editing `.py` restarts the user's `--reload` server: say so before the first code edit.
- Tests: `venv/bin/python -m pytest` from `platform/backend/`. Leave the user's uncommitted `app/static/ui/*` and `tests/test_local_ui.py` edits alone; never stage them.
- No model calls. Every sentence is a template; every number written in it is listed in `numbers` (`findings._Text`).
- No insight about a flagged value: read `Candidate.rankable`, never raw `places`, for comparisons and rankings.
- `"insights"` is opt-in: `SECTIONS` stays `("findings", "cards", "act", "explore", "notes")`; default `/view` answers unchanged; with `"insights"` the other sections are identical.
- Overall / Focus run on all candidates `view()` builds (up to 40); indicator blocks on the first `INDICATOR_BLOCKS = 12` with a readable label; `PER_INDICATOR = 3`; `OVERALL_MAX = 6`; `FOCUS_PLACES = 5`; `FOCUS_INDICATORS = 3`; focus weights `0.5 / 0.3 / 0.2`; focus kept when score ≥ 0.2 and (behind ≥ 2 or worse ≥ 2).
- Projection: ≥3 points, last ≤6, OLS on year start, R² ≥ 0.5, 90% prediction interval (z 1.645), `%` clamped 0–100, counts ≥0; only when the chosen period is the survey's latest distinct period; footnote text exact: "Straight-line trend of the last N periods; not a forecast model; real values depend on what changes."
- Unreadable label = 12+ consecutive hex characters, or matches `^field_`, or a UUID. Note text: "N figures have no readable name yet; rename them in Website tables."

## Review Focus

1. A survey with one period (survey 102: live feeds, "as published") gets no change, momentum or projection sentences and no empty headings. Test: Task 5 `test_single_period_survey_has_no_time_sentences`.
2. A district report talks about the district among its state's districts, never lists other districts as "focus". Test: Task 4 `test_district_scope_focus_is_about_the_district`.
3. Neutral indicators (population, deliveries) never get "better/worse/behind" wording. Test: Task 3 `test_neutral_indicator_has_no_good_bad_words`.
4. A report for an older period prints no projection and says why. Test: Task 5 `test_no_projection_for_an_older_period`.
5. Labels with `&`, `<` and figures named by raw ids don't break the PDF or appear as insights. Test: Task 6 `test_insight_text_escaped_and_id_labels_left_out`.

---

### Task 1: Heatmap missing cells show nothing (Dashboard too)

**Files:** Modify `app/modules/dashboard/charts/heatmap.py` (`_rows`). Test `tests/dashboard/test_charts.py`.

**Interfaces:** Produces: missing cells as `point(col, None, tip="no value", text="")`.

- [ ] **Step 1: Failing test**

```python
def test_heatmap_missing_cells_have_empty_text():
    opt = heatmap.place_indicator_heatmap(["A", "B"], [{"label": "x"}, {"label": "y"}],
                                          [{"x": 0, "y": 0, "score": 50, "text": "5", "tip": "A: 5"}])
    cells = [d for s in opt["series"] for d in s["data"]]
    assert all(d.get("text") is not None for d in cells)
    assert [d["text"] for d in cells if d["y"] is None] == ["", "", ""]
```
- [ ] **Step 2:** `venv/bin/python -m pytest tests/dashboard/test_charts.py -q -k missing` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `venv/bin/python -m pytest tests/dashboard -q` → PASS.
- [ ] **Step 5:** `git commit -m "fix(dashboard): empty heatmap cells show nothing instead of null"` (stage only the two files).

---

### Task 2: Projections (pure maths)

**Files:** Create `app/modules/dashboard/projection.py`. Test `tests/dashboard/test_projection.py`.

**Interfaces — Produces:**
- `@dataclass(frozen=True) class Projection: slope: float  # per year; r2: float; n: int; labels: list[str]; values: list[float]; low: list[float]; high: list[float]`
- `year_start(text: str) -> int | None` — `"2019-2020"` → 2019, `"2026"` → 2026, else None.
- `next_labels(last: str, steps: int) -> list[str] | None` — `"2019-2020"` → `["2020-2021", "2021-2022"]`; `"2026"` → `["2027", "2028"]`; else None.
- `project(points: list[tuple[str, float]], unit: str, steps: int = 2) -> Projection | None` — points = (year text, value) oldest first; None for <3 usable points, unparseable years, R² < 0.5, or zero variance in years.

- [ ] **Step 1: Failing tests**

```python
def test_straight_line_projects_exactly():
    p = projection.project([("2016-2017", 70.0), ("2017-2018", 72.0), ("2018-2019", 74.0)], "%")
    assert p.slope == pytest.approx(2.0) and p.r2 == pytest.approx(1.0) and p.n == 3
    assert p.labels == ["2019-2020", "2020-2021"] and p.values == pytest.approx([76.0, 78.0])
    assert p.low == pytest.approx(p.values) and p.high == pytest.approx(p.values)

def test_noisy_series_below_r2_gate_gives_none():
    assert projection.project([("2016", 10.0), ("2017", 30.0), ("2018", 9.0), ("2019", 31.0)], "") is None

def test_percent_clamped_and_count_not_negative():
    up = projection.project([("2016", 90.0), ("2017", 95.0), ("2018", 99.0)], "%")
    assert max(up.values + up.high) <= 100.0
    down = projection.project([("2016", 20.0), ("2017", 10.0), ("2018", 1.0)], "")
    assert min(down.values + down.low) >= 0.0

def test_too_few_points_or_bad_years():
    assert projection.project([("2017", 1.0), ("2018", 2.0)], "") is None
    assert projection.project([("Latest", 1.0), ("Now", 2.0), ("Then", 3.0)], "") is None

def test_gaps_between_years_use_real_years():
    p = projection.project([("2014-2015", 60.0), ("2016-2017", 64.0), ("2017-2018", 66.0)], "%")
    assert p.slope == pytest.approx(2.0) and p.labels[0] == "2018-2019"

def test_last_six_points_only():
    pts = [(str(2000 + i), 100.0 - i * 10) for i in range(4)] + [(str(2004 + i), 10.0 + i) for i in range(6)]
    assert projection.project(pts, "").n == 6
```
- [ ] **Step 2:** run → FAIL (no module).
- [ ] **Step 3:** Implement. Interval: `se = sqrt(SSR/(n-2))` (0 when n == 2 impossible here; n≥3), half-width = `1.645 * se * sqrt(1 + 1/n + (x0 - x̄)²/Sxx)`.
- [ ] **Step 4:** run → PASS.
- [ ] **Step 5:** commit `feat(dashboard): straight-line projections with a likely range`.

---

### Task 3: Indicator insights (2–3 per indicator)

**Files:** Create `app/modules/dashboard/insights.py`. Test `tests/dashboard/test_insights.py`.

**Interfaces:**
- Consumes: `findings.Candidate`, `findings._Text`, `findings._gap`, `findings._deltas`, `findings._big_enough`, detectors `stands_out, concentration, people_affected, data_warning, turning_point`; `rules.scope_value`, `rules.best_first`; `trust.OVER`; `fmt.value`, `fmt.change`; `projection.project`.
- Produces (in `insights.py`):
  - constants listed in Global Constraints.
  - `@dataclass class Insight: type: str; sentence: str; numbers: list[dict]; score: float; figures: list[str]` with `public() -> dict` (`type, sentence, numbers, figures`).
  - `readable(label: str) -> bool`.
  - `indicator_block(c: Candidate, scope: Scope, trend: list[tuple[str, str, float | None]], *, latest: bool, previous_label: str | None) -> dict | None` → `{figure, label, unit, value, value_text, insights: [Insight.public()…≤3], trend: [{label, value}], projection: dict | None}`; None when the label is unreadable. `trend` items are `(period key, label, value)` as `service._sparks_and_trends` gives them; projection uses `key.split("|")[0]` as the year.
  - projection dict: `{figure, label, unit, sentence, numbers, slope, r2, n, points: [{label, value}], projected: [{label, value, low, high}]}`.

Rules (each skipped when its data is missing):
- `level` (score 1.0, always first when the scope has a value): "{value} in {scope name}" + ", {gap} above/below {parent}" for directed rates with a parent (`_gap`); neutral → "…, against {parent value} for {parent}" without above/below words; + rank among siblings when `values.parent_places` holds the figure for ≥5 places and the value isn't flagged: "{rank} of {n} states" (ordinal: 1st, 2nd, 3rd, Nth). District scope: parent = the state (`values.overall`), siblings = `values.places`.
- `change` (score = |Δ| / (|prev| or 1), capped 1): needs `values.previous` (or previous_places at district) and no `no_period` flag: "Up/Down {fmt.change} since {previous_label} ({prev value})"; directed → "improved"/"got worse" instead of up/down.
- `spread` (score 0.6): rate with ≥5 rankable places: "Ranges from {worst value} in {worst} to {best value} in {best}, a {gap} gap." (directed: worst/best by direction; neutral: lowest/highest). Count with ≥5 places: "{top place} has the largest share ({share}%)."
- detector sentences for this figure (score = finding score): stands_out, concentration, people_affected, data_warning, turning_point.
- `projection` (score 0.7) when `latest` and `project(...)` returns one: "At the current pace ({slope:+} a year), {label} would reach/fall to {value} in {year} (likely {low}–{high})." ("fall to" when the slope is the bad direction for a directed figure; neutral: "would be about").

- [ ] **Step 1: Failing tests** (frames from `tests/dashboard/helpers.py`; build candidates through `service._State` + `_candidates` as `service.view` does, via a helper `_cands(db, ctx, Filters(...))` in the test file)

```python
def test_level_first_and_at_most_three(db, ctx):
    blocks = _blocks(db, Filters(state="Bihar"))
    kpi10 = next(b for b in blocks if b["figure"] == "KPI-10")
    assert kpi10["insights"][0]["type"] == "level" and len(kpi10["insights"]) <= 3
    assert "Bihar" in kpi10["insights"][0]["sentence"] and "India" in kpi10["insights"][0]["sentence"]

def test_every_number_in_a_sentence_is_listed(db, ctx):
    for b in _blocks(db, Filters(state="Bihar")):
        for i in b["insights"]:
            for n in i["numbers"]:
                assert n["text"] in i["sentence"]

def test_flagged_place_never_named(db, ctx):     # Patna's 112% on KPI-10 / pct_inst_del_hmis
    for b in _blocks(db, Filters(state="Bihar")):
        if b["figure"] in ("KPI-10", "pct_inst_del_hmis"):
            assert all("Patna" not in i["sentence"] for i in b["insights"] if i["type"] != "data_warning")

def test_neutral_indicator_has_no_good_bad_words(db, ctx):
    b = next(b for b in _blocks(db, Filters(state="Bihar")) if b["figure"] == "deliveries_hmis")
    text = " ".join(i["sentence"] for i in b["insights"]).lower()
    assert not any(w in text for w in ("improved", "worse", "behind", "ahead", "above", "below"))

def test_change_mentions_previous_period(db, ctx):
    b = next(b for b in _blocks(db, Filters(state="Bihar")) if b["figure"] == "pct_anc4_hmis")
    assert any(i["type"] == "change" and "2018-2019" in i["sentence"] for i in b["insights"])

def test_unreadable_labels():
    assert not insights.readable("6abcd621571f4e0b9a") and not insights.readable("field_12")
    assert insights.readable("Maternal deaths per 1,000 deliveries")
```
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** run → PASS; `venv/bin/python -m pytest tests/dashboard -q` green.
- [ ] **Step 5:** commit `feat(dashboard): 2–3 insights per indicator from fixed rules`.

---

### Task 4: Overall insights and Where to focus

**Files:** Modify `app/modules/dashboard/insights.py`. Test `tests/dashboard/test_insights.py`.

**Interfaces — Produces:**
- `overall(cands: list[Candidate], scope: Scope, previous_label: str | None, dismissed: set[str]) -> list[dict]` (≤6, best first; types `behind_on_many`, `best_on_many`, `moves_together` (≤2), `momentum`, `against_parent`, `coverage`).
- `focus(cands: list[Candidate], scope: Scope, previous_label: str | None) -> dict` → `{"places": [{place, score, behind, of, worse, sentence, numbers, filter}], "indicators": [{figure, sentence, numbers}], "district": {sentence, numbers} | None}`.

Rules as in the spec §Overall / §Where to focus. Momentum needs ≥3 directed candidates with a previous value; against_parent only at state/district scope; coverage only when ≥1 indicator has values for < half of `values.sub_places`. District scope: `places` = [], `district` = the district's own sentence among its state's districts.

- [ ] **Step 1: Failing tests**

```python
def test_momentum_counts(db, ctx):
    o = insights.overall(*_cands_scope(db, Filters(state="Bihar")), "2018-2019", set())
    m = next(i for i in o if i["type"] == "momentum")
    assert "since 2018-2019" in m["sentence"] and re.search(r"Of \d+ indicators", m["sentence"])

def test_against_parent_only_below_india(db, ctx):
    assert not [i for i in insights.overall(*_cands_scope(db, Filters()), "2018-2019", set()) if i["type"] == "against_parent"]
    o = insights.overall(*_cands_scope(db, Filters(state="Bihar")), "2018-2019", set())
    assert any(i["type"] == "against_parent" and "India" in i["sentence"] for i in o)

def test_focus_places_ordered_with_reasons(db, ctx):
    f = insights.focus(*_cands_scope(db, Filters()), "2018-2019")
    scores = [p["score"] for p in f["places"]]
    assert scores == sorted(scores, reverse=True) and len(scores) <= 5
    for p in f["places"]:
        assert p["place"] in p["sentence"] and p["behind"] >= 2 or p["worse"] >= 2

def test_district_scope_focus_is_about_the_district(db, ctx):
    f = insights.focus(*_cands_scope(db, Filters(state="Bihar", district="Gaya")), "2018-2019")
    assert f["places"] == [] and "Gaya" in f["district"]["sentence"]

def test_overall_at_most_six_and_numbers_listed(db, ctx):
    o = insights.overall(*_cands_scope(db, Filters()), "2018-2019", set())
    assert len(o) <= 6
    for i in o:
        for n in i["numbers"]:
            assert n["text"] in i["sentence"]
```
- [ ] **Step 2:** run → FAIL. **Step 3:** implement. **Step 4:** run → PASS. **Step 5:** commit `feat(dashboard): overall insights and where to focus`.

---

### Task 5: `insights` section of `view()`

**Files:** Modify `app/modules/dashboard/service.py` (`view`: `OPT_IN = ("insights",)`, unknown-section check against `SECTIONS + OPT_IN`, trends computed when insights asked, `latest` = `scope.period.key == rules.distinct_slices(ctx, ctx.slices[-1])[-1].key` when there are slices); add `insights.build(cands, scope, trends, *, latest, previous_label, dismissed) -> dict` in `insights.py` returning the spec's shape (`overall`, `focus`, `indicators` (first 12 readable), `projections` (≤4, by r2×n; the main indicator first if it has one), `notes`). Docs: `docs/dashboard-frontend-guide.md` §6 one paragraph ("`sections` may include `insights` (opt-in; used by reports)"). Test `tests/dashboard/test_view_insights.py`.

**Interfaces — Produces:** `view(db, sid, flt, sections=[...SECTIONS, "insights"])["insights"]` with keys `overall, focus, indicators, projections, notes`.

- [ ] **Step 1: Failing tests** (`ctx` fixture as in `tests/dashboard/test_view.py`)

```python
def test_insights_opt_in_and_other_sections_identical(db, ctx):
    plain = _strip(service.view(db, 1, Filters(state="Bihar")))
    both = _strip(service.view(db, 1, Filters(state="Bihar"), list(service.SECTIONS) + ["insights"]))
    assert "insights" not in plain
    assert {k: v for k, v in both.items() if k != "insights"} == plain
    assert set(both["insights"]) == {"overall", "focus", "indicators", "projections", "notes"}

def test_single_period_survey_has_no_time_sentences(db, ctx):
    ctx["ctx"] = h.state_only_context()
    ins = service.view(db, 1, Filters(), list(service.SECTIONS) + ["insights"])["insights"]
    types = {i["type"] for b in ins["indicators"] for i in b["insights"]} | {i["type"] for i in ins["overall"]}
    assert not types & {"change", "momentum", "projection", "turning_point"} and ins["projections"] == []

FOUR = ("2016-2017", "2017-2018", "2018-2019", "2019-2020")   # inst grows 5 pts a year in the frame

def test_projection_for_latest_period(db, ctx):
    ctx["ctx"] = h.context(h.merged_frame(years=FOUR))
    ins = service.view(db, 1, Filters(state="Kerala"), list(service.SECTIONS) + ["insights"])["insights"]
    p = next(p for p in ins["projections"] if p["figure"] == "KPI-10")
    assert p["projected"][0]["label"] == "2020-2021" and "At the current pace" in p["sentence"]

def test_no_projection_for_an_older_period(db, ctx):
    ctx["ctx"] = h.context(h.merged_frame(years=FOUR))
    ins = service.view(db, 1, Filters(state="Kerala", period="2018-2019|MonthUpToMarch"),
                       list(service.SECTIONS) + ["insights"])["insights"]
    assert ins["projections"] == []
    assert "Projections are shown for the latest full period only." in ins["notes"]

def test_unknown_section_still_refused(db, ctx):
    with pytest.raises(FilterError):
        service.view(db, 1, Filters(), ["nope"])
```
(For the 4-year frame, add `helpers.merged_frame(years=...)` as an optional parameter defaulting to `YEARS`; existing tests unchanged.)

- [ ] **Step 2:** run → FAIL. **Step 3:** implement. **Step 4:** `venv/bin/python -m pytest tests/dashboard -q` → PASS. **Step 5:** commit `feat(dashboard): opt-in insights section of the view`.

---

### Task 6: Report pages lead with insights

**Files:** Modify `app/modules/dashboard_report/reports.py` (view with `insights`), `render.py` (`_charts`: findings/act/explore filtering, indicator trend charts `ind-<i>` via `charts.line.trend` for blocks with ≥3 trend points, projection chart `projection` via new `charts.line.projection`), `templates/report.html` (page order of spec §PDF), `templates/base.css` (blocks, focus table, statements), `app/modules/dashboard/charts/line.py` (`projection(actual_labels, actual, future_labels, projected, low, high, unit) -> dict`: three series — actual solid, projection dashed, low/high thin dotted; `stroke.dashArray` per series). Tests `tests/dashboard_report/test_render.py`, `tests/dashboard/test_charts.py`.

**Interfaces — Consumes:** `view["insights"]` (Task 5). **Produces:** report HTML with headings "At a Glance", "The story in brief", "Overall insights", "Where to focus", "Indicator by indicator", "Looking ahead" (only with projections), "Evidence in Brief", "Notes &amp; Sources".

- [ ] **Step 1: Failing tests**

```python
def test_insight_pages_and_fewer_charts(db, ctx):
    v = service.view(db, 1, Filters(state="Bihar"), list(service.SECTIONS) + ["insights"])
    out = render.html(v, design="blocks", survey_name="S", maps=render.maps_for(v))
    for title in ("The story in brief", "Overall insights", "Where to focus", "Indicator by indicator"):
        assert title in out
    kinds = {c["panel"]["type"] for c in _payload(out)["charts"]}
    assert kinds <= {"map", "ranking", "trend", "projection"} and "place_indicator" not in kinds
    for b in v["insights"]["indicators"]:
        for i in b["insights"]:
            assert html.escape(i["sentence"]) in out

def test_insight_text_escaped_and_id_labels_left_out(db, ctx):
    v = service.view(db, 1, Filters(state="Bihar"), list(service.SECTIONS) + ["insights"])
    v["insights"]["overall"][0]["sentence"] = "A & B <c>"
    out = _before_data(render.html(v, design="blocks", survey_name="S", maps={}))
    assert "A &amp; B &lt;c&gt;" in out and "<c>" not in out

def test_looking_ahead_only_with_projections(db, ctx):
    v = service.view(db, 1, Filters(state="Bihar"), list(service.SECTIONS) + ["insights"])
    v["insights"]["projections"] = []
    assert "Looking ahead" not in render.html(v, design="blocks", survey_name="S", maps={})
```
plus in `test_charts.py`: `test_projection_option_has_dashed_projection` (series names ["Actual", "Projection", "Likely low", "Likely high"], dashArray `[0, 6, 2, 2]`).
Update existing render tests whose expectations changed (Key Findings page gone; `test_every_chart_has_a_box` now counts the new chart list) — rule on each in the ledger.

- [ ] **Step 2:** run → FAIL. **Step 3:** implement; existing job tests (`tests/dashboard_report`) stay green.
- [ ] **Step 4:** `venv/bin/python -m pytest tests/dashboard tests/dashboard_report tests/test_dashboard_report.py -q` → PASS. Print survey 102 (Meghalaya) and a 4-year HMIS-like frame report with the temporary server or `scratchpad/visual.py`, look at every page, fix layout before committing.
- [ ] **Step 5:** Docs: `CLAUDE.md` report bullet (new page order, insights section), commit `feat(reports): reports lead with insights; fewer charts`.
