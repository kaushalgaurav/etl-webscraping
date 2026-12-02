# Analysis Quality Pass (pre-demo) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Correct figure details, honest periods, automatic rate figures, stronger insights and a sounder assistant for any Website/live-feed survey, ready for the 2026-12-03 meghealth demo on the nimbli portal.

**Architecture:** A generic indicator dictionary (`app/constants/indicator_dictionary.py`) classifies Website figures. The shared figure catalog (`dashboard_report/figures.py`) applies it, adds derived rates and period wording, and is the single source the report summary, insights and the assistant's tools read, so all three agree. No schema change.

**Tech Stack:** Python 3.10, FastAPI, pandas, SQLAlchemy, pytest. Run from `platform/backend/` with `venv/bin/python`.

**Spec:** `docs/superpowers/specs/2026-12-02-analysis-quality-pass-design.md`

## Global Constraints

- No migrations; no change to stored values in `web_raw/web_clean/web_master`, `dashboard_master`, `dashboard_state`.
- No model computes a number or writes an insight sentence. No Claude API calls (low balance).
- No meghealth-specific code paths, names or field ids.
- API compatibility: period `key`s, figure ids, card/headline ids keep current values; new details are new fields; new wording goes in existing text fields (`label`, insight `text`).
- Derived rate ids: `rate_<formula id>__<web table id of the numerator>`.
- A derived rate is never called an official indicator it isn't ("per 1,000 deliveries" is not MMR/IMR).
- No commits unless the user asks (skip every "Commit" step until then). Branch `test_main`, no worktrees.
- Editing `.py` restarts the user's `--reload` server: before the first edit of a session, check `select count(*) from jobs where status in ('queued','running')` is 0.
- Full suite stays green: `venv/bin/python -m pytest -q tests` (827 passed before this plan).

## Review Focus

1. A figure name that contains two concepts' words ("Expected deliveries", "Infant death" vs "Maternal deaths", "Average ANC") must pick the more specific concept, never the shorter one. → Task 1 test `test_most_specific_concept_wins`.
2. A derived rate whose denominator is 0 or missing for a place gives no value there (None), never inf/0. → Task 3 test `test_rate_skips_zero_base`.
3. Census + HMIS surveys (survey 101 shape) must look exactly as before: no derived rates, same labels, same insights except removed count-vs-national. → Task 5 test `test_named_kpi_surveys_unchanged`.
4. A kind set by a person in Rename beats the dictionary; an automatic kind does not. → Task 2 test `test_admin_kind_beats_dictionary`.
5. Two figures that clean to the same label stay distinguishable (keep "table · figure"). → Task 2 test `test_cleaned_labels_stay_unique`.

---

### Task 1: Indicator dictionary

**Files:**
- Create: `app/constants/indicator_dictionary.py`
- Test: `tests/test_indicator_dictionary.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Concept: id: str; name: str; kind: str  # count|rate; direction: str  # up|down|neutral; period_type: str  # running_total|current|rate; words: tuple[str, ...]  # phrases, each matched as a token set`
  - `@dataclass(frozen=True) class Formula: id: str; name: str; numerator: str; denominator: str; scale: float; unit: str; direction: str`
  - `def tokens(text: str) -> frozenset[str]` — lowercase word tokens, plural "s" stripped (`deaths`→`death`), `anemic`→`anaemic`, `&`→`and`.
  - `def match(text: str) -> Concept | None` — best concept whose any phrase's tokens ⊆ `tokens(text)`; best = most phrase tokens, then hand-written before seeded.
  - `def concepts() -> list[Concept]` (cached) — hand-written list, then seeds.
  - `FORMULAS: list[Formula]`; `def formula(id) -> Formula`.

- [ ] **Step 1: Write the failing tests**

