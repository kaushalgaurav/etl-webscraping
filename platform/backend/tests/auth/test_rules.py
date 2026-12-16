"""Every endpoint has a rule, and the real app applies them (spec §7.2, §7.3, §8)."""
import importlib

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.core import access
from app.core.config import settings
from app.main import app
from app.models import Job
from app.models.dataset import Dataset
from app.models.scrape import ScrapeScan
from app.modules.jobs import service as jobs_service
from app.modules.uploads import service as uploads
from tests.auth import notes

client = TestClient(app)


@pytest.fixture(autouse=True)
def enforce(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "enforce")
    monkeypatch.setattr(settings, "auth_public_keys", notes.KEYS_SETTING)
    monkeypatch.setattr(jobs_service._executor, "submit", lambda *a, **k: None)
    access.reset_counters()


def routes():
    for route in app.routes:
        if isinstance(route, APIRoute):
            for method in route.methods:
                yield method, route.path


def test_every_route_has_a_rule():
    from app.core.access_rules import RULES
    missing = sorted(pair for pair in routes() if pair not in RULES)
    assert not missing, f"Routes without a rule in app/core/access_rules.py: {missing}"


def test_no_stale_rules():
    from app.core.access_rules import RULES
    stale = sorted(set(RULES) - set(routes()))
    assert not stale, f"Rules for routes that don't exist: {stale}"


def test_open_routes_need_no_note():
    assert client.get("/health").status_code == 200
    assert client.get("/dashboards/maps/in-states.geojson").status_code not in (401, 403, 503)


def test_signed_in_route():
    assert client.get("/connectors").status_code == 401
    assert client.get("/connectors", headers=notes.bearer(survey=None, access=None)).status_code == 200


def test_dashboard_view_other_survey():
    r = client.post("/dashboards/5/view", json={}, headers=notes.bearer())
    assert r.status_code == 403 and r.json()["code"] == "survey_mismatch"


def test_viewer_cannot_patch_config():
    r = client.patch("/dashboards/636/config", json={}, headers=notes.bearer())
    assert r.status_code == 403 and r.json()["code"] == "edit_required"


def test_text_survey_id_matches():
    r = client.get("/dashboard-report/options?survey_id=636", headers=notes.bearer())
    assert r.status_code not in (401, 403)


def test_job_of_other_survey(db):
    job = Job(job_type="fetch", status="queued", survey_id=5)
    db.add(job)
    db.commit()
    r = client.get(f"/jobs/{job.id}", headers=notes.bearer())
    assert r.status_code == 403 and r.json()["code"] == "survey_mismatch"
    assert client.get(f"/jobs/{job.id}", headers=notes.bearer(survey=5)).status_code == 200


def test_jobs_list_needs_survey(db):
    mine = Job(job_type="fetch", status="queued", survey_id=636)
    other = Job(job_type="fetch", status="queued", survey_id=5)
    db.add_all([mine, other])
    db.commit()
    r = client.get("/jobs", headers=notes.bearer())
    assert r.status_code == 403 and r.json()["code"] == "survey_required"
    r = client.get("/jobs?survey_id=636&limit=500", headers=notes.bearer())
    ids = {j["id"] for j in r.json()}
    assert r.status_code == 200 and mine.id in ids and other.id not in ids


def test_datasets_and_scans_lists_filter_by_survey(db):
    mine = Dataset(name="m", stage="raw", connector="census", survey_id=636)
    other = Dataset(name="o", stage="raw", connector="census", survey_id=5)
    db.add_all([mine, other])
    db.commit()
    ids = {d["id"] for d in client.get("/datasets?survey_id=636", headers=notes.bearer()).json()}
    assert mine.id in ids and other.id not in ids
    assert client.get("/scrape/scans?survey_id=636", headers=notes.bearer()).status_code == 200


def test_scan_records_note_survey(db):
    r = client.post("/scrape/scan", json={"url": "https://example.gov.in/stats"},
                    headers=notes.bearer(access="edit"))
    assert r.status_code == 202, r.text
    key = r.json()["result"]["request"]["scan_id"]
    scan = db.query(ScrapeScan).filter(ScrapeScan.external_id == uploads.parse_key(key)).one()
    assert scan.survey_id == 636
    assert db.get(Job, r.json()["id"]).survey_id == 636


