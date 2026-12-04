"""Report endpoints: generate, list, status, open (local or S3) and designs."""
import time
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.main import app
from app.models import Job
from app.modules.dashboard_report import storage
from tests.web_warehouse.helpers import new_survey
from tests.web_warehouse.test_merge import merged, web

client = TestClient(app)


def _survey(db) -> int:
    s = new_survey()
    t = web(db, s, [["Patna", "5"], ["Gaya", "3"]])
    other = web(db, s, [["Patna", "7"]], name="Clinics")   # a merge needs two sources
    merged(db, s, [], [t, other])
    return s


def _wait(job_id: str) -> dict:
    for _ in range(150):
        status = client.get(f"/dashboard-report/reports/{job_id}").json()
        if status["status"] in ("succeeded", "failed"):
            return status
        time.sleep(0.1)
    raise AssertionError(status)


def test_reports_job_end_to_end_local(db):
    s = _survey(db)
    resp = client.post("/dashboard-report/reports", json={
        "survey_id": s, "places": [{"state": "All India"}], "all_states": True, "survey_name": "Demo"})
    assert resp.status_code == 202, resp.text
    assert resp.json()["design"] == "blocks"
    status = _wait(resp.json()["job_id"])
    assert status["status"] == "succeeded", status
    files = status["files"]
    assert [f["place"] for f in files] == ["All India", "Bihar"]
    assert all(f["layout"] == "simple" and f["stored"] == "local" for f in files)   # no browser in tests
    pdf = client.get(files[1]["url"])
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert "inline" in pdf.headers["content-disposition"]
    assert "attachment" in client.get(files[1]["url"] + "?download=true").headers["content-disposition"]
    assert client.get(f"/dashboard-report/reports/{status['job_id']}/files/../../x.pdf").status_code == 404
    zipped = client.get(status["zip_url"])
    assert zipped.status_code == 200 and zipped.content[:2] == b"PK"


def test_validation_422s(db):
    s = _survey(db)
    url = "/dashboard-report/reports"
    assert client.post(url, json={"survey_id": s}).status_code == 422
    bad_design = client.post(url, json={"survey_id": s, "places": [{"state": "Bihar"}], "design": "neon"})
    assert bad_design.status_code == 422 and "Unknown design" in bad_design.text
    bad_period = client.post(url, json={"survey_id": s, "places": [{"state": "Bihar"}],
                                        "filters": {"period": "1999-2000|X"}})
    assert bad_period.status_code == 422
    assert client.post(url, json={"survey_id": s, "places": ["Bihar"]}).status_code == 422   # old body
    assert client.post(url, json={"survey_id": new_survey(), "places": [{"state": "Bihar"}]}).status_code == 404


def test_default_design_is_last_used(db):
    s = _survey(db)
    first = client.post("/dashboard-report/reports", json={"survey_id": s, "places": [{"state": "Bihar"}],
                                                          "design": "mosaic"})
    _wait(first.json()["job_id"])
    second = client.post("/dashboard-report/reports", json={"survey_id": s, "places": [{"state": "Bihar"}]})
    assert second.json()["design"] == "mosaic"
    _wait(second.json()["job_id"])


def test_history_lists_survey_reports_newest_first(db):
    s = _survey(db)
    ids = []
    for design in ("triangles", "blocks"):
        r = client.post("/dashboard-report/reports", json={"survey_id": s, "places": [{"state": "Bihar"}],
                                                          "design": design})
        ids.append(r.json()["job_id"])
        _wait(ids[-1])
    listed = client.get("/dashboard-report/reports", params={"survey_id": s}).json()["reports"]
    assert [r["job_id"] for r in listed] == ids[::-1]
    assert listed[0]["design"] == "blocks" and listed[0]["files"][0]["url"]


def test_s3_file_redirects_to_presigned_link(db, monkeypatch):
    job = Job(job_type="state_reports", status="succeeded",
              result={"request": {"survey_id": 9101, "design": "blocks"},
                      "files": [{"place": "Bihar", "slug": "bihar", "status": "succeeded", "error": None,
                                 "stored": "s3"}]})
    db.add(job)
    db.commit()
    link = "https://bucket.s3.amazonaws.com/x?sig=1"
    monkeypatch.setattr(storage, "link", lambda job_id, slug, download=False: (link, datetime.now(timezone.utc)))
    r = client.get(f"/dashboard-report/reports/{job.id}/files/bihar.pdf", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == link
    f = client.get(f"/dashboard-report/reports/{job.id}").json()["files"][0]
    assert f["presigned_url"] == link and f["expires_at"]


def test_old_jobs_still_listed_and_downloadable(db):
    old_request = {"survey_id": 9102, "period": None, "places": ["Bihar"], "all_states": False,
                   "cards": None, "headline": None}
    job = Job(job_type="state_reports", status="succeeded",
              result={"request": old_request,
                      "files": [{"place": "Bihar", "slug": "bihar", "status": "succeeded", "error": None}]})
    db.add(job)
    db.commit()
    storage.put(job.id, "bihar", b"%PDF-old")
    listed = client.get("/dashboard-report/reports", params={"survey_id": 9102})
    assert listed.status_code == 200
    item = listed.json()["reports"][0]
    assert item["design"] is None and item["files"][0]["stored"] == "local"
    assert client.get(f"/dashboard-report/reports/{job.id}").status_code == 200
    got = client.get(item["files"][0]["url"])
    assert got.status_code == 200 and got.content == b"%PDF-old"


def test_designs_endpoint():
    body = client.get("/dashboard-report/designs").json()
    assert [d["key"] for d in body] == ["radial_tiles", "triangles", "mosaic", "blocks"]


def test_old_fields_are_refused_not_ignored(db):
    s = _survey(db)
    r = client.post("/dashboard-report/reports", json={"survey_id": s, "all_states": True,
                                                       "period": "2023-2024|MonthUpToMarch"})
    assert r.status_code == 422 and "period" in r.text