```python
from app.constants import indicator_dictionary as d

def test_basic_matches():
    assert d.match("Maternal deaths").id == "maternal_deaths"
    assert d.match("Infant Death").id == "infant_deaths"
    assert d.match("Deliveries").id == "deliveries_total"
    assert d.match("Average ANC 1st trimester").kind == "rate"

def test_most_specific_concept_wins():
    assert d.match("Expected Deliveries · Pregnancy Status wise ANCs").id == "deliveries_expected"
    assert d.match("High risk expected deliveries").id == "high_risk_pregnancies"
    assert d.match("Institutional deliveries").id == "deliveries_institutional"

def test_direction_and_period_type():
    c = d.match("Teen mothers"); assert (c.kind, c.direction) == ("count", "down")
    assert d.match("Active mothers").period_type == "current"
    assert d.match("Maternal deaths").period_type == "running_total"

def test_unknown_stays_unclassified():
    assert d.match("Pregnancy id") is None
    assert d.match("Banana exports") is None

def test_seeded_from_official_lists():
    ids = {c.id for c in d.concepts()}
    assert "hmis:anc_reg_1st_tri" in ids          # from hmis_indicators.tsv
    assert "kpi:KPI-10" in ids                     # from dashboard_kpis
    assert d.match("% 1st Trimester registration to Total ANC Registrations").kind == "rate"

def test_formulas_name_known_concepts():
    known = {c.id for c in d.concepts()}
    for f in d.FORMULAS:
        assert f.numerator in known and f.denominator in known
    assert d.formula("maternal_deaths_per_1000_deliveries").scale == 1000
```

- [ ] **Step 2: Run it to see it fail** — `venv/bin/python -m pytest tests/test_indicator_dictionary.py -q` → FAIL (module missing).

- [ ] **Step 3: Implement `app/constants/indicator_dictionary.py`**

Hand-written concepts (id · words · kind · direction · period_type), generic across portals:
`deliveries_total` (deliveries; total deliveries) count neutral running_total · `deliveries_institutional` (institutional deliveries; institutional delivery) count up · `deliveries_home` (home deliveries) count down · `deliveries_expected` (expected deliveries) count neutral current · `live_births` count neutral · `still_births` (still births; stillbirths) count down · `maternal_deaths` (maternal death) count down · `infant_deaths` (infant death) count down · `neonatal_deaths` (neonatal death) count down · `anc_registrations` (anc registrations; registrations) count up · `anc_registrations_1st_trimester` (registrations 1st trimester; 1st trimester registration) count up · `anc_4plus` (4 anc; anc 4) count up · `avg_anc_visits` (average anc; avg anc) rate up rate · `high_risk_pregnancies` (high risk) count down current · `anaemic_pregnant` (anaemic) count down current · `teen_mothers` (teen mothers; teenage pregnancy) count down · `age_over_35` (age greater than 35; above 35) count neutral · `multigravida` (multi gravida; multigravida) count neutral · `tt_doses` (tt doses; td doses) count up · `ifa_recipients` (ifa) count up · `mothers_counselled` (counselled) count up · `active_mothers` (active mothers; active mother) count neutral current · `full_immunisation` (fully immunised; full immunisation; full immunization) count up · `children_screened` (screened; screenings) count up · `tb_notified` (tb notified; tb cases) count neutral · `tb_treatment_success` (treatment success) rate up rate · `abha_created` (abha) count up · `facilities_verified` (verified facilities; verified health facilities) count up · `professionals_verified` (verified healthcare professionals) count up · `hospital_admissions` (hospital admissions; admissions) count neutral · `cards_created` (cards created; ayushman cards) count up · `hospitals_empanelled` (hospitals empanelled) count up · `opd_visits` (opd) count neutral · `ipd_admissions` (ipd) count neutral · `claims` (claims) count neutral · `meetings_held` (meetings) count up · `vacancies` (vacant; vacancies) count down.
Plus generic kind-only rules (no concept): a text with `%`, percent, rate, ratio, share, coverage, average/avg is `rate` — keep using `figures._RATE` for that, not a concept.

Seeds (appended after hand-written, lower priority): every row of `hmis_indicators.tsv` → `Concept(id="hmis:"+variable, name=indicator, words=(indicator,), kind="rate" if indicator starts with "%" or contains rate/ratio else "count", direction="down" if figures._DOWN-style words else "up" if kind=="rate" else "neutral", period_type="rate" if rate else "running_total")`; every `dashboard_kpis.KPIS` → `Concept(id="kpi:"+id, name=name, words=(name,), kind/direction from figures.LOWER_IS_BETTER / NEUTRAL and its aggregation)`. Keep the down-words regex in this module and have `figures._DOWN` import it (one copy).

