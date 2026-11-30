"""Adding and removing a refresh's sources without editing its setup by hand.

GET    /workflows/{id}/sources/available   what the survey fetched but the refresh doesn't
POST   /workflows/{id}/sources             add one of those (with how often it refreshes)
DELETE /workflows/{id}/sources/{key}       stop refreshing a source (its data is kept)
"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import Job, WebTable, Workflow
from app.modules.workflows import runner

client = TestClient(app)
CENSUS_URL = "https://censusindia.gov.in/nada/index.php/api/"
HMIS_URL = "https://hmis.mohfw.gov.in/"
FEED = {"source": "feed", "feed_url": "https://dash.example/api/one", "path": "$.list"}
FEED_2 = {"source": "feed", "feed_url": "https://dash.example/api/two", "path": "$.list"}


@pytest.fixture(autouse=True)
def no_pool(monkeypatch):
    monkeypatch.setattr(runner._executor, "submit", lambda *a, **k: None)


def _census(sid):
    return {"survey_id": sid, "type": "api", "url": CENSUS_URL, "level": "district"}


def _hmis(sid):
    return {"survey_id": sid, "type": "api", "url": HMIS_URL, "batch_by": "year",
            "report_type": "9~F.1. Performance of Key HMIS Indicators(upto District Level)",
            "last_years": 2}


def _job(db, job_type, request):
    db.add(Job(job_type=job_type, status="succeeded", result={"request": request}))
    db.commit()


def _table(db, sid, name, page, locator, kind="table"):
    db.add(WebTable(survey_id=sid, name=name, page_url=page, kind=kind, source_locator=locator,
                    place_column="District", state_name="Bihar", year="2019-2020"))
    db.commit()


def _workflow(sid, sources):
    response = client.post("/workflows", json={
        "type": "etl_refresh", "survey_id": sid, "name": f"Survey {sid}",
        "config": {"survey_id": sid, "sources": sources}, "schedule": {"kind": "daily"}})
    assert response.status_code == 201, response.text
    return response.json()


def _census_hmis(sid):
    return [{"kind": "fetch", "key": "census", "label": "Census", "refresh": "once",
             "request": _census(sid)},
            {"kind": "fetch", "key": "hmis", "label": "HMIS", "refresh": "recent_years",
             "request": _hmis(sid)}]


def _available(wf):
    response = client.get(f"/workflows/{wf['id']}/sources/available")
    assert response.status_code == 200, response.text
    return response.json()["available"]


def test_lists_only_what_the_refresh_does_not_have(db):
    _job(db, "fetch", _census(4701))
    _job(db, "hmis_crawl", _hmis(4701))
    _table(db, 4701, "NFHS-5 districts", "https://files.example/nfhs.csv", {"kind": "table", "index": 0})
    wf = _workflow(4701, _census_hmis(4701))
    available = _available(wf)
    assert [a["label"] for a in available] == ["files.example"]
    item = available[0]
    assert item["kind"] == "web" and item["refresh"] == "once"
    assert item["tables"] == ["NFHS-5 districts"] and item["adds_to"] is None
    assert {o["refresh"] for o in item["options"]} == {"once", "every_run"}


def test_add_puts_it_in_the_refresh_without_fetching_it_again(db):
    _job(db, "fetch", _census(4702))
    _table(db, 4702, "NFHS-5 districts", "https://files.example/nfhs.csv", {"kind": "table", "index": 0})
    wf = _workflow(4702, _census_hmis(4702))
    key = _available(wf)[0]["key"]
    added = client.post(f"/workflows/{wf['id']}/sources", json={"key": key, "refresh": "once"})
    assert added.status_code == 200, added.text
    assert added.json()["version"] == wf["version"] + 1
    stored = db.get(Workflow, wf["id"])
    db.refresh(stored)
    assert key in [s["key"] for s in stored.config["sources"]]
    # Already fetched: a "once" source is not fetched again on the next run.
    assert stored.source_state[key]["last_status"] == "fetched"
    assert _available(wf) == []


def test_add_hmis_with_the_years_chosen(db):
    _job(db, "hmis_crawl", _hmis(4703))
    sources = [{"kind": "fetch", "key": "census", "label": "Census", "refresh": "once",
                "request": _census(4703)},
               {"kind": "web", "key": "web-dash", "label": "dash.example (live)",
                "page_url": "https://dash.example/", "refresh": "every_run",
                "tables": [{"locator": FEED, "name": "ABHA"}]}]
    wf = _workflow(4703, sources)
    hmis = next(a for a in _available(wf) if a["key"] == "hmis")
    assert hmis["refresh"] == "recent_years" and hmis["recent_years"] == 2
    assert {o["refresh"] for o in hmis["options"]} == {"recent_years", "once"}
    added = client.post(f"/workflows/{wf['id']}/sources",
                        json={"key": "hmis", "refresh": "recent_years", "recent_years": 3})
    assert added.status_code == 200, added.text
    source = next(s for s in added.json()["config"]["sources"] if s["key"] == "hmis")
    assert source["recent_years"] == 3 and source["request"]["report_type"].startswith("9~F.1")


def test_a_refresh_it_cannot_have_is_refused(db):
    _job(db, "hmis_crawl", _hmis(4704))
    wf = _workflow(4704, [_census_hmis(4704)[0],
                          {"kind": "web", "key": "web-dash", "label": "dash", "refresh": "every_run",
                           "page_url": "https://dash.example/",
                           "tables": [{"locator": FEED, "name": "ABHA"}]}])
    response = client.post(f"/workflows/{wf['id']}/sources",
                           json={"key": "hmis", "refresh": "every_run"})
    assert response.status_code == 422
    assert "HMIS" in response.text


def test_new_tables_on_a_refreshed_page_join_that_source(db):
    _table(db, 4705, "ABHA", "https://dash.example/", FEED, kind="feed")
    _table(db, 4705, "Cards", "https://dash.example/", FEED_2, kind="feed")
    wf = _workflow(4705, [*_census_hmis(4705),
                          {"kind": "web", "key": "web-dash-live", "label": "dash (live)",
                           "page_url": "https://dash.example/", "refresh": "every_run",
                           "tables": [{"locator": FEED, "name": "ABHA"}]}])
    available = _available(wf)
    assert len(available) == 1
    item = available[0]
    assert item["adds_to"] == "web-dash-live" and item["tables"] == ["Cards"]
    added = client.post(f"/workflows/{wf['id']}/sources", json={"key": item["key"]})
    assert added.status_code == 200, added.text
    web = [s for s in added.json()["config"]["sources"] if s["kind"] == "web"]
    assert len(web) == 1 and [t["name"] for t in web[0]["tables"]] == ["ABHA", "Cards"]
    assert _available(wf) == []


def test_unknown_key_404(db):
    wf = _workflow(4706, _census_hmis(4706))
    assert client.post(f"/workflows/{wf['id']}/sources", json={"key": "nope"}).status_code == 404


def test_remove_stops_refreshing_it(db):
    sources = [*_census_hmis(4707),
               {"kind": "web", "key": "web-dash", "label": "dash", "refresh": "every_run",
                "page_url": "https://dash.example/", "tables": [{"locator": FEED, "name": "ABHA"}]}]
    wf = _workflow(4707, sources)
    removed = client.delete(f"/workflows/{wf['id']}/sources/web-dash")
    assert removed.status_code == 200, removed.text
    assert [s["key"] for s in removed.json()["config"]["sources"]] == ["census", "hmis"]
    assert removed.json()["version"] == wf["version"] + 1


def test_remove_below_two_sources_is_refused(db):
    wf = _workflow(4708, _census_hmis(4708))
    response = client.delete(f"/workflows/{wf['id']}/sources/hmis")
    assert response.status_code == 422 and "at least two sources" in response.text
    assert client.delete(f"/workflows/{wf['id']}/sources/nope").status_code == 404


# --- a run adds what the survey fetched since -----------------------------------

def _run_context(db, wf_id):
    from types import SimpleNamespace
    from app.models import WorkflowRun
    from app.modules.workflows.etl.config import EtlConfig
    workflow = db.get(Workflow, wf_id)
    db.refresh(workflow)
    run = WorkflowRun(workflow_id=workflow.id, workflow_version=workflow.version, trigger="manual",
                      status="running")
    db.add(run)
    db.commit()
    return SimpleNamespace(db=db, workflow=workflow, run=run, state={},
                           config=EtlConfig.model_validate(workflow.config))


def test_a_run_adds_sources_fetched_since_with_their_usual_refresh(db):
    from app.modules.workflows.etl import steps
    wf = _workflow(4709, [_census_hmis(4709)[0],
                          {"kind": "web", "key": "web-dash-live", "label": "dash (live)",
                           "page_url": "https://dash.example/", "refresh": "every_run",
                           "tables": [{"locator": FEED, "name": "ABHA"}]}])
    _job(db, "fetch", _census(4709))
    _table(db, 4709, "ABHA", "https://dash.example/", FEED, kind="feed")
    # Since the setup: an HMIS fetch, another figure from the same dashboard, a file.
    _job(db, "hmis_crawl", _hmis(4709))
    _table(db, 4709, "Cards", "https://dash.example/", FEED_2, kind="feed")
    _table(db, 4709, "NFHS-5 districts", "https://files.example/nfhs.csv", {"kind": "table", "index": 0})
    ctx = _run_context(db, wf["id"])
    added = steps._add_new_sources(ctx)
    assert sorted(added) == ["Cards (to dash (live))", "HMIS", "files.example"]
    by_key = {s.key: s for s in ctx.config.sources}
    assert by_key["hmis"].refresh == "recent_years"
    assert [t.name for t in by_key["web-dash-live"].tables] == ["ABHA", "Cards"]
    assert ctx.run.workflow_version == wf["version"] + 1 == ctx.workflow.version
    assert ctx.state["added_sources"] == added
    # Nothing new the next time.
    from app.modules.workflows.etl import sources
    assert sources.sync(db, ctx.workflow) == [] and _available(wf) == []


def test_a_removed_source_is_not_added_back_until_added_by_hand(db):
    from app.modules.workflows.etl import sources
    _job(db, "fetch", _census(4710))
    _job(db, "hmis_crawl", _hmis(4710))
    _table(db, 4710, "ABHA", "https://dash.example/", FEED, kind="feed")
    sources_ = [*_census_hmis(4710),
                {"kind": "web", "key": "web-dash-live", "label": "dash (live)", "refresh": "every_run",
                 "page_url": "https://dash.example/", "tables": [{"locator": FEED, "name": "ABHA"}]}]
    wf = _workflow(4710, sources_)
    assert client.delete(f"/workflows/{wf['id']}/sources/web-dash-live").status_code == 200
    workflow = db.get(Workflow, wf["id"])
    db.refresh(workflow)
    assert sources.sync(db, workflow) == []
    assert _available(wf) == []
    again = client.post(f"/workflows/{wf['id']}/sources", json={"key": "web-dash-example-live"})
    assert again.status_code == 200, again.text
    assert again.json()["config"]["removed_sources"] == []
    assert "web-dash-example-live" in [s["key"] for s in again.json()["config"]["sources"]]


def test_the_report_says_what_was_added():
    from app.modules.workflows.etl.report import summary_text
    text = summary_text({"first_run": False, "added_sources": ["HMIS"], "kpi_changes": []})
    assert "Added to the refresh: HMIS." in text
