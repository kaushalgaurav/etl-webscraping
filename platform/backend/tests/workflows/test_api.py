"""Workflow endpoints (Task 14)."""
import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.models import Job, Workflow, WorkflowRun
from app.modules.workflows import runner

client = TestClient(app)
NIMBLI = settings.default_partner_id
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
    adopted = client.post("/workflows/etl_refresh/adopt", params={"survey_id": 1501})
    assert adopted.status_code == 200, adopted.text
    draft = adopted.json()["draft"]
    assert draft["type"] == "etl_refresh" and len(draft["config"]["sources"]) == 2
    created = client.post("/workflows",
                          json={**draft, "source_state": adopted.json()["source_state"]})
    assert created.status_code == 201, created.text
    wf = created.json()
    assert "partner_id" not in wf and db.get(Workflow, wf["id"]).partner_id == NIMBLI
    assert wf["schedule"]["time"] and wf["next_run_at"]
    got = client.get(f"/workflows/{wf['id']}").json()
    assert got["last_run"] is None and got["current_merge_dataset_id"] is None
    assert set(got["source_state"]) == {"census", "hmis"}
    listed = client.get("/workflows", params={"survey_id": 1501}).json()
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
    assert client.post("/workflows", json=body(1504)).status_code == 201
    assert client.post("/workflows", json=body(1504)).status_code == 409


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


def test_partner_not_exposed_other_partner_rows_hidden(db):
    """Partners are not exposed for now: the API always works on Nimbli's rows, ignores a
    partner_id in the address, and can't reach another partner's workflow."""
    wf = client.post("/workflows", params={"partner_id": 8}, json=body(1506)).json()
    assert db.get(Workflow, wf["id"]).partner_id == NIMBLI
    foreign = Workflow(type="etl_refresh", partner_id=NIMBLI + 1000, survey_id=1511, name="x",
                       config=config(1511), schedule={"kind": "manual"})
    db.add(foreign); db.commit()
    for params in ({}, {"partner_id": NIMBLI + 1000}):
        assert client.get(f"/workflows/{foreign.id}", params=params).status_code == 404
        assert client.post(f"/workflows/{foreign.id}/run", params=params).status_code == 404
        assert client.get("/workflows", params={**params, "survey_id": 1511}).json() == []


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


def test_snapshots_endpoint_and_no_notifications(db):
    wf = client.post("/workflows", json=body(1509)).json()
    assert client.get(f"/workflows/{wf['id']}/snapshots").json() == []
    # Notifications were removed (2026-12-02): the portal reads the runs instead.
    assert client.get("/notifications").status_code == 404
    assert client.post("/notifications/x/read").status_code == 404


def test_survey_id_taken_from_config_and_mismatch_refused(db):
    no_top = {**body(1510)}
    no_top.pop("survey_id")
    created = client.post("/workflows", json=no_top)
    assert created.status_code == 201 and created.json()["survey_id"] == 1510
    assert client.post("/workflows", json={**body(1511), "survey_id": 1512}).status_code == 422
    wf = created.json()
    moved = client.put(f"/workflows/{wf['id']}", json={"config": config(1513)})
    assert moved.status_code == 422 and "survey" in moved.text


def test_unmergeable_website_table_refused_when_needed(db):
    from app.models import WebTable
    page = "https://example.org/nfhs"
    db.add(WebTable(survey_id=1514, name="nfhs5", page_url=page,
                    source_locator={"kind": "table", "index": 0}, place_column="District",
                    state_name="Bihar", year="2019-2020"))
    db.commit()
    web = {"kind": "web", "key": "nfhs", "label": "NFHS", "page_url": page,
           "tables": [{"locator": {"kind": "table", "index": 0}, "name": "nfhs5"}]}
    hmis = config(1514)["sources"][1]
    response = client.post("/workflows", json={**body(1514),
                                               "config": {"survey_id": 1514,
                                                          "sources": [hmis, web]}})
    assert response.status_code == 422, response.text
    assert "nfhs5" in response.text
    # Census + HMIS reach two without the website table: fine.
    ok = client.post("/workflows", json={**body(1514), "config": {
        "survey_id": 1514, "sources": [*config(1514)["sources"], web]}})
    assert ok.status_code == 201, ok.text


def test_website_table_not_saved_yet_is_allowed(db):
    web = {"kind": "web", "key": "new", "label": "New page", "page_url": "https://new.example/x",
           "tables": [{"locator": {"kind": "table", "index": 1}, "name": "fresh"}]}
    hmis = config(1515)["sources"][1]
    response = client.post("/workflows", json={**body(1515), "config": {
        "survey_id": 1515, "sources": [hmis, web]}})
    assert response.status_code == 201, response.text


def test_adopt_one_source_refused_at_once(db):
    """A survey with only Census can't make a dashboard: the draft itself says so (it used to,
    before the two-source rule moved to where uploaded tables can be counted)."""
    db.add(Job(job_type="fetch", status="succeeded",
               result={"request": {"survey_id": 1502, "type": "api", "url": CENSUS_URL}}))
    db.commit()
    adopted = client.post("/workflows/etl_refresh/adopt", params={"survey_id": 1502})
    assert adopted.status_code == 422 and "at least two sources" in adopted.json()["detail"]
