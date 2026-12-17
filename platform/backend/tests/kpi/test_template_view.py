"""`GET /kpi/template`: the 227 Sambodhi template indicators, each saying how *this survey*
covers it (recipe | proxy | matched | not_in_survey | unavailable), with the Dashboard's
numbers."""
import itertools

import pytest
from fastapi.testclient import TestClient

from app.llm import client as llm_client
from app.main import app
from app.modules.dashboard import context as dashboard_context
from app.modules.dashboard import service as dashboard_service
from app.modules.dashboard.scope import Filters
from app.modules.kpi import suggestions, template_job, template_store, template_view
from app.modules.kpi.template_store import Match
from tests.dashboard import helpers as h
from tests.kpi.test_template_job import INST5, TB, survey  # noqa: F401  (Website-only survey)
from tests.web_warehouse.helpers import new_survey

client = TestClient(app)
_ids = itertools.count(950_000)
POP = "demographic__population_census_2011"
IMR = "demographic__infant_mortality_rate"
YOUNG = "demographic__0_6_years_age_group_population"


@pytest.fixture
def census_hmis(monkeypatch):
    ctx = h.context()
    monkeypatch.setattr(dashboard_context, "get_context", lambda db, sid: ctx)
    monkeypatch.setattr(dashboard_service, "get_context", lambda db, sid: ctx)
    return next(_ids), ctx


def _rows(out):
    return {r["id"]: r for r in out["indicators"]}


def test_recipe_value_equals_the_dashboard_card(db, census_hmis):
    sid, ctx = census_hmis
    rows = _rows(template_view.template(db, sid))
    card = next(c for c in dashboard_service.view(db, sid, Filters())["cards"] if c["id"] == "KPI-01")
    assert rows[POP]["coverage"] == "recipe"
    assert rows[POP]["value"] == pytest.approx(card["value"])


def test_recipe_without_a_dashboard_figure_is_rolled_up(db, census_hmis):
    sid, ctx = census_hmis
    row = _rows(template_view.template(db, sid))[YOUNG]
    total = sum(young for _, districts in h.PLACES for *_, young in districts)
    assert row["coverage"] == "recipe" and row["value"] == pytest.approx(total)


def test_recipe_columns_missing_names_them(db, census_hmis):
    sid, _ = census_hmis
    row = _rows(template_view.template(db, sid))[IMR]
    assert row["coverage"] == "not_in_survey"
    assert row["reason"] == "This survey's HMIS data has no infant deaths or live births."


def test_missing_reason_when_a_source_is_not_merged():
    assert template_view.missing_reason(["infant_deaths_hmis", "live_births_hmis"], filled={"x_census"}) == \
        "HMIS isn't merged in this survey."


def test_only_supported_themes(db, census_hmis):
    sid, _ = census_hmis
    out = template_view.template(db, sid)
    live = {r["theme"] for r in out["indicators"]
            if r["coverage"] in ("recipe", "matched", "proxy") and r["value"] is not None
            and r["value_text"] != "Place names"}
    assert set(out["summary"]) == live
    assert "Communicable diseases" not in out["summary"]
    assert len(out["indicators"]) == 227   # every row stays listed, so a column can still be picked
    assert sum(sum(v.values()) for v in out["summary"].values()) == \
        sum(1 for r in out["indicators"] if r["theme"] in live and r["value_text"] != "Place names")
    counts = template_view.theme_counts(template_view.covers(db, sid).items)
    assert {t: {k: n for k, n in c["detail"].items() if n} for t, c in counts.items()} == out["summary"]


def test_recipe_without_any_value_is_not_in_survey(db, census_hmis, monkeypatch):
    sid, _ = census_hmis
    monkeypatch.setattr(template_view, "_recipe_figure", lambda ctx, formula: None)
    monkeypatch.setattr(template_view, "_rolled_up", lambda ctx, formula: (None, None))
    row = _rows(template_view.template(db, sid))[YOUNG]
    assert row["coverage"] == "not_in_survey" and row["reason"] == template_view.NO_VALUE