Formulas: `maternal_deaths_per_1000_deliveries` (maternal_deaths / deliveries_total ×1000, "per 1,000 deliveries", down) · `infant_deaths_per_1000_deliveries` (×1000, down) · `maternal_deaths_per_100000_live_births` ("per 1,00,000 live births", down) · `infant_deaths_per_1000_live_births` (down) · `institutional_delivery_share` (deliveries_institutional / deliveries_total ×100 "%", up) · `high_risk_share` (high_risk_pregnancies / deliveries_expected ×100 "%", down) · `anaemic_share` (anaemic_pregnant / deliveries_expected, down) · `teen_mother_share` (teen_mothers / deliveries_expected, down) · `first_trimester_registration_share` (anc_registrations_1st_trimester / anc_registrations ×100, up).
Names say what they are: "Maternal deaths per 1,000 deliveries", "High-risk share of expected deliveries (%)".

- [ ] **Step 4: Run** `venv/bin/python -m pytest tests/test_indicator_dictionary.py -q` → PASS.

- [ ] **Step 5: Commit** (only when the user asks) `git add app/constants/indicator_dictionary.py tests/test_indicator_dictionary.py && git commit -m "feat: generic indicator dictionary"`

---

### Task 2: Website figure info, clean names, dictionary-driven kind/direction

**Files:**
- Create: `app/modules/dashboard_report/webinfo.py`
- Modify: `app/modules/dashboard_report/figures.py` (Figure, `readable_web_label`, `catalog`, `public`), `app/modules/dashboard_report/service.py:27-57` (`load_context`), `app/modules/web_warehouse/service.py:~471-490` (Rename marks `set_by`)
- Test: `tests/test_webinfo_figures.py`

**Interfaces:**
- Consumes: Task 1 `match`, `Concept`.
- Produces:
  - `@dataclass class WebInfo: table_id: int; table_name: str; site: str  # host of page_url; figure: str  # stored indicator name; kind: str | None; admin_kind: bool; undated: bool; as_of: datetime | None`
  - `def web_info(db: Session, survey_id: int, columns: Iterable[str]) -> dict[str, WebInfo]` — per merged column (`web_join.merged_column(table.name, indicator)`), from `WebTable` + latest `WebMaster.as_of`. `undated = table.kind == "feed"` (feeds carry no period before date-detection lands); `admin_kind = meta[field].get("set_by") == "admin"`.
  - `Figure` new fields: `concept: str | None = None`, `period_type: str | None = None`, `period_text: str | None = None`, `undated: bool = False`, `derived: bool = False`, `table_id: int | None = None`, `site: str | None = None`. `public()` adds `concept`, `period_type`, `period_text`, `derived`.
  - `catalog(df, state_df=None, web_labels=None, web_kinds=None, web_info: dict[str, WebInfo] | None = None) -> list[Figure]`
  - `def clean_web_label(label: str) -> str` (replaces callers of `readable_web_label` inside `catalog`).
  - `def period_text(info: WebInfo, period_type: str | None) -> str | None` — `"total up to <dd Mon yyyy>"` for running_total, `"as published on <dd Mon yyyy>"` otherwise; None when `not info.undated`.

- [ ] **Step 1: Failing tests** (hand-made frames + `WebInfo` objects; no DB needed for catalog tests; one DB test for `web_info`/Rename using the `db` fixture as in `tests/live_feeds/test_refresh_feeds.py`)

