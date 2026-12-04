"""Fixes from the whole-branch review of the dynamic dashboard (one test per finding)."""
import dataclasses
import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import String, Text

from app.models import DashFigureMeta, DashPrepareRun, Dataset, Job
from app.modules.dashboard import config, context, filters, meaning, prepare, rules, service
from app.modules.dashboard.charts import bars
from app.modules.dashboard.scope import FilterError, Filters
from app.modules.dashboard_report import service as report_service
from app.modules.jobs import service as jobs
from app.modules.merging.schema import DASHBOARD_TABLE
from app.modules.web_warehouse import service as web_service
from tests.dashboard import helpers as h
from tests.web_warehouse.helpers import new_survey
from tests.web_warehouse.test_merge import COL, web

RATE = "pct_anc4_hmis"


@pytest.fixture
def ctx(monkeypatch):
    box = {"ctx": h.context()}
    monkeypatch.setattr(service, "get_context", lambda db, sid: box["ctx"])
    return box


@pytest.fixture
def no_workers(monkeypatch):
    monkeypatch.setattr(jobs._executor, "submit", lambda *a, **k: None)


_next = iter(range(980_000, 989_999))


# --- Critical 1: /filters on a state-only survey with a state in scope ---------------

def test_filters_state_only_survey_with_state_chosen():
    ctx = h.state_only_context()
    out = filters.options(ctx, Filters(state="Kerala"), themes={})
    assert out["districts"] == [] and "district" not in out["levels"]


def test_filters_one_state_state_only_survey_opens():
    sd = h.state_frame()
    ctx = h.state_only_context(sd[sd["state_name"] == "Kerala"])
    out = filters.options(ctx, Filters(), themes={})
    assert out["defaults"]["state"] == "Kerala" and out["districts"] == []


# --- Important 2: every chart switch in ALTERNATIVES works through /panel ------------

def test_every_alternative_chart_switch_returns_the_same_panel(db, ctx):
    flt = Filters(indicator=RATE)
    explore = service.view(db, 1, flt, ["explore"])["sections"]["explore"]
    switchable = [p for p in explore if p["type"] in rules.ALTERNATIVES]
    assert "map" in {p["type"] for p in switchable}
    for p in switchable:
        for alt in rules.ALTERNATIVES[p["type"]]:
            got = service.panel(db, 1, p["key"], flt, alt)
            assert got["key"] == p["key"], (p["key"], alt)


def test_funnel_switch_to_bars(db, ctx, monkeypatch):
    load = meaning.load

    def with_steps(db_, sid, figures):
        ms = load(db_, sid, figures)
        counts = [f.id for f in figures if ms[f.id].kind == "count" and f.columns][:3]
        ms[counts[0]] = dataclasses.replace(ms[counts[0]], steps=list(counts))
        with_steps.first = counts[0]
        return ms

    monkeypatch.setattr(service.meaning, "load", with_steps)
    service.view(db, 1, Filters(), ["cards"])
    flt = Filters(indicator=with_steps.first)
    keys = [p["key"] for p in service.view(db, 1, flt, ["explore"])["sections"]["explore"]]
    assert "explore.funnel" in keys
    got = service.panel(db, 1, "explore.funnel", flt, "bars")
    assert got["key"] == "explore.funnel" and not got["option"]["plotOptions"]["bar"].get("isFunnel")


# --- Important 3: click filters at All India, district level carry the state ----------

