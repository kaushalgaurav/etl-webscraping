"""Filter options and scope resolution for /dashboards."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.dashboard import filters, scope
from app.modules.dashboard.scope import FilterError, Filters
from tests.dashboard import helpers as h
from tests.web_warehouse.helpers import new_survey
from tests.web_warehouse.test_merge import merged, web

client = TestClient(app)


def _bihar_only():
    df = h.merged_frame()
    return df[df["state_name_hmis"] == "Bihar"]


def test_defaults_all_india_state_level():
    ctx = h.context()
    opts = filters.options(ctx, Filters(), themes={})
    assert opts["defaults"]["state"] is None and opts["defaults"]["level"] == "state"
    assert opts["defaults"]["period"] == f"{h.YEARS[1]}|{h.FY}"
    assert [s["name"] for s in opts["states"]] == sorted(h.STATES)
    bihar = next(s for s in opts["states"] if s["name"] == "Bihar")
    assert bihar["count"] == 6
    assert opts["districts"] == []
    assert {p["key"] for p in opts["periods"]} == {f"{y}|{p}" for y in h.YEARS for p in (h.FY, h.Q1)}
    assert all(p["count"] > 0 for p in opts["periods"])
    sc = scope.resolve(ctx, Filters())
    assert (sc.name, sc.level, sc.sub_level, sc.state) == ("All India", "state", "state", None)


def test_one_state_survey_defaults_to_that_state():
    ctx = h.context(_bihar_only())
    opts = filters.options(ctx, Filters(), themes={})
    assert opts["defaults"]["state"] == "Bihar" and opts["defaults"]["level"] == "district"
    sc = scope.resolve(ctx, Filters())
    assert (sc.name, sc.state, sc.sub_level) == ("Bihar", "Bihar", "district")


def test_mixed_survey_stays_all_india():
    ctx = h.context(_bihar_only(), h.state_frame())
    opts = filters.options(ctx, Filters(), themes={})
    assert opts["defaults"]["state"] is None
    # States with only state-level values are still offered.
    assert "Kerala" in [s["name"] for s in opts["states"]]
    assert scope.resolve(ctx, Filters()).name == "All India"


def test_districts_listed_only_for_chosen_state_with_counts():
    ctx = h.context()
    opts = filters.options(ctx, Filters(state="Kerala"), themes={})
    assert [d["name"] for d in opts["districts"]] == ["Kozhikode", "Thrissur", "Wayanad"]
    assert all(d["count"] > 0 for d in opts["districts"])
    sc = scope.resolve(ctx, Filters(state="Kerala", district="Wayanad"))
    assert (sc.name, sc.level, sc.district) == ("Wayanad, Kerala", "district", "Wayanad")
    sc = scope.resolve(ctx, Filters(state="Kerala"))
    assert (sc.level, sc.sub_level) == ("district", "district")


def test_resolve_unknown_state_or_district_of_other_state_raises_filter_error():
    ctx = h.context()
    with pytest.raises(FilterError):
        scope.resolve(ctx, Filters(state="Atlantis"))
    with pytest.raises(FilterError):
        scope.resolve(ctx, Filters(state="Kerala", district="Patna"))
    with pytest.raises(FilterError):
        scope.resolve(ctx, Filters(district="Patna"))


def test_unknown_period_raises():
    with pytest.raises(FilterError):
        scope.resolve(h.context(), Filters(period="1999|MonthUpToMarch"))


def test_filters_round_trip():
    f = Filters.from_dict({"state": "Bihar", "period": "x", "junk": 1})
    assert f == Filters(state="Bihar", period="x")
    assert Filters.from_dict(f.to_dict()) == f
    assert Filters.from_dict(None) == Filters()


def test_api_filters_200_and_404_for_unmerged_survey(db):
    s = new_survey()
    t = web(db, s, [["Patna", "5"], ["Gaya", "3"]])
    other = web(db, s, [["Patna", "7"]], name="Clinics")
    merged(db, s, [], [t, other])
    resp = client.get(f"/dashboards/{s}/filters")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["defaults"]["state"] == "Bihar"
    assert [d["name"] for d in body["districts"]] == ["Gaya", "Patna"]
    assert client.get(f"/dashboards/{s}/filters", params={"state": "Atlantis"}).status_code == 422
    assert client.get(f"/dashboards/{new_survey()}/filters").status_code == 404