```python
def test_dictionary_sets_kind_direction_name():
    f = by_label(catalog(df_with("web_maternal_deaths_maternal_deaths"), web_labels={"web_maternal_deaths_maternal_deaths": "Maternal deaths"},
                         web_info={"web_maternal_deaths_maternal_deaths": info(undated=True)}), "Maternal deaths")
    assert (f.kind, f.direction, f.concept, f.period_type) == ("count", "down", "maternal_deaths", "running_total")
    assert f.period_text == "total up to 02 Dec 2026"

def test_percentage_stored_as_count_becomes_rate():
    f = only(catalog(df_with("web_x_pct_abhas"), web_labels={"web_x_pct_abhas": "% ABHAs Created Vs Est. Population"},
                     web_kinds={"web_x_pct_abhas": "count"}))
    assert f.kind == "rate" and f.unit == "%"

def test_admin_kind_beats_dictionary():
    f = only(catalog(df_with("web_t_maternal_deaths"), web_labels={"web_t_maternal_deaths": "Maternal deaths"},
                     web_kinds={"web_t_maternal_deaths": "rate"}, web_info={"web_t_maternal_deaths": info(kind="rate", admin_kind=True)}))
    assert f.kind == "rate"

def test_clean_web_label():
    assert clean_web_label("Registrations · Active Mother Distribution (2) · Registrations trimester 1st") == "Registrations trimester 1st"
    assert clean_web_label("Expected Deliveries · Pregnancy Status wise ANCs · Anaemic") == "Anaemic"
    assert clean_web_label("Deliveries · MEG_MOTHER_PREGNANCY_DETAILS-pregnancy_id-countdistinct") == "Deliveries"

def test_cleaned_labels_stay_unique():
    # two tables each with a figure "Total" -> keep "table · figure" for both
    labels = [f.label for f in catalog(df_with("web_a_total", "web_b_total"),
              web_labels={"web_a_total": "Deliveries · Total", "web_b_total": "Registrations · Total"})]
    assert labels == ["Deliveries · Total", "Registrations · Total"]

def test_rename_marks_admin(db): ...  # PATCH via service.rename(...) with indicators {field: {"kind": "rate"}} -> meta[field]["set_by"] == "admin"
```

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/test_webinfo_figures.py -q` → FAIL.

- [ ] **Step 3: Implement.** In `catalog`, for each Website column: `label = clean_web_label(web_labels[col])`; `concept = match(label) or match(table_name + " " + figure)`; kind = admin kind if `admin_kind`, else `"rate"` if `_RATE` matches the label/column, else concept.kind, else stored kind, else `_kind_from_name`; direction = concept.direction if concept else `_direction(...)`; period_type = concept.period_type if concept else ("rate" if kind == "rate" else "running_total"); label = concept.name only when the cleaned label is a technical leftover (one word ending "id"), else the cleaned label. Uniqueness: if two Website figures end with the same label, both fall back to "table · figure" (table name with any " (n)" stripped). In `load_context`, build `info = webinfo.web_info(db, survey_id, columns)` and pass it; Rename sets `meta[field]["set_by"] = "admin"` whenever it changes name or kind.

- [ ] **Step 4: Run** the new tests + `venv/bin/python -m pytest -q tests/test_dashboard_report.py` → PASS.

- [ ] **Step 5: Commit** (when asked).

---

### Task 3: Derived rates

**Files:**
- Modify: `app/modules/dashboard_report/figures.py` (new `derived_rates`, called at the end of `catalog`)
- Test: `tests/test_derived_rates.py`

**Interfaces:**
- Consumes: Task 1 `FORMULAS`; Task 2 `Figure.concept/table_id/site/undated/period_type`.
- Produces: `def derived_rates(figures: list[Figure]) -> list[Figure]` — appended by `catalog`. Each: `id=f"rate_{formula.id}__{numerator.table_id}"`, `label=formula.name`, `group="Website"`, `kind="rate"`, `unit=formula.unit`, `direction=formula.direction`, `spec={"id": id, "aggregation": "ratio_of_sums", "numerator": num.columns[0], "denominator": den.columns[0], "scale": formula.scale}`, `columns=[num col, den col]`, `derived=True`, `concept=formula.id`, `period_type="rate"`, `period_text` = numerator's, `note` = "<numerator label> ÷ <denominator label> × <scale>; both <period_text>".

Pairing rule (spec "Calls made" 7): numerator and denominator figures must both be non-state-only Website figures and either (a) same `table_id`, or (b) same `site` and same `period_type` and same `undated`. If several candidates, prefer same table, then the denominator with the most filled places. One rate per formula per numerator table.

- [ ] **Step 1: Failing tests**

```python
def test_rate_within_same_site():
    figs = catalog(frame(maternal=[10, 5], deliveries=[1000, 500]), web_labels=..., web_info=same_site_undated())
    r = by_id(figs, "rate_maternal_deaths_per_1000_deliveries__1")
    assert r.spec["aggregation"] == "ratio_of_sums" and r.spec["scale"] == 1000 and r.derived

def test_no_rate_across_sites_or_period_types():
    figs = catalog(..., web_info={"maternal": info(site="a.in"), "deliveries": info(site="b.in")})
    assert not [f for f in figs if f.derived]

def test_rate_skips_zero_base():
    # summary.build on a frame where one district has deliveries 0 -> that group's value is None
    ...

