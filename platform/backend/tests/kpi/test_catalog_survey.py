"""`GET /kpi/catalog?survey_id=`: the theme table for one survey — only the themes its data
supports, counted by its coverage (computed = recipe + matched, unavailable = not_in_survey +
unavailable)."""
from fastapi.testclient import TestClient

from app.main import app
from app.modules.dashboard import context as dashboard_context
from app.modules.kpi import template_store, template_view
from tests.dashboard import helpers as h
from tests.kpi.test_template_view import census_hmis  # noqa: F401
from tests.web_warehouse.helpers import new_survey

client = TestClient(app)


def test_catalog_for_a_survey_counts_its_coverage(db, census_hmis):  # noqa: F811
    sid, _ = census_hmis
    r = client.get("/kpi/catalog", params={"survey_id": sid}).json()
    demo = r["by_theme"]["Demographic"]
    assert demo["computed"] == demo["detail"]["recipe"] + demo["detail"]["matched"]
    assert demo["unavailable"] == demo["detail"]["not_in_survey"] + demo["detail"]["unavailable"]
    assert "Communicable diseases" not in r["by_theme"]
    assert all("coverage" in i for i in r["indicators"])
    assert r["total"] == len(r["indicators"]) == sum(
        v["computed"] + v["proxy"] + v["unavailable"] for v in r["by_theme"].values())


def test_catalog_status_filter_uses_survey_meaning(db, census_hmis):  # noqa: F811
    sid, _ = census_hmis
    r = client.get("/kpi/catalog", params={"survey_id": sid, "status": "computed"}).json()
    assert r["indicators"] and all(i["coverage"] in ("recipe", "matched") for i in r["indicators"])


def test_catalog_without_survey_is_unchanged():
    r = client.get("/kpi/catalog").json()
    assert r["total"] == 227 and len(r["by_theme"]) == 8 and "coverage" not in r["indicators"][0]


def test_catalog_survey_with_no_supported_theme(db, monkeypatch):
    ctx = h.state_only_context()
    monkeypatch.setattr(dashboard_context, "get_context", lambda db, sid: ctx)
    monkeypatch.setattr(template_store, "load", lambda db, s: [])
    r = client.get("/kpi/catalog", params={"survey_id": 950_999}).json()
    assert r["by_theme"] == {} and r["note"] == template_view.NO_THEMES and r["indicators"] == []


def test_catalog_nothing_merged_is_404():
    assert client.get("/kpi/catalog", params={"survey_id": new_survey()}).status_code == 404
