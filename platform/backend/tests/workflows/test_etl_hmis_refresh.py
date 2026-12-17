"""HMIS recent-year refresh: a year is replaced only after its new pull succeeds (Task 8)."""
import pytest
from sqlalchemy import text

from app.models import Dataset, Job
from app.modules.ingestion import service as ingestion_service
from app.modules.ingestion.connectors import hmis_reports
from app.modules.workflows.etl import fetch, hmis_refresh
from app.modules.workflows.etl.config import FetchSource

Y24 = "Standard Reports/9~F.1/2024-2025"
Y25 = "Standard Reports/9~F.1/2025-2026"
BRANCHES = [{"name": "hmis-2024-2025", "path": Y24, "label": "2024-2025"},
            {"name": "hmis-2025-2026", "path": Y25, "label": "2025-2026"}]


def _source(survey_id, refresh="recent_years"):
    return FetchSource(key="hmis", label="HMIS", refresh=refresh, recent_years=2,
                       request={"survey_id": survey_id, "type": "api",
                                "url": "https://hmis.mohfw.gov.in/"})


@pytest.fixture(autouse=True)
def hmis_raw(db):
    db.execute(text('CREATE TABLE IF NOT EXISTS hmis_raw '
                    '("_dataset_id" TEXT, survey_id INTEGER, period TEXT, value REAL)'))
    db.commit()


def _old_dataset(db, survey_id, path, rows=3):
    ds = Dataset(name="old", stage="raw", connector="hmis_reports", survey_id=survey_id,
                 source_ref=hmis_reports.source_ref(path), table_name="hmis_raw")
    db.add(ds); db.commit()
    for _ in range(rows):
        db.execute(text("INSERT INTO hmis_raw VALUES (:d, :s, 'old', 1)"), {"d": ds.id, "s": survey_id})
    db.commit()
    return ds


def _rows(db, dataset_id):
    return db.execute(text('SELECT COUNT(*) FROM hmis_raw WHERE "_dataset_id" = :d'),
                      {"d": dataset_id}).scalar()


def _fake_fetch(fail_paths=(), raise_paths=()):
    calls = []

    def run_fetch(db, request, progress=None):
        calls.append(request)
        ds = Dataset(name=request["name"], stage="raw", connector="hmis_reports",
                     survey_id=request["survey_id"], table_name="hmis_raw",
                     source_ref=hmis_reports.source_ref(request["path"]))
        db.add(ds); db.commit()
        for _ in range(2):
            db.execute(text("INSERT INTO hmis_raw VALUES (:d, :s, 'new', 2)"),
                       {"d": ds.id, "s": request["survey_id"]})
        db.commit()
        if request["path"] in raise_paths:
            raise RuntimeError("site timed out")
        failed = [{"chunk": "Bihar"}] if request["path"] in fail_paths else []
        ds.row_count = 2
        return ds, {"failed_chunks": failed}

    run_fetch.calls = calls
    return run_fetch


@pytest.fixture
def two_branches(monkeypatch):
    monkeypatch.setattr(hmis_reports, "plan_branches", lambda *a, **k: list(BRANCHES))


def test_success_replaces_old_year_rows(db, monkeypatch, two_branches):
    old = _old_dataset(db, 801, Y24)
    other_survey = _old_dataset(db, 802, Y24)
    fake = _fake_fetch()
    monkeypatch.setattr(ingestion_service, "run_fetch", fake)
    out = hmis_refresh.refresh_recent_years(db, 801, _source(801), lambda m: None)
    assert out.status == "fetched" and out.connector == "hmis" and out.rows == 4
    assert _rows(db, old.id) == 0
    assert _rows(db, other_survey.id) == 3
    assert all(_rows(db, d) == 2 for d in out.dataset_ids) and len(out.dataset_ids) == 2
    db.refresh(old)
    assert "superseded by" in (old.notes or "")
    assert all(r["replace_survey"] is False and r["survey_id"] == 801 for r in fake.calls)
    jobs = db.query(Job).filter(Job.dataset_id.in_(out.dataset_ids)).all()
    assert len(jobs) == 2 and all(j.status == "succeeded" and j.result["by_workflow"] for j in jobs)
    assert all(j.survey_id == 801 for j in jobs)  # the login check traces jobs to their survey


