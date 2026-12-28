"""Sectors, uploads and builds as jobs (spec §5.2, §5.3)."""
import boto3
import pytest
from moto import mock_aws

from app.core import s3
from app.core.config import settings
from app.models import Job
from app.models.sectors import SecFile, SecSector
from tests.sectors.conftest import at, saved, upload

CSV = b"State,Year,Coverage %\nBihar,2020,50\nKerala,2020,90\n"


def test_put_creates_then_renames(client, sector_id, db):
    assert client.put(f"/sectors/{sector_id}", json={"name": "Maternal health", "topic": "health"}).status_code == 200
    r = client.put(f"/sectors/{sector_id}", json={"name": "Maternal deaths", "topic": "health"})
    assert r.json()["name"] == "Maternal deaths" and db.get(SecSector, sector_id).name == "Maternal deaths"
    assert client.put(f"/sectors/{sector_id}", json={"name": "x", "topic": "t" * 61}).status_code == 422


def test_a_new_sector_is_empty_and_an_unknown_one_is_404(client, sector_id):
    client.put(f"/sectors/{sector_id}", json={"name": "x"})
    assert client.get(f"/sectors/{sector_id}").json()["data"] == []
    assert client.get("/sectors/999999").status_code == 404
    assert client.post("/sectors/999999/uploads", json={"files": [{"name": "a.csv", "size": 3}]}).status_code == 404


def test_upload_then_start_runs_one_build_job(client, sector_id, db):
    status = upload(client, sector_id, [("ihme.csv", CSV)])
    assert status["status"] == "ready"
    job = db.get(Job, status["latest_build"]["build_id"])
    assert job.job_type == "sector_build" and job.status == "succeeded"
    assert status["latest_build"]["reason"] == "upload"
    f = db.query(SecFile).filter_by(sector_id=sector_id).one()
    assert f.status == "uploaded" and f.size == len(CSV) and f.storage == "local"


def test_start_refuses_a_file_that_never_arrived(client, sector_id):
    client.put(f"/sectors/{sector_id}", json={"name": "x"})
    r = client.post(f"/sectors/{sector_id}/uploads", json={"files": [{"name": "a.csv", "size": 3}]})
    got = client.post(f"/sectors/{sector_id}/uploads/{r.json()['upload_id']}/start")
    assert got.status_code == 409 and "a.csv" in got.json()["detail"]


def test_only_spreadsheets_within_the_upload_limit(client, sector_id):
    client.put(f"/sectors/{sector_id}", json={"name": "x"})
    assert client.post(f"/sectors/{sector_id}/uploads",
                       json={"files": [{"name": "a.pdf", "size": 3}]}).status_code == 422
    big = (settings.max_upload_mb + 1) * 1024 * 1024
    assert client.post(f"/sectors/{sector_id}/uploads",
                       json={"files": [{"name": "a.xlsx", "size": big}]}).status_code == 413


def test_a_file_with_the_same_name_replaces_the_old_one(client, sector_id, db):
    upload(client, sector_id, [("ihme.csv", CSV)])
    upload(client, sector_id, [("ihme.csv", CSV.replace(b"50", b"55")), ("other.csv", b"State,Year,Beds\nBihar,2020,5\n")])
    rows = db.query(SecFile).filter_by(sector_id=sector_id).all()
    assert sorted((f.name, f.status) for f in rows) == [("ihme.csv", "replaced"), ("ihme.csv", "uploaded"),
                                                       ("other.csv", "uploaded")]
    assert all(f.replaced_at for f in rows if f.status == "replaced")
    assert sorted(f["name"] for f in client.get(at(sector_id)).json()["files"]) == ["ihme.csv", "other.csv"]


def test_deleting_a_file_and_rebuild_queue_builds(client, sector_id):
    upload(client, sector_id, [("ihme.csv", CSV)])
    file_id = client.get(at(sector_id)).json()["files"][0]["file_id"]
    assert client.delete(f"{at(sector_id)}/files/{file_id}").status_code == 202
    status = client.get(at(sector_id)).json()
    assert status["files"] == [] and status["latest_build"]["reason"] == "delete" and status["status"] == "empty"
    assert client.post(f"{at(sector_id)}/rebuild").status_code == 202


def test_a_queued_build_is_reused_not_doubled(client, sector_id, db, monkeypatch):
    from app.modules.jobs import service as jobs
    from app.modules.sectors import service

    monkeypatch.setattr(jobs._forecast_executor, "submit", lambda *a, **k: None)   # stays queued
    upload(client, sector_id, [("a.csv", CSV)])
    data = saved(db, sector_id)
    assert service.queue_build(db, data, "manual").id == service.queue_build(db, data, "upload").id


@pytest.fixture
def bucket(monkeypatch):
    s3.client.cache_clear()
    with mock_aws():
        c = boto3.client("s3", region_name="ap-south-1")
        c.create_bucket(Bucket="test-bucket", CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
        monkeypatch.setattr(settings, "aws_bucket", "test-bucket")
        yield c
    s3.client.cache_clear()


def test_with_a_bucket_each_file_gets_a_presigned_post_under_the_uploads_prefix(client, sector_id, bucket):
    client.put(f"/sectors/{sector_id}", json={"name": "x"})
    r = client.post(f"/sectors/{sector_id}/uploads", json={"files": [{"name": "ihme.csv", "size": len(CSV)}]}).json()
    key = r["files"][0]["upload"]["fields"]["key"]
    assert key == f"{settings.uploads_s3_prefix}sectors/{sector_id}/{r['upload_id']}/1-ihme.csv"
    assert client.post(f"/sectors/{sector_id}/uploads/{r['upload_id']}/start").status_code == 409
    bucket.put_object(Bucket="test-bucket", Key=key, Body=CSV)
    assert client.post(f"/sectors/{sector_id}/uploads/{r['upload_id']}/start").status_code == 202
    assert client.get(f"/sectors/{sector_id}").json()["data"][0]["status"] == "ready"
