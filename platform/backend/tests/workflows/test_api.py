"""Workflow and notification endpoints (Task 14)."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import Job, Workflow, WorkflowRun
from app.modules.workflows import runner

client = TestClient(app)
CENSUS_URL = "https://censusindia.gov.in/nada/index.php/api/"
HMIS_URL = "https://hmis.mohfw.gov.in/"


def config(survey_id, with_hmis=True):
    sources = [{"kind": "fetch", "key": "census", "label": "Census", "refresh": "once",
                "request": {"survey_id": survey_id, "type": "api", "url": CENSUS_URL}}]
    if with_hmis:
        sources.append({"kind": "fetch", "key": "hmis", "label": "HMIS",
                        "refresh": "recent_years",
                        "request": {"survey_id": survey_id, "type": "api", "url": HMIS_URL}})
    return {"survey_id": survey_id, "sources": sources}


def body(survey_id, **extra):
    return {"type": "etl_refresh", "survey_id": survey_id, "name": f"Survey {survey_id}",
            "config": config(survey_id), "schedule": {"kind": "daily"}, **extra}


@pytest.fixture(autouse=True)
def no_pool(monkeypatch):
    monkeypatch.setattr(runner._executor, "submit", lambda *a, **k: None)


def test_adopt_then_create_then_get(db):
    for job_type, request in (("fetch", {"survey_id": 1501, "type": "api", "url": CENSUS_URL}),
                              ("hmis_crawl", {"survey_id": 1501, "type": "api", "url": HMIS_URL})):
        db.add(Job(job_type=job_type, status="succeeded", result={"request": request}))
    db.commit()
    adopted = client.post("/workflows/etl_refresh/adopt", params={"survey_id": 1501, "partner_id": 5})
    assert adopted.status_code == 200, adopted.text
    draft = adopted.json()["draft"]
    assert draft["type"] == "etl_refresh" and len(draft["config"]["sources"]) == 2
    created = client.post("/workflows", params={"partner_id": 5},
                          json={**draft, "source_state": adopted.json()["source_state"]})
    assert created.status_code == 201, created.text
    wf = created.json()
    assert wf["partner_id"] == 5 and wf["schedule"]["time"] and wf["next_run_at"]
    got = client.get(f"/workflows/{wf['id']}", params={"partner_id": 5}).json()
    assert got["last_run"] is None and got["current_merge_dataset_id"] is None
    assert set(got["source_state"]) == {"census", "hmis"}
    listed = client.get("/workflows", params={"partner_id": 5, "survey_id": 1501}).json()
    assert [w["id"] for w in listed] == [wf["id"]]


def test_adopt_nothing_404():
    assert client.post("/workflows/etl_refresh/adopt", params={"survey_id": 159999}).status_code == 404


def test_create_rejects_single_source_422():
    bad = {**body(1502), "config": config(1502, with_hmis=False)}
    response = client.post("/workflows", json=bad)
    assert response.status_code == 422
    assert "at least two sources" in response.text


def test_create_unknown_type_422():
    assert client.post("/workflows", json={**body(1503), "type": "nope"}).status_code == 422


def test_create_twice_409():
    assert client.post("/workflows", params={"partner_id": 6}, json=body(1504)).status_code == 201
    assert client.post("/workflows", params={"partner_id": 6}, json=body(1504)).status_code == 409


def test_run_now_twice_conflicts(db):
    wf = client.post("/workflows", json=body(1505)).json()
    first = client.post(f"/workflows/{wf['id']}/run")
    assert first.status_code == 202 and first.json()["run_id"]
    assert db.get(WorkflowRun, first.json()["run_id"]).status == "queued"
    assert client.post(f"/workflows/{wf['id']}/run").status_code == 409
    runs = client.get(f"/workflows/{wf['id']}/runs").json()
    assert [r["id"] for r in runs] == [first.json()["run_id"]]
    run = client.get(f"/workflows/runs/{first.json()['run_id']}").json()
    assert run["status"] == "queued" and run["steps"] == []


def test_other_partner_gets_404():
    wf = client.post("/workflows", params={"partner_id": 8}, json=body(1506)).json()
    assert client.get(f"/workflows/{wf['id']}", params={"partner_id": 9}).status_code == 404
    assert client.get(f"/workflows/{wf['id']}").status_code == 404
    assert client.post(f"/workflows/{wf['id']}/run", params={"partner_id": 9}).status_code == 404
    assert client.get("/workflows", params={"partner_id": 9, "survey_id": 1506}).json() == []


def test_report_download_404_without_report(db):
    wf = client.post("/workflows", json=body(1507)).json()
    run_id = client.post(f"/workflows/{wf['id']}/run").json()["run_id"]
    assert client.get(f"/workflows/runs/{run_id}/report.pdf").status_code == 404
    assert client.get("/workflows/runs/nope/report.pdf").status_code == 404


def test_put_config_bumps_version_and_schedule_sets_next_run(db):
    wf = client.post("/workflows", json={**body(1508), "schedule": {"kind": "manual"}}).json()
    assert wf["next_run_at"] is None and wf["version"] == 1
    new_config = config(1508)
    new_config["checks"] = {"row_drop_pct": 10, "kpi_jump_pct": 25}
    updated = client.put(f"/workflows/{wf['id']}", json={
        "config": new_config, "schedule": {"kind": "weekly", "time": "03:00", "weekday": 2}}).json()
    assert updated["version"] == 2 and updated["next_run_at"]
    renamed = client.put(f"/workflows/{wf['id']}", json={"name": "Renamed"}).json()
    assert renamed["version"] == 2 and renamed["name"] == "Renamed"
    bad = client.put(f"/workflows/{wf['id']}", json={"config": config(1508, with_hmis=False)})
    assert bad.status_code == 422


def test_snapshots_and_notifications_endpoints(db):
    wf = client.post("/workflows", params={"partner_id": 10}, json=body(1509)).json()
    assert client.get(f"/workflows/{wf['id']}/snapshots", params={"partner_id": 10}).json() == []
    from app.modules.workflows import notifications
    note = notifications.notify(db, 10, "refresh_succeeded", "Done", "ok")
    listed = client.get("/notifications", params={"partner_id": 10}).json()
    assert note.id in [n["id"] for n in listed]
    assert client.post(f"/notifications/{note.id}/read", params={"partner_id": 10}).status_code == 204
    unread = client.get("/notifications", params={"partner_id": 10, "unread_only": True}).json()
    assert note.id not in [n["id"] for n in unread]
    assert client.post(f"/notifications/{note.id}/read", params={"partner_id": 11}).status_code == 404
