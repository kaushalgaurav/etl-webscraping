"""`GET /kpi/indicators`: every figure a survey has, from any source, with the Dashboard's
own numbers. A Website-only survey: home and total deliveries for 4 districts + clinics."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.web_warehouse import service as web_service
from tests.web_warehouse.helpers import new_survey, saved_table
from tests.web_warehouse.test_merge import merged, web

client = TestClient(app)
ROWS = [["Patna", "5", "50"], ["Gaya", "3", "30"], ["Nalanda", "4", "40"], ["Muzaffarpur", "2", "20"]]


@pytest.fixture
def survey(db):
    s = new_survey()
    t = saved_table(db, s, ["District", "Home deliveries", "Total deliveries"], ROWS)
    web_service.build_clean(db, survey_id=s, table=t.key)
    web_service.build_master(db, survey_id=s, table=t.key)
    other = web(db, s, [["Patna", "7"], ["Gaya", "4"]], name="Clinics")
    merged(db, s, [], [t, other])
    return s


def _indicators(s: int, **params) -> dict:
    resp = client.get("/kpi/indicators", params={"survey_id": s, **params})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_lists_every_visible_figure_once(survey):
    ids = [r["figure_id"] for r in _indicators(survey)["indicators"]]
    figures = [f["id"] for f in client.get(f"/dashboards/{survey}/figures").json()]
    assert len(ids) == len(set(ids))
    assert set(ids) == set(figures)


def test_hidden_figure_left_out(survey):
    first = _indicators(survey)["indicators"][0]["figure_id"]
    resp = client.patch(f"/dashboards/{survey}/config",
                        json={"based_on_version": 0, "figures": {first: {"hidden": True}}})
    assert resp.status_code == 200, resp.text
    assert first not in [r["figure_id"] for r in _indicators(survey)["indicators"]]


def test_source_names_the_website(survey):
    rows = _indicators(survey)["indicators"]
    assert rows and all(r["source"] == "Website: health.example.gov.in" for r in rows)


def test_values_equal_the_dashboard_cards(survey):
    cards = client.post(f"/dashboards/{survey}/view", json={}).json()["cards"]
    rows = {r["figure_id"]: r for r in _indicators(survey)["indicators"]}
    checked = [c for c in cards if c["value"] is not None]
    assert checked
    for card in checked:
        assert rows[card["id"]]["value"] == pytest.approx(card["value"])
        assert rows[card["id"]]["available"] is True


def test_theme_counts_sum_to_rows(survey):
    out = _indicators(survey)
    assert sum(out["themes"].values()) == len(out["indicators"])
    assert all(r["theme"] in out["themes"] for r in out["indicators"])


def test_theme_filter(survey):
    out = _indicators(survey)
    theme = out["indicators"][0]["theme"]
    only = _indicators(survey, theme=theme)["indicators"]
    assert only and all(r["theme"] == theme for r in only)


def test_nothing_merged_is_404():
    resp = client.get("/kpi/indicators", params={"survey_id": new_survey()})
    assert resp.status_code == 404, resp.text
    assert "no merged data" in resp.json()["detail"]     # the survey's 404, not a missing route
