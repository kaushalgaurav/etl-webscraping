"""End to end: suggest (job) → add → the KPI is a Dashboard figure with the same value →
remove. A Website-only survey: one table with home and total deliveries for 4 districts."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.llm import client as llm_client
from app.llm.client import FakeLlm, LlmReply
from app.main import app
from app.models import DashKpi
from app.modules.dashboard import context as dashboard_context
from app.modules.web_warehouse import service as web_service
from tests.web_warehouse.helpers import new_survey, saved_table
from tests.web_warehouse.test_merge import merged, web

client = TestClient(app)
HOME, TOTAL = "web_deliveries_home_deliveries", "web_deliveries_total_deliveries"
ROWS = [["Patna", "5", "50"], ["Gaya", "3", "30"], ["Nalanda", "4", "40"], ["Muzaffarpur", "2", "20"]]


def _wait(job_id: str) -> dict:
    for _ in range(150):
        job = client.get(f"/jobs/{job_id}").json()
        if job["status"] in ("succeeded", "failed"):
            return job
        time.sleep(0.1)
    raise AssertionError(job)


@pytest.fixture
def survey(db):
    s = new_survey()
    t = saved_table(db, s, ["District", "Home deliveries", "Total deliveries"], ROWS)
    web_service.build_clean(db, survey_id=s, table=t.key)
    web_service.build_master(db, survey_id=s, table=t.key)
    other = web(db, s, [["Patna", "7"]], name="Clinics")    # a merge needs two sources
    merged(db, s, [], [t, other])
    yield s
    llm_client.set_client(None)
    db.query(DashKpi).filter(DashKpi.survey_id == s).delete()
    db.commit()


def _suggest(s: int) -> dict:
    llm_client.set_client(FakeLlm([LlmReply(content=json.dumps({"suggestions": [{
        "name": "Home delivery share", "definition": "Share of deliveries at home.",
        "numerator": HOME, "denominator": TOTAL, "scale": 100, "unit": "%",
        "direction": "down", "theme": "Maternal Health", "why": "Home deliveries are riskier."}]}))]))
    resp = client.post("/kpi/suggestions", json={"survey_id": s})
    assert resp.status_code == 202, resp.text
    job = _wait(resp.json()["job_id"])
    assert job["status"] == "succeeded", job
    return job["result"]


def test_suggest_add_show_remove(db, survey):
    s = survey
    result = _suggest(s)
    [suggestion] = result["suggestions"]
    assert suggestion["value"] == pytest.approx(10.0) and suggestion["value_text"] == "10.0%"
    assert suggestion["formula"] == "Home deliveries ÷ Total deliveries × 100"
    assert client.get("/kpi/suggestions", params={"survey_id": s}).json() == result["suggestions"]

    before = client.post(f"/dashboards/{s}/view", json={}).json()
    added = client.post("/kpi/added", json={"survey_id": s, "suggestion_id": suggestion["id"],
                                            "user_id": "admin-1"})
    assert added.status_code == 201, added.text
    fid = added.json()["figure_id"]

    figure = next(f for f in client.get(f"/dashboards/{s}/figures").json() if f["id"] == fid)
    assert figure["label"] == "Home delivery share" and figure["direction"] == "down"

    after = client.post(f"/dashboards/{s}/view", json={}).json()
    assert [c["id"] for c in after["cards"]] == [c["id"] for c in before["cards"]]   # opt-in only
    assert after["filters"]["indicator"] == before["filters"]["indicator"]
    chosen = client.post(f"/dashboards/{s}/view", json={"filters": {"indicator": fid}})
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["filters"]["indicator"] == fid

    rows = client.get("/kpi/dashboard", params={"survey_id": s}).json()["added"]
    assert [r["name"] for r in rows] == ["Home delivery share"]
    assert rows[0]["latest_snapshot"] == pytest.approx(10.0) and rows[0]["available"] is True
    assert rows[0]["figure_id"] == fid and rows[0]["source_formula"] == suggestion["formula"]

    gone = client.delete(f"/kpi/added/{added.json()['id']}", params={"survey_id": s})
    assert gone.status_code == 204
    assert client.get("/kpi/dashboard", params={"survey_id": s}).json()["added"] == []
    ids = [f["id"] for f in client.get(f"/dashboards/{s}/figures").json()]
    assert fid not in ids


def test_added_kpi_missing_columns(db, survey, monkeypatch):
    s = survey
    [suggestion] = _suggest(s)["suggestions"]
    client.post("/kpi/added", json={"survey_id": s, "suggestion_id": suggestion["id"]})
    row = db.query(DashKpi).filter(DashKpi.survey_id == s, DashKpi.status == "added").one()
    row.denominator = row.denominator_key = "web_gone_total"   # as if a later merge lost it
    row.denominator_label = "Total deliveries"
    db.commit()
    dashboard_context.invalidate(s)
    [listed] = client.get("/kpi/dashboard", params={"survey_id": s}).json()["added"]
    assert listed["available"] is False and "Total deliveries is no longer" in listed["reason"]
    ids = [f["id"] for f in client.get(f"/dashboards/{s}/figures").json()]
    assert listed["figure_id"] not in ids
    assert client.post(f"/dashboards/{s}/view", json={}).status_code == 200


def test_api_errors(db, survey):
    s = survey
    assert client.post("/kpi/added", json={"survey_id": s, "suggestion_id": "nope"}).status_code == 404
    assert client.delete("/kpi/added/nope", params={"survey_id": s}).status_code == 404
    assert client.post("/kpi/suggestions", json={"survey_id": 987654}).status_code == 404


def test_failed_model_call_fails_the_job(db, survey):
    from app.llm.client import LlmUnavailable
    llm_client.set_client(FakeLlm([LlmUnavailable("timeout")]))
    job = _wait(client.post("/kpi/suggestions", json={"survey_id": survey}).json()["job_id"])
    assert job["status"] == "failed" and "assistant is unavailable" in job["error"]


def test_daily_limit_refuses_before_queueing(db, survey, monkeypatch):
    from app.modules.agent import limits
    monkeypatch.setattr(limits, "tokens_today", lambda db, since: 10**9)
    from app.core.config import settings
    monkeypatch.setattr(settings, "llm_daily_tokens", 1000)
    for path, body in (("/kpi/suggestions", {"survey_id": survey}), ("/kpi/generate", {"survey_id": survey}),
                       ("/kpi", {"survey_id": survey, "prompt": "top districts"})):
        resp = client.post(path, json=body)
        assert resp.status_code == 429 and "usage limit" in resp.json()["detail"], path