def _filters_in(obj, out):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("filter", "filters") and isinstance(v, dict):
                out.append(v)
            _filters_in(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _filters_in(v, out)
    return out


def test_district_click_filters_always_name_the_state(db, ctx):
    out = service.view(db, 1, Filters(level="district"))
    found = _filters_in(out, [])
    with_district = [f for f in found if f.get("district")]
    assert with_district
    for f in with_district:
        assert f.get("state"), f
        assert ", " not in f["district"], f


# --- Important 4: a filter combination with no data ---------------------------------

def _kerala_only_first_year():
    df = h.merged_frame().drop(columns=["total_population_both_sexes_census",
                                        "literate_population_both_sexes_census",
                                        "persons_aged_0_to_6_census"])
    return df[~((df["state_name_hmis"] == "Kerala") & (df["report_year_hmis"] == h.YEARS[1]))]


def test_states_offered_per_period_and_empty_scope_is_422(db, ctx):
    ctx["ctx"] = h.context(_kerala_only_first_year())
    latest = f"{h.YEARS[1]}|{h.FY}"
    names = {s["name"] for s in filters.options(ctx["ctx"], Filters(period=latest), themes={})["states"]}
    assert "Kerala" not in names and "Bihar" in names
    earlier = f"{h.YEARS[0]}|{h.FY}"
    assert "Kerala" in {s["name"] for s in filters.options(ctx["ctx"], Filters(period=earlier), themes={})["states"]}
    with pytest.raises(FilterError, match="Kerala"):
        service.view(db, 1, Filters(state="Kerala", period=latest))
    assert service.view(db, 1, Filters(state="Kerala", period=earlier))["cards"]


def test_no_empty_table_panel(db, ctx):
    ctx["ctx"] = h.state_only_context()
    out = service.view(db, 1, Filters(state="Kerala"))
    assert all(p["type"] != "table" or p["rows"] for p in out["sections"]["explore"])
    assert any(c["value"] is not None for c in out["cards"])


# --- Important 5: stored settings survive a Website table rename --------------------

def test_person_setting_survives_table_rename_before_next_merge(db, no_workers):
    s = new_survey()
    t = web(db, s, [["Patna", "5"], ["Gaya", "3"], ["Nalanda", "4"]])
    other = web(db, s, [["Patna", "7"], ["Gaya", "2"]], name="Clinics")
    job = Job(job_type="merge", status="queued")
    db.add(job)
    db.commit()
    jobs._run(job.id, {"survey_id": s, "connectors": [], "web_tables": [t.key, other.key]})
    ctx = report_service.load_context(db, s)
    fid = next(f.id for f in ctx.figures if COL in f.columns)
    key = meaning.load(db, s, ctx.figures)[fid].key
    assert key.startswith(f"web:{t.key}:")
    config.save(db, s, {"figures": {fid: {"direction": "down"}}}, 0, "u", ctx.figures)
    web_service.rename_table(db, t.key, name="Births at home")
    ctx = report_service.load_context(db, s)
    assert fid in ctx.by_id                       # dashboard_master keeps the old column
    m = meaning.load(db, s, ctx.figures)[fid]
    assert m.key == key and (m.direction, m.how["direction"]) == ("down", "person")


# --- Important 6: Postgres column types and lengths --------------------------------

def test_long_keys_and_dataset_ids_fit_their_columns():
    assert isinstance(DashFigureMeta.__table__.c.figure_key.type, Text)
    assert isinstance(DashPrepareRun.__table__.c.merged_dataset_id.type, String)


def test_too_long_label_or_theme_is_a_config_error(db):
    figs = h.context().figures
    with pytest.raises(config.ConfigError):
        config.save(db, next(_next), {"figures": {"KPI-10": {"label": "x" * 256}}}, 0, "u", figs)
    with pytest.raises(config.ConfigError):
        config.save(db, next(_next), {"figures": {"KPI-10": {"theme": "x" * 121}}}, 0, "u", figs)


# --- Found while fixing: "latest merge" by time, not by the largest random id -----------

def test_latest_merge_is_the_newest_record_not_the_largest_id(db):
    s = new_survey()
    now = datetime.now(timezone.utc)
    db.add(Dataset(id="ffffffffffff", name="m1", stage="master", connector="merge", survey_id=s,
                   table_name=DASHBOARD_TABLE, created_at=now - timedelta(hours=1)))
    db.commit()
    first = context.cache_key(db, s)
    db.add(Dataset(id="000000000000", name="m2", stage="master", connector="merge", survey_id=s,
                   table_name=DASHBOARD_TABLE, created_at=now))
    db.commit()
    assert context.latest_merge(db, s) == "000000000000"
    assert context.cache_key(db, s) != first


# --- Important 7: /filters follows the survey's config ------------------------------

def test_filters_hide_hidden_figures_and_use_person_labels(db, ctx):
    sid = next(_next)
    config.save(db, sid, {"figures": {"KPI-03": {"hidden": True}, RATE: {"label": "Four check-ups"}}},
                0, "u", ctx["ctx"].figures)
    out = service.filters(db, sid, Filters())
    ids = {i["id"]: i["label"] for i in out["indicators"]}
    assert "KPI-03" not in ids and ids[RATE] == "Four check-ups"


# --- Important 8: a finding carries the key that dismisses it ------------------------

def test_finding_dismiss_key_dismisses_it(db, ctx):
    sid = next(_next)
    out = service.view(db, sid, Filters(indicator=RATE))
    first = out["findings"][0]
    assert first["dismiss_key"] == f"{first['type']}:{'+'.join(first['figures'])}"
    config.save(db, sid, {"findings": {first["dismiss_key"]: {"dismissed": True}}}, 0, "u", ctx["ctx"].figures)
    again = service.view(db, sid, Filters(indicator=RATE))
    assert first["key"] not in {f["key"] for f in again["findings"]}


# --- Upgraded: prepare never overwrites a correction made while the model was thinking ---

def test_prepare_keeps_a_person_correction_saved_during_the_model_call(db, monkeypatch):
    from tests.dashboard.test_prepare import _ids, _survey
    s = _survey(db)
    ctx, pending = _ids(db, s)
    a = pending[0]

    def slow_model(figures, headings, tables=None):
        config.save(db, s, {"figures": {a: {"direction": "down"}}}, 0, "someone", ctx.figures)
        return prepare.Guesses(figures=[prepare.FigureGuess(id=a, direction="up", theme="Fruit")]), 1

    monkeypatch.setattr(prepare, "suggest", slow_model)
    prepare.run(db, s)
    m = meaning.load(db, s, ctx.figures)[a]
    assert (m.direction, m.how["direction"]) == ("down", "person")
    assert (m.theme, m.how["theme"]) == ("Fruit", "assistant")


# --- Upgraded: a stray infinite value never turns the page into a 500 ----------------

def test_infinite_source_value_becomes_null_not_500(db, ctx):
    df = h.merged_frame()
    df.loc[(df["district_name_hmis"] == "Gaya"), RATE] = float("inf")
    ctx["ctx"] = h.context(df)
    out = service.view(db, 1, Filters(indicator=RATE))
    json.dumps(out, allow_nan=False)


# --- Upgraded: ranking bar labels show the formatted value ---------------------------

def test_ranked_bar_labels_use_formatted_text():
    option = bars.ranked_bars([{"name": "Patna", "value": 82.8333, "text": "82.8%", "tip": "Patna: 82.8%"}],
                              "%", None)
    assert option["nimbli"]["labels"] is True
    assert option["series"][0]["data"][0]["text"] == "82.8%"


def test_map_switched_to_ranking_says_which_box_it_replaces(db, ctx):
    got = service.panel(db, 1, "explore.map", Filters(indicator=RATE), "ranking")
    assert got["key"] == "explore.map" and got["replaces"] == ["explore.ranking"]
    assert "replaces" not in service.panel(db, 1, "explore.map", Filters(indicator=RATE), None)