def test_failed_branch_keeps_old_rows(db, monkeypatch, two_branches):
    old24 = _old_dataset(db, 803, Y24)
    old25 = _old_dataset(db, 803, Y25)
    monkeypatch.setattr(ingestion_service, "run_fetch", _fake_fetch(fail_paths=(Y25,)))
    out = hmis_refresh.refresh_recent_years(db, 803, _source(803), lambda m: None)
    assert out.status == "fetched"
    assert _rows(db, old24.id) == 0
    assert _rows(db, old25.id) == 3
    assert any("2025-2026" in w for w in out.warnings)
    new25 = db.query(Dataset).filter(Dataset.survey_id == 803, Dataset.name == "hmis-2025-2026").one()
    assert _rows(db, new25.id) == 0


def test_all_branches_failed_is_failed(db, monkeypatch, two_branches):
    old = _old_dataset(db, 804, Y24)
    monkeypatch.setattr(ingestion_service, "run_fetch",
                        _fake_fetch(fail_paths=(Y24,), raise_paths=(Y25,)))
    out = hmis_refresh.refresh_recent_years(db, 804, _source(804), lambda m: None)
    assert out.status == "failed" and "site timed out" in out.error
    assert _rows(db, old.id) == 3


def test_old_rows_from_a_finer_crawl_are_replaced(db, monkeypatch, two_branches):
    """The year was first crawled per period folder; the refresh pulls the
    whole year, so those finer datasets are the ones it replaces."""
    finer = _old_dataset(db, 805, Y24 + "/MonthUpToJune")
    monkeypatch.setattr(ingestion_service, "run_fetch", _fake_fetch())
    hmis_refresh.refresh_recent_years(db, 805, _source(805), lambda m: None)
    assert _rows(db, finer.id) == 0


def test_hmis_never_goes_through_whole_tree_fetch(db, monkeypatch):
    """Dispatch from fetch_source (Task 7): every HMIS source, `once` too."""
    called = {}

    def fake_recent(db_, survey_id, source, progress):
        called["years"] = source.recent_years
        return fetch.SourceOutcome(key=source.key, status="fetched", connector="hmis")

    monkeypatch.setattr(hmis_refresh, "refresh_recent_years", fake_recent)
    monkeypatch.setattr(ingestion_service, "run_fetch",
                        lambda *a, **k: pytest.fail("run_fetch called on the HMIS root"))
    out = fetch.fetch_source(db, 806, _source(806, refresh="once"), lambda m: None)
    assert out.status == "fetched" and called["years"] == 2


def test_no_year_folders_is_failed(db, monkeypatch):
    monkeypatch.setattr(hmis_reports, "plan_branches", lambda *a, **k: [])
    out = hmis_refresh.refresh_recent_years(db, 807, _source(807), lambda m: None)
    assert out.status == "failed" and "No HMIS" in out.error


def test_failed_branch_leaves_a_parallel_portal_fetch_alone(db, monkeypatch, two_branches):
    """An admin's own HMIS fetch for another folder lands while our year fails."""
    portal = {}
    inner = _fake_fetch(fail_paths=(Y24, Y25))

    def run_fetch(db_, request, progress=None):
        if "id" not in portal:
            portal["id"] = _old_dataset(db_, 808, "Standard Reports/9~F.1/2019-2020").id
        return inner(db_, request, progress)

    monkeypatch.setattr(ingestion_service, "run_fetch", run_fetch)
    hmis_refresh.refresh_recent_years(db, 808, _source(808), lambda m: None)
    assert _rows(db, portal["id"]) == 3
    assert "rows removed" not in (db.get(Dataset, portal["id"]).notes or "")