def test_state_only_figures_never_pair(): ...
```

- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS (explorer's `ratio_of_sums` already returns None for a zero base; assert it, don't re-implement). **Step 5: Commit** (when asked).

---

### Task 4: Honest periods, no false "change" for undated running totals, unrecognised places

**Files:**
- Modify: `app/modules/dashboard_report/service.py` (`load_context`), `app/modules/dashboard_report/summary.py` (`Context`, `build`, `_definition`), `app/modules/dashboard_report/frame.py` (none if relabel happens in `load_context`)
- Create: `app/modules/web_warehouse/unmatched.py`
- Test: `tests/test_report_periods.py`

**Interfaces:**
- Consumes: Task 2 `Figure.undated/period_text/period_type`.
- Produces:
  - `def unmatched_places(db: Session, survey_id: int) -> list[str]` — distinct district-level place names in `web_clean` for the survey's tables with no `unique_id`, minus `district_crosswalk.is_summary_row` names and blanks/"NA"; sorted.
  - `Context.unmatched: list[str]` (default `[]`); summary `meta["unmatched"]`.
  - Website-only survey whose Website figures are all `undated`: each slice's `label` becomes `f"Latest published ({dd Mon yyyy})"` (latest `as_of`); `key` unchanged.
  - In `build`: for figures with `undated and period_type == "running_total"`: `previous`, `change`, `verdict` = None; excluded from `movers` and from the trend's previous-year line. `_definition(f)` appends `f.period_text` when set, and the derived note for derived rates.

- [ ] **Step 1: Failing tests**

```python
def test_undated_label_and_no_change(): ...   # build on a 2-year website-only frame with undated figures:
    # options period label == "Latest published (02 Dec 2026)", key "2026-2027"; card change None; movers empty
def test_dated_tables_keep_year_labels(): ...  # kind="table" figures: label "2026-2027", change computed
def test_unmatched_places(db): ...           # web_clean rows: "Atlantis Hills" unmatched, "NA" and "Total" ignored
```

- [ ] **Step 2–4:** run → FAIL, implement, run → PASS, plus `tests/test_dashboard_report.py`. **Step 5: Commit** (when asked).

---

### Task 5: Insight rules

**Files:**
- Modify: `app/modules/dashboard_report/insights.py`, `app/modules/dashboard_report/figures.py` (`default_cards`, `default_headline`)
- Test: `tests/test_insights_rules.py`

**Interfaces:**
- Consumes: summary dict from `build` (headline with `kind`, `unit`, `direction`, `value`, `india`), `meta.unmatched`, groups.
- Produces (rules, each skipped when its data is missing; kinds as today):
  - Rule 6 (vs national) only when headline `kind == "rate"`.
  - **share** (count headline, state scope, ≥2 groups): `"<top> holds <p>% of <state>'s <label> (<value> of <total>)."` (kind info).
  - **concentration** (count, ≥5 groups): smallest k whose share ≥ 50%: `"<k> of <n> districts hold <p>% of <label>: <names>."` (info).
  - **gap** (rate with direction, state scope): worst group vs state value: `"<worst> is at <v>, <x> <unit-or-%> <worse side> than <state>'s <state v>."` (warn).
  - **unrecognised places** (`meta.unmatched` non-empty): `"<n> place(s) in the source are not in the district list and are left out: <names>."` (warn).
  - Wording: when the headline has `period_text`, range/attention sentences end with `" (<period_text>)"`.
  - `default_headline`: when no named KPI headline applies, prefer a derived rate with direction ≠ neutral, then a Website figure with direction ≠ neutral, then today's rule. `default_cards`: derived rates count as Website figures and come first among them.

- [ ] **Step 1: Failing tests**

```python
def test_no_national_comparison_for_counts(): ...
def test_share_and_concentration_for_counts(): ...
def test_gap_for_rates(): ...
def test_unrecognised_places_sentence(): ...
def test_headline_prefers_derived_rate(): ...
def test_named_kpi_surveys_unchanged():
    # a Census+HMIS frame like tests/test_dashboard_report.py's: headline KPI-10, same cards, no derived figures
