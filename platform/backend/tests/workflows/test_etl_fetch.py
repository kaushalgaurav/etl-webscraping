"""Fetching one source under its refresh policy (Task 7)."""
from types import SimpleNamespace

from app.modules.ingestion import service as ingestion_service
from app.modules.workflows.etl import fetch
from app.modules.workflows.etl.config import FetchSource

CENSUS = FetchSource(key="census", label="Census", refresh="once",
                     request={"survey_id": 7, "type": "api",
                              "url": "https://censusindia.gov.in/nada/index.php/api/"})
CSV = FetchSource(key="csv", label="CSV", refresh="every_run",
                  request={"survey_id": 7, "type": "csv", "url": "https://data.example.org/x.csv"})
HMIS_ONCE = FetchSource(key="hmis", label="HMIS", refresh="once",
                        request={"survey_id": 7, "type": "api", "url": "https://hmis.mohfw.gov.in/"})


def _dataset(rows=640, error=None, id="d1"):
    return SimpleNamespace(id=id, row_count=rows, error=error)


def test_once_source_not_due_after_fetch():
    assert fetch.is_due(CENSUS, {}) is True
    assert fetch.is_due(CENSUS, {"census": {"last_status": "failed"}}) is True
    assert fetch.is_due(CENSUS, {"census": {"last_status": "fetched"}}) is False
    assert fetch.is_due(CSV, {"csv": {"last_status": "fetched"}}) is True


def test_census_fetch_ok(db, monkeypatch):
    seen = {}

    def fake_run_fetch(db_, request, progress=None):
        seen["request"] = request
        return _dataset(), {"rows": 640, "failed_chunks": []}

    monkeypatch.setattr(ingestion_service, "run_fetch", fake_run_fetch)
    out = fetch.fetch_source(db, 7, CENSUS, lambda m: None)
    assert (out.status, out.rows, out.connector, out.dataset_ids) == ("fetched", 640, "census", ["d1"])
    assert seen["request"]["url"].startswith("https://censusindia")


def test_fetch_exception_becomes_failed(db, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("census API down")

    monkeypatch.setattr(ingestion_service, "run_fetch", boom)
    out = fetch.fetch_source(db, 7, CSV, lambda m: None)
    assert out.status == "failed" and "census API down" in out.error and out.connector is None


def test_failed_chunks_become_failed(db, monkeypatch):
    monkeypatch.setattr(ingestion_service, "run_fetch", lambda *a, **k: (
        _dataset(), {"failed_chunks": [{"chunk": "Bihar", "error": "timeout"}]}))
    out = fetch.fetch_source(db, 7, CENSUS, lambda m: None)
    assert out.status == "failed" and "Bihar" in out.error


def test_dataset_error_becomes_failed(db, monkeypatch):
    monkeypatch.setattr(ingestion_service, "run_fetch",
                        lambda *a, **k: (_dataset(error="bad file"), {}))
    out = fetch.fetch_source(db, 7, CSV, lambda m: None)
    assert out.status == "failed" and out.error == "bad file"