def test_merge_body_dataset_other_survey(db):
    other = Dataset(name="o", stage="master", connector="census", survey_id=5)
    db.add(other)
    db.commit()
    r = client.post("/datasets/merge", json={"survey_id": 636, "dataset_ids": [other.id]},
                    headers=notes.bearer(access="edit"))
    assert r.status_code == 403 and r.json()["code"] == "survey_mismatch"


def test_sources_seed_admin_only():
    r = client.post("/sources/seed", headers=notes.bearer())
    assert r.status_code == 403 and r.json()["code"] == "admin_only"
    r = client.post("/sources/seed", headers=notes.bearer(role="admin", survey=None, access=None))
    assert r.status_code not in (401, 403)


def test_multipart_upload_passes_in_enforce(db):
    made = client.post("/uploads", json={"files": [{"name": "a.csv", "size": 30}]},
                       headers=notes.bearer(access="edit"))
    assert made.status_code == 201, made.text
    batch = uploads.get_batch(db, made.json()["upload_id"])
    assert batch.survey_id == 636
    link = made.json()["files"][0]["upload"]["url"]
    sent = client.post(link, files={"file": ("a.csv", b"District,Beds\nPatna,10\n")},
                       headers=notes.bearer(access="edit"))
    assert sent.status_code == 204, sent.text


def test_upload_read_job_belongs_to_survey(db):
    """The portal polls GET /jobs/{id} after Start: the read job must be the survey's."""
    note = notes.bearer(access="edit")
    made = client.post("/uploads", json={"files": [{"name": "b.csv", "size": 24}]}, headers=note).json()
    client.post(made["files"][0]["upload"]["url"], files={"file": ("b.csv", b"District,Beds\nGaya,1\n")},
                headers=note)
    started = client.post(f"/uploads/{made['upload_id']}/start", headers=note)
    assert started.status_code == 202, started.text
    assert client.get(f"/jobs/{started.json()['id']}", headers=notes.bearer()).status_code == 200


def test_docs_off_when_setting_false(monkeypatch):
    import app.main as main
    monkeypatch.setattr(settings, "api_docs", False)
    try:
        fresh = TestClient(importlib.reload(main).app)
        assert fresh.get("/docs").status_code == 404
        assert fresh.get("/openapi.json").status_code == 404
    finally:
        monkeypatch.setattr(settings, "api_docs", True)
        importlib.reload(main)


def test_cors_header_absent():
    r = client.get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_workflow_survey_inside_config_checked():
    r = client.post("/workflows", json={"type": "etl_refresh", "config": {"survey_id": 999}},
                    headers=notes.bearer(access="edit"))
    assert r.status_code == 403 and r.json()["code"] == "survey_mismatch"


def test_merge_clean_without_survey_admin_only():
    r = client.post("/datasets/merge/clean", json={"operations": []}, headers=notes.bearer(access="edit"))
    assert r.status_code == 403 and r.json()["code"] == "admin_only"


def test_enforce_without_keys_logs_at_startup(monkeypatch, caplog):
    import logging
    monkeypatch.setattr(settings, "auth_public_keys", "")
    with caplog.at_level(logging.ERROR, logger="app.access"):
        access.log_startup()
    assert any("PLATFORM_AUTH_PUBLIC_KEYS" in r.getMessage() for r in caplog.records)


def test_env_example_does_not_turn_auth_off():
    from pathlib import Path
    lines = (Path(__file__).resolve().parents[2] / ".env.example").read_text().splitlines()
    assert not any(line.strip().startswith("PLATFORM_AUTH_MODE=off") for line in lines)


def test_rule_object_kinds_exist():
    from app.core.access_rules import RULES
    from app.core.owners import KINDS
    for key, rule in RULES.items():
        kinds = [rule.obj] if rule.obj else []
        kinds += [kind for _, kind in rule.body_objects + rule.query_objects]
        assert set(kinds) <= KINDS, key


def test_frontend_guide_lists_every_rule():
    """docs/frontend-guide.md §11 tells the portal what each call's note must carry: kept in step."""
    from pathlib import Path
    from app.core.access_rules import RULES
    guide = (Path(__file__).resolve().parents[2] / "docs/frontend-guide.md").read_text()
    missing = [f"{m} {p}" for m, p in RULES if f"| `{m} {p}` |" not in guide]
    assert not missing, f"Add these calls to docs/frontend-guide.md §11: {missing}"
