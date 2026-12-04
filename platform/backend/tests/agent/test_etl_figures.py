"""The assistant's tools read the same figures as the report: kinds, rates, periods, names."""
from datetime import datetime, timezone

import pandas as pd
import pytest

from app.modules.agent.capabilities.etl import figures as etl_figures
from app.modules.agent.capabilities.etl import tools as etl_tools
from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report.webinfo import WebInfo
from app.modules.merging import survey

from tests.agent.test_etl_capability import scope, tool

AS_OF = datetime(2026, 12, 2, tzinfo=timezone.utc)
MAT, DEL = "web_maternal_deaths_maternal_deaths", "web_deliveries_deliveries"
RATE = "rate_maternal_deaths_per_1000_deliveries__1"
ROWS = [(176, "East Khasi Hills", 30, 9000), (174, "West Khasi Hills", 20, 2000), (175, "Ribhoi", 5, 1000)]


def frame() -> pd.DataFrame:
    return pd.DataFrame([{"unique_id": u, "web_state_name": "Meghalaya", "web_district_name": n,
                          "year": "2026-2027", MAT: float(m), DEL: float(d), "survey_id": 2201}
                         for u, n, m, d in ROWS])


def info(table_id):
    return WebInfo(table_id=table_id, table_name="t", site="dash.example.in", figure="x", kind="count",
                   admin_kind=False, undated=True, as_of=AS_OF)


@pytest.fixture
def web_survey(monkeypatch):
    monkeypatch.setattr(survey, "load_dashboard", lambda db_, sid=None: frame())
    catalog = figs.catalog(frame(), web_labels={MAT: "Maternal deaths", DEL: "Deliveries"},
                           web_info={MAT: info(1), DEL: info(2)})
    monkeypatch.setattr(etl_figures, "survey_figures", lambda db_, sid: {f.id: f for f in catalog})
    return scope(2201)


def test_count_is_summed_even_if_model_asks_mean(db, web_survey):
    out = tool("aggregate").handler(db, web_survey, {"column": MAT, "agg": "mean"})
    assert out["overall"][MAT]["value"] == 55
    assert (out["name"], out["kind"], out["direction"]) == ("Maternal deaths", "count", "down")


def test_derived_rate_aggregates_as_ratio(db, web_survey):
    out = tool("aggregate").handler(db, web_survey, {"column": RATE, "state": "Meghalaya"})
    assert out["overall"][RATE]["value"] == pytest.approx(55 / 12000 * 1000, abs=1e-3)
    assert out["kind"] == "rate" and "Maternal deaths" in out["based_on"]


def test_period_text_replaces_financial_year(db, web_survey):
    out = tool("aggregate").handler(db, web_survey, {"column": DEL})
    assert out["period"] == "total up to 02 Dec 2026"
    assert "2026-2027" not in out["summary"]


def test_group_rows_have_names_not_codes(db, web_survey):
    out = tool("aggregate").handler(db, web_survey, {"column": RATE, "state": "Meghalaya",
                                                       "group_by": "district"})
    rows = {r["name"]: r for r in out["groups"]}
    assert set(rows) == {"East Khasi Hills", "West Khasi Hills", "Ribhoi"}
    assert all("key" not in r and "176" not in str(r) for r in out["groups"])
    assert rows["West Khasi Hills"]["value"] == 10


def test_list_columns_shows_kind_period_and_rates(db, web_survey, monkeypatch):
    monkeypatch.setattr(etl_tools, "column_list", lambda db_, p, s: [
        {"column": MAT, "name": "Maternal deaths (website)", "source": "web"},
        {"column": DEL, "name": "Deliveries (website)", "source": "web"}])
    out = tool("list_columns").handler(db, web_survey, {})
    by_column = {c["column"]: c for c in out["columns"]}
    assert by_column[MAT]["kind"] == "count" and by_column[MAT]["direction"] == "down"
    assert by_column[MAT]["period"] == "total up to 02 Dec 2026"
    assert by_column[RATE]["name"] == "Maternal deaths per 1,000 deliveries" and by_column[RATE]["kind"] == "rate"


def test_grouped_count_brings_its_rate(db, web_survey):
    out = tool("aggregate").handler(db, web_survey, {"column": MAT, "state": "Meghalaya", "group_by": "district"})
    rows = {r["name"]: r for r in out["groups"]}
    assert rows["West Khasi Hills"]["Maternal deaths per 1,000 deliveries"] == 10
    assert out["compare_with"]["column"] == RATE
    assert "fairer" in out["compare_with"]["why"]


def test_ungrouped_count_has_no_rate_columns(db, web_survey):
    out = tool("aggregate").handler(db, web_survey, {"column": MAT})
    assert "compare_with" not in out


def test_grouped_rate_rows_carry_their_gap_from_the_state(db, web_survey):
    out = tool("aggregate").handler(db, web_survey, {"column": RATE, "state": "Meghalaya", "group_by": "district"})
    state = out["overall"][RATE]["value"]
    rows = {r["name"]: r for r in out["groups"]}
    assert rows["West Khasi Hills"]["difference_from_state"] == round(10 - state, 2)
    assert "web_" not in out["summary"]   # readable names, never column ids