def test_recipe_value_arithmetic():
    rv = template_view.recipe_value
    assert rv({"kind": "ratio", "numerator": "a", "denominator": "b", "scale": 100}, {"a": 1, "b": 4}) == 25
    assert rv({"kind": "ratio", "numerator": "a", "denominator": "b"}, {"a": 1, "b": 0}) is None
    assert rv({"kind": "sum", "columns": ["a", "b"]}, {"a": 1, "b": 2}) == 3


def test_precedence():
    pick = template_view.coverage_of
    assert pick(recipe=True, proxy=False, person=True, named=False, other=False) == ("matched", "person")
    assert pick(recipe=True, proxy=False, person=False, named=True, other=True) == ("recipe", None)
    assert pick(recipe=False, proxy=True, person=False, named=True, other=False) == ("matched", "named")
    assert pick(recipe=False, proxy=True, person=False, named=False, other=True) == ("proxy", None)
    assert pick(recipe=False, proxy=False, person=False, named=False, other=True) == ("matched", "other")


def test_nfhs_upload_is_matched_with_the_dashboard_value(db, survey):  # noqa: F811
    llm_client.set_client(None)
    template_job.run(db, survey)
    out = client.get("/kpi/template", params={"survey_id": survey})
    assert out.status_code == 200, out.text
    row = _rows(out.json())[INST5]
    assert row["coverage"] == "matched" and row["match"]["how"] == "rule"
    assert row["match"]["source"] == "Website: health.example.gov.in"
    ctx = dashboard_context.get_context(db, survey)
    fig = ctx.by_id[row["match"]["figure_id"]]
    assert row["value"] == pytest.approx(suggestions.views(ctx, [fig])[fig.id][1])
    tb = _rows(out.json())[TB]
    assert tb["year_note"] == "Template asks for 2019-20; this value is for 2023-2024"


def test_match_whose_figure_is_gone(db, survey):  # noqa: F811
    template_store.replace_auto(db, survey, [Match(TB, "web:00000000000000000000000000000000:gone", "rule", "")])
    row = _rows(client.get("/kpi/template", params={"survey_id": survey}).json())[TB]
    assert row["coverage"] == "not_in_survey"
    assert "no longer" in row["reason"]


def test_without_the_table_recipes_only(db, census_hmis, monkeypatch):
    sid, _ = census_hmis
    monkeypatch.setattr(template_store, "load", lambda db, s: None)
    out = template_view.template(db, sid)
    assert "migration" in out["warning"]
    assert not any(r["coverage"] == "matched" for r in out["indicators"])
    assert _rows(out)[POP]["coverage"] == "recipe"


def test_filters(db, census_hmis):
    sid, _ = census_hmis
    only = template_view.template(db, sid, theme="Demographic", coverage="recipe")["indicators"]
    assert only and all(r["theme"] == "Demographic" and r["coverage"] == "recipe" for r in only)


def test_nothing_merged_is_404():
    resp = client.get("/kpi/template", params={"survey_id": new_survey()})
    assert resp.status_code == 404 and "no merged data" in resp.json()["detail"]


def test_state_only_survey_does_not_crash(db, monkeypatch):
    ctx = h.state_only_context()
    monkeypatch.setattr(dashboard_context, "get_context", lambda db, sid: ctx)
    rows = _rows(template_view.template(db, next(_ids)))
    assert rows["demographic__state"]["coverage"] == "recipe"
    assert rows["socio_economic__district"]["coverage"] == "unavailable"


def test_matched_figure_at_its_year_takes_the_full_year(db, census_hmis):
    sid, ctx = census_hmis
    f = ctx.by_id["KPI-10"]
    value, current = template_view._figure_value(ctx, f, ["2019-2020"])
    full = next(s for s in ctx.slices if s.year == "2019-2020" and s.period == h.FY)
    place, level = template_view._scope(ctx)
    expected = template_view.scope_values(ctx, full, place, [f], level=level).overall[f.id]
    assert current.key == full.key and value == pytest.approx(expected)