```

- [ ] **Step 2–4:** run → FAIL, implement, run → PASS + `tests/test_dashboard_report.py`. **Step 5: Commit** (when asked).

---

### Task 6: Assistant uses the shared figures

**Files:**
- Modify: `app/modules/agent/capabilities/etl/tools.py` (`list_columns`, `aggregate`, tool descriptions in the `_obj` specs below line 470), `app/modules/agent/capabilities/etl/prompt.py` (`data_line`)
- Create: `app/modules/agent/capabilities/etl/figures.py`
- Test: `tests/agent/test_etl_figures.py` (follow the fixtures of the existing agent tool tests in `tests/agent/`)

**Interfaces:**
- Consumes: `dashboard_report.service.load_context(db, survey_id).figures` (Tasks 2–3).
- Produces:
  - `def survey_figures(db: Session, survey_id: int) -> dict[str, Figure]` — by id; empty dict when the survey has no merged data.
  - `list_columns` rows gain `kind`, `direction`, `period` (= `period_text` or None); derived rates appear with `column` = rate id, `source` "web".
  - `aggregate`: if `column` is a Figure: `agg` forced to `"sum"` for count, `"mean"` for rate, and the figure's `spec` (ratio_of_sums) for a derived rate (ignore `denominator`/`scale` args then); result adds `"name"`, `"kind"`, `"direction"`, and `"period"` = `period_text` when set (else today's period); group rows keep `name` and `value`(+ numerator/denominator for rates) and drop the numeric place key when a name is present.
  - `data_line` adds: "For 'worst / where to focus / compare' questions, use a rate figure (kind rate, or rate_… columns) when one exists and say what it is based on; say the period exactly as the tool gives it."

- [ ] **Step 1: Failing tests**

```python
def test_count_is_summed_even_if_model_asks_mean(...): ...
def test_derived_rate_aggregates_as_ratio(...): ...
def test_period_text_replaces_financial_year(...): ...   # result["period"] == "total up to 02 Dec 2026"
def test_group_rows_have_names_not_codes(...): ...
def test_list_columns_shows_kind_and_rates(...): ...
```

- [ ] **Step 2–4:** run → FAIL, implement, run → PASS + `venv/bin/python -m pytest -q tests/agent`. **Step 5: Commit** (when asked).

---

### Task 7: Laravel hand-off note

**Files:**
- Modify: `docs/frontend-guide.md` (new section "Report and assistant: figure details (2026-12-02)")

- [ ] **Step 1:** Write the section: for `GET /dashboard-report/options` and `POST /dashboard-report/summary`: new figure fields (`concept`, `period_type`, `period_text`, `derived`), derived-rate ids (`rate_<formula>__<table>`, safe to store), period `label` may read "Latest published (<date>)" while `key` is unchanged, `meta.unmatched`, new insight sentences (same `kind`/`text` shape), changes no longer shown for undated running totals; assistant replies unchanged in shape. One example JSON excerpt each, taken from a real response after Task 8's merge.
- [ ] **Step 2:** Tell the user the section is ready to forward to the Laravel developer (send early: as soon as Tasks 2–4 pass, with the example filled after Task 8).

---

### Task 8: End-to-end run on a fresh meghealth-only survey

Writes data to the local DB (user's OK, 2026-12-02). No migrations. Server at `http://127.0.0.1:8000`.

- [ ] **Step 1:** Pick an unused survey id: `select max(survey_id) from web_tables` → use max+1 (expect 103). Check no jobs running.
- [ ] **Step 2:** Search `https://meghealth.in/dashboards/mother` with `POST /scrape/scan {"url": ..., "render": "always"}`; poll `GET /jobs/{id}`; `GET /scrape/scans/{id}` and pick the live feeds that survey 102 saved (same locators; names from `live.suggested_name`). Import them with `POST /scrape/scans/{id}/import` (feeds need no pickers; body per `docs/frontend-guide.md`), survey = the new id; poll the job.
- [ ] **Step 3:** Clean + master each table (`POST /warehouse/web/clean` / `master` with `table=<id>`, per `/docs`), then `POST /datasets/merge` with all the survey's `web_tables`; poll.
- [ ] **Step 4:** Check: `POST /dashboard-report/summary {"survey_id": <new>, "place": "Meghalaya"}` shows 11 districts, `meta.unmatched` empty, period label "Latest published (…)", at least the derived rates `maternal_deaths_per_1000_deliveries`, `infant_deaths_per_1000_deliveries`, `high_risk_share` present in `/options`, insights without count-vs-national.
- [ ] **Step 5:** Ask the assistant (`POST /agent/chat?user_id=demo-check`) the three questions used on 2026-12-02 (most deliveries; maternal deaths + worst districts; high-risk where to focus). Expected: 11 districts, "total up to <date>" wording, the focus answer uses a rate, no district codes. Record answers in the run notes for the user.
- [ ] **Step 6:** Fill Task 7's example JSON from these responses.
