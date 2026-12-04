"""The state_reports job: one PDF per place, from the dashboard view, stored."""
import json
import re
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.models import Job
from app.modules.dashboard import service
from app.modules.dashboard_report import printer, reports, storage
from app.modules.dashboard_report.storage import StorageError
from tests.dashboard import helpers as h

FAKE_PDF = b"%PDF-1.7 fake /Type /Page"


class FakePrinter:
    """Stands in for Chrome: records each page and returns a tiny PDF."""
    pages: list[str] = []
    unavailable = False

    def __init__(self, on_wait=None):
        self.blocked, self.errors = [], 0

    def __enter__(self):
        if FakePrinter.unavailable:
            raise printer.BrowserUnavailable("no chromium here")
        return self

    def __exit__(self, *exc):
        return None

    def pdf(self, html, timeout_s=60):
        FakePrinter.pages.append(html)
        return FAKE_PDF


class FakeJob:
    id = "job1"


@pytest.fixture
def env(monkeypatch, tmp_path):
    box = {"ctx": h.context()}
    monkeypatch.setattr(service, "get_context", lambda db, sid: box["ctx"])
    monkeypatch.setattr(reports.printer, "Printer", FakePrinter)
    monkeypatch.setattr(settings, "reports_dir", tmp_path)
    FakePrinter.pages, FakePrinter.unavailable = [], False
    calls = []
    return {"calls": calls, "update": lambda **f: calls.append(f), "tmp": tmp_path}


def _payload(**over):
    p = {"survey_id": 1, "filters": {}, "places": [], "all_states": False, "design": "blocks",
         "survey_name": "S"}
    p.update(over)
    return p


def _files(env):
    return [c["result"] for c in env["calls"] if "result" in c][-1]["files"]


def _final(env):
    return [c for c in env["calls"] if c.get("status")][-1]


def test_one_pdf_per_place_with_labels_and_slugs(db, env):
    reports.run_job(db, FakeJob(), _payload(places=[{"state": "All India"}, {"state": "Bihar"},
                                                    {"state": "Bihar", "district": "Patna"}]), env["update"])
    files = _files(env)
    assert [(f["place"], f["slug"], f["status"], f["layout"]) for f in files] == [
        ("All India", "all-india", "succeeded", "themed"), ("Bihar", "bihar", "succeeded", "themed"),
        ("Patna, Bihar", "patna-bihar", "succeeded", "themed")]
    assert all(f["stored"] == "local" and f["design"] == "blocks" and f["pages"] == 1 for f in files)
    assert storage.local_path("job1", "patna-bihar").read_bytes() == FAKE_PDF
    assert _final(env)["status"] == "succeeded" and _final(env)["progress"] == "Done: 3 of 3 report(s)"
    assert "S" in FakePrinter.pages[0]


def test_all_states_adds_every_state(db, env):
    reports.run_job(db, FakeJob(), _payload(places=[{"state": "All India"}], all_states=True), env["update"])
    assert [f["place"] for f in _files(env)] == ["All India"] + sorted(h.STATES)


def test_place_without_values_fails_alone(db, env):
    reports.run_job(db, FakeJob(), _payload(places=[{"state": "Bihar"}, {"state": "Atlantis"}]), env["update"])
    files = _files(env)
    assert files[0]["status"] == "succeeded"
    assert files[1]["status"] == "failed" and "Atlantis" in files[1]["error"]
    assert _final(env)["status"] == "succeeded"


def test_upload_failure_fails_the_place_only(db, env, monkeypatch):
    real_put = storage.put

    def put(job_id, slug, data):
        if slug == "bihar":
            raise StorageError("Could not store the PDF: access denied")
        return real_put(job_id, slug, data)

    monkeypatch.setattr(reports.storage, "put", put)
    reports.run_job(db, FakeJob(), _payload(places=[{"state": "Bihar"}, {"state": "Kerala"}]), env["update"])
    files = _files(env)
    assert files[0]["status"] == "failed" and files[0]["error"].startswith("Could not store the PDF")
    assert files[1]["status"] == "succeeded"
    assert not storage.local_path("job1", "bihar").exists()


def test_no_browser_simple_layout_for_states_district_fails(db, env):
    FakePrinter.unavailable = True
    reports.run_job(db, FakeJob(), _payload(places=[{"state": "Bihar"}, {"state": "Bihar", "district": "Patna"}]),
                    env["update"])
    files = _files(env)
    assert files[0]["status"] == "succeeded" and files[0]["layout"] == "simple"
    assert storage.local_path("job1", "bihar").read_bytes().startswith(b"%PDF")
    assert files[1]["status"] == "failed" and "playwright install" in files[1]["error"]
    assert any("simple layout" in (c.get("progress") or "") for c in env["calls"])


def test_theme_and_indicator_reach_the_view(db, env):
    reports.run_job(db, FakeJob(), _payload(places=[{"state": "Bihar"}], filters={"theme": "Maternal Health"}),
                    env["update"])
    m = re.search(r'<script id="report-data" type="application/json">(.*?)</script>', FakePrinter.pages[0], re.S)
    assert json.loads(m.group(1))["view"]["filters"]["theme"] == "Maternal Health"


def test_survey_name_falls_back_to_the_id(db, env):
    reports.run_job(db, FakeJob(), _payload(places=[{"state": "Bihar"}], survey_name=None), env["update"])
    assert "Survey 1" in FakePrinter.pages[0]


def test_history_newest_first_for_the_survey(db):
    now = datetime.now(timezone.utc)
    rows = []
    for i, (sid, design) in enumerate(((7001, "mosaic"), (7002, "blocks"), (7001, "triangles"))):
        req = {"survey_id": sid, "design": design, "places": [{"state": "Bihar"}]}
        job = Job(job_type="state_reports", status="succeeded", result={"request": req, "files": []},
                  created_at=now + timedelta(seconds=i))
        db.add(job)
        rows.append(job)
    db.commit()
    got = reports.history(db, 7001)
    assert [r["job_id"] for r in got] == [rows[2].id, rows[0].id]
    assert reports.last_design(db, 7001) == "triangles" and reports.last_design(db, 7999) == "blocks"


def test_last_design_makes_no_s3_links(db, monkeypatch):
    req = {"survey_id": 7101, "design": "mosaic", "places": [{"state": "Bihar"}]}
    db.add(Job(job_type="state_reports", status="succeeded",
               result={"request": req, "files": [{"slug": "bihar", "status": "succeeded", "stored": "s3"}]}))
    db.commit()

    calls = []
    monkeypatch.setattr(reports.storage, "link", lambda *a, **k: calls.append(a) or ("u", datetime.now(timezone.utc)))
    assert reports.last_design(db, 7101) == "mosaic"
    assert calls == []   # reading the design must not presign file links
