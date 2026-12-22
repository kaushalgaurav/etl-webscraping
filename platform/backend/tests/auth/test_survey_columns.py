"""Jobs, Website searches and upload batches record their survey (spec §7.4)."""
import importlib.util
from pathlib import Path

import pytest

from app.db.session import engine
from app.models import Job
from app.models.scrape import ScrapeScan
from app.models.upload import UploadBatch
from app.modules.jobs import service as jobs
from app.modules.scraping import service as scraping
from app.modules.uploads import service as uploads

MIGRATION = (Path(__file__).resolve().parents[2]
             / "alembic/versions/b7e2d4a9c163_survey_on_jobs_scans_uploads.py")


@pytest.fixture
def no_run(monkeypatch):
    """Jobs are recorded but never run."""
    monkeypatch.setattr(jobs._executor, "submit", lambda *a, **k: None)


def test_enqueue_takes_survey_from_payload(db, no_run):
    assert jobs.enqueue(db, "fetch", payload={"survey_id": 636}).survey_id == 636
    assert jobs.enqueue(db, "fetch", payload={"survey_id": "636"}).survey_id == 636


def test_enqueue_argument_wins(db, no_run):
    assert jobs.enqueue(db, "fetch", payload={"survey_id": 636}, survey_id=7).survey_id == 7


def test_enqueue_without_survey(db, no_run):
    assert jobs.enqueue(db, "fetch").survey_id is None
    assert jobs.enqueue(db, "fetch", payload={"survey_id": "x"}).survey_id is None
    assert jobs.enqueue(db, "fetch", payload={"survey_id": True}).survey_id is None


def test_create_scan_and_batch_store_survey(db):
    scan = scraping.create_scan(db, "https://example.org/data", True, survey_id=636)
    assert db.get(ScrapeScan, scan.id).survey_id == 636
    batch, _ = uploads.create_batch(db, [{"name": "a.csv", "size": 10}], survey_id=636)
    assert db.get(UploadBatch, batch.id).survey_id == 636
    assert scraping.create_scan(db, "https://example.org/other", True).survey_id is None


def _migration():
    spec = importlib.util.spec_from_file_location("survey_migration", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_backfill(db):
    scan = ScrapeScan(url="https://example.org/x", status="imported", options={}, blocked=[])
    batch = UploadBatch(status="done", blocked=[])
    db.add_all([scan, batch])
    db.flush()
    fill = Job(job_type="fetch", status="succeeded", result={"request": {"survey_id": 5}})
    text = Job(job_type="fetch", status="succeeded", result={"request": {"survey_id": "x"}})
    empty = Job(job_type="source_run", status="succeeded", result=None)
    scan_save = Job(job_type="scrape_import", status="succeeded",
                    result={"request": {"scan_id": scan.key, "survey_id": 5}})
    batch_save = Job(job_type="upload_import", status="succeeded",
                     result={"request": {"upload_id": batch.key, "survey_id": 5}})
    db.add_all([fill, text, empty, scan_save, batch_save])
    db.commit()

    with engine.begin() as conn:
        counts = _migration().backfill(conn)

    db.expire_all()
    assert db.get(Job, fill.id).survey_id == 5
    assert db.get(Job, text.id).survey_id is None
    assert db.get(Job, empty.id).survey_id is None
    assert db.get(Job, scan_save.id).survey_id == 5
    assert db.get(ScrapeScan, scan.id).survey_id == 5
    assert db.get(UploadBatch, batch.id).survey_id == 5
    assert counts["scrape_scans"] >= 1 and counts["upload_batches"] >= 1 and counts["jobs"] >= 3


def test_one_migration_head():
    """A broken chain (a down_revision that isn't committed) fails here, not on the server."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    root = Path(__file__).resolve().parents[2]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    assert ScriptDirectory.from_config(config).get_heads() == ["e8b3f6a1d942"]
