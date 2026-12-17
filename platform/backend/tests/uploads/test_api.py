"""The upload routes: links, local receive, start, manifest, original file, delete, expiry."""
from datetime import timedelta
from urllib.parse import unquote

import pytest
import requests
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

from app.core import s3
from app.core.config import settings
from app.main import app
from app.models import UploadBatch, UploadFile
from app.models.common import utcnow
from app.modules.jobs import service as jobs_service
from app.modules.uploads import service, storage

client = TestClient(app)
HINDI = "जिला डेटा 2023 (final)+v2.xlsx"
CSV = b"District,Beds\nPatna,10\nGaya,12\n"


@pytest.fixture(autouse=True)
def no_workers(monkeypatch):
    """Queue jobs without running them: the reading and Save jobs have their own tests."""
    monkeypatch.setattr(jobs_service._executor, "submit", lambda *a, **k: None)


def ask(*files) -> dict:
    """POST /uploads for (name, size) pairs; returns the 201 answer."""
    answer = client.post("/uploads", json={"files": [{"name": n, "size": s} for n, s in files]})
    assert answer.status_code == 201, answer.text
    return answer.json()


def send(link: dict, name: str, body: bytes) -> None:
    """What the browser does with one link: post its fields and the file."""
    upload = link["upload"]
    if upload["fields"]:   # S3
        answer = requests.post(upload["url"], data=upload["fields"], files={"file": (name, body)})
        assert answer.status_code in (200, 204), answer.text
    else:                  # our own local route
        answer = client.post(upload["url"], files={"file": (name, body)})
        assert answer.status_code == 204, answer.text


def batch_row(db, upload_id) -> UploadBatch:
    db.expire_all()
    return service.get_batch(db, upload_id)


def file_row(db, file_id) -> UploadFile:
    db.expire_all()
    return db.query(UploadFile).filter(UploadFile.external_id == service.parse_key(file_id)).one()


# --- links -----------------------------------------------------------------------------------

def test_links_for_two_files(db):
    made = ask(("a.csv", 10), ("b.csv", 20))
    assert len({f["file_id"] for f in made["files"]}) == 2
    assert [f["name"] for f in made["files"]] == ["a.csv", "b.csv"]
    assert made["expires_at"]
    batch = batch_row(db, made["upload_id"])
    assert batch.status == "uploading" and batch.expires_at is not None


def test_png_refused_415():
    answer = client.post("/uploads", json={"files": [{"name": "photo.png", "size": 10}]})
    assert answer.status_code == 415
    assert answer.json()["detail"] == ("Pictures can't be read yet. Upload the spreadsheet, "
                                       "or a PDF whose text can be selected.")


def test_over_50mb_refused_413():
    answer = client.post("/uploads", json={"files": [{"name": "big.csv",
                                                      "size": 50 * 1024 * 1024 + 1}]})
    assert answer.status_code == 413 and "big.csv" in answer.json()["detail"]


def test_21_files_refused_422():
    files = [{"name": f"f{i}.csv", "size": 10} for i in range(21)]
    assert client.post("/uploads", json={"files": files}).status_code == 422


def test_two_names_refused_422():
    answer = client.post("/uploads", json={"files": [{"name": "a/x.csv", "size": 1},
                                                     {"name": "x.csv", "size": 1}]})
    assert answer.status_code == 422
    assert answer.json()["detail"] == "Two files are named x.csv; rename one."


def test_pending_cap_429(monkeypatch):
    monkeypatch.setattr(settings, "upload_max_pending", 1)
    ask(("a.csv", 10))
    answer = client.post("/uploads", json={"files": [{"name": "b.csv", "size": 10}]})
    assert answer.status_code == 429


def test_hindi_name_round_trip(db):
    """Review Focus 1: the shown name survives the local path and the download."""
    made = ask((HINDI, len(CSV)))
    link = made["files"][0]
    assert link["name"] == HINDI
    send(link, HINDI, CSV)
    answer = client.get(f"/uploads/{made['upload_id']}/files/{link['file_id']}")
    assert answer.status_code == 200 and answer.content == CSV
    assert HINDI in unquote(answer.headers["content-disposition"])


def test_local_route_refused_when_s3_is_set(bucket):
    made = ask(("a.csv", 10))
    url = f"/uploads/{made['upload_id']}/files/{made['files'][0]['file_id']}/local"
    assert client.post(url, files={"file": ("a.csv", b"x")}).status_code == 404


def test_s3_links_are_presigned_posts(bucket):
    made = ask(("../../x.csv", 10))
    upload = made["files"][0]["upload"]
    assert "test-bucket" in upload["url"]
    assert upload["fields"]["key"] == storage.object_key(made["upload_id"], 1, "x.csv")
    assert "policy" in upload["fields"]


# --- start -----------------------------------------------------------------------------------

def test_start_refuses_a_missing_file(db):
    made = ask(("a.csv", len(CSV)), ("b.csv", len(CSV)))
    send(made["files"][0], "a.csv", CSV)
    answer = client.post(f"/uploads/{made['upload_id']}/start", json={})
    assert answer.status_code == 409
    assert answer.json()["detail"] == "b.csv hasn't reached storage yet; send it again or skip it."
    batch = batch_row(db, made["upload_id"])
    assert batch.status == "uploading" and batch.job_id is None


def test_start_skip_reads_the_rest(db):
    made = ask(("a.csv", len(CSV)), ("b.csv", len(CSV)))
    send(made["files"][0], "a.csv", CSV)
    skipped = made["files"][1]["file_id"]
    answer = client.post(f"/uploads/{made['upload_id']}/start", json={"skip": [skipped]})
    assert answer.status_code == 202
    job = answer.json()
    assert job["job_type"] == "upload_read"
    assert job["result"]["request"] == {"upload_id": made["upload_id"]}
    batch = batch_row(db, made["upload_id"])
    assert batch.status == "reading" and batch.job_id == job["id"]
    assert file_row(db, skipped).status == "skipped"
    assert file_row(db, made["files"][0]["file_id"]).status == "arrived"


def test_start_twice_409():
    made = ask(("a.csv", len(CSV)))
    send(made["files"][0], "a.csv", CSV)
    assert client.post(f"/uploads/{made['upload_id']}/start", json={}).status_code == 202
    assert client.post(f"/uploads/{made['upload_id']}/start", json={}).status_code == 409


def test_start_records_real_size(db):
    """Review Focus 2: the announced size is never trusted."""
    body = b"x" * 25
    made = ask(("a.csv", 10))
    send(made["files"][0], "a.csv", body)
    assert client.post(f"/uploads/{made['upload_id']}/start", json={}).status_code == 202
    assert file_row(db, made["files"][0]["file_id"]).size == 25


def test_s3_head_403_is_not_arrived(bucket, monkeypatch):
    made = ask(("a.csv", len(CSV)))
    send(made["files"][0], "a.csv", CSV)

    def forbidden(**_):
        raise ClientError({"Error": {"Code": "403", "Message": "Forbidden"}}, "HeadObject")

    monkeypatch.setattr(s3.client(), "head_object", forbidden)
    assert client.post(f"/uploads/{made['upload_id']}/start", json={}).status_code == 409


def test_s3_start_records_real_size(bucket, db):
    made = ask(("a.csv", 3))
    send(made["files"][0], "a.csv", CSV)
    assert client.post(f"/uploads/{made['upload_id']}/start", json={}).status_code == 202
    assert file_row(db, made["files"][0]["file_id"]).size == len(CSV)


# --- manifest, original file, delete, expiry -------------------------------------------------

def test_manifest_lists_the_files():
    made = ask(("a.csv", len(CSV)))
    answer = client.get(f"/uploads/{made['upload_id']}")
    assert answer.status_code == 200
    body = answer.json()
    assert body["status"] == "uploading" and body["tables"] == [] and body["text"] == []
    file = body["files"][0]
    assert file["name"] == "a.csv" and file["status"] == "waiting"
    assert file["link"] == f"/uploads/{made['upload_id']}/files/{file['file_id']}"


def test_unknown_upload_404():
    assert client.get("/uploads/not-an-id").status_code == 404


def test_delete_unsaved_keeps_s3(bucket, db):
    made = ask(("a.csv", len(CSV)))
    send(made["files"][0], "a.csv", CSV)
    key = storage.object_key(made["upload_id"], 1, "a.csv")
    assert client.delete(f"/uploads/{made['upload_id']}").status_code == 204
    assert db.query(UploadBatch).count() == 0 and db.query(UploadFile).count() == 0
    assert bucket.get_object(Bucket="test-bucket", Key=key)["Body"].read() == CSV


def test_delete_while_reading_409():
    made = ask(("a.csv", len(CSV)))
    send(made["files"][0], "a.csv", CSV)
    client.post(f"/uploads/{made['upload_id']}/start", json={})
    assert client.delete(f"/uploads/{made['upload_id']}").status_code == 409


def test_original_file_redirect_s3(bucket):
    made = ask(("a.csv", len(CSV)))
    send(made["files"][0], "a.csv", CSV)
    answer = client.get(f"/uploads/{made['upload_id']}/files/{made['files'][0]['file_id']}",
                        follow_redirects=False)
    assert answer.status_code == 302
    location = answer.headers["location"]
    assert storage.object_key(made["upload_id"], 1, "a.csv") in unquote(location)
    assert requests.get(location).content == CSV


def test_expired_unsaved_batch_purged_s3_kept(bucket, db):
    made = ask(("a.csv", len(CSV)))
    send(made["files"][0], "a.csv", CSV)
    batch = batch_row(db, made["upload_id"])
    staging = settings.upload_staging_dir / batch.key
    staging.mkdir(parents=True)
    (staging / "t.parquet").write_bytes(b"x")
    batch.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()

    assert service.purge_expired(db) == 1
    assert db.query(UploadBatch).count() == 0 and not staging.exists()
    key = storage.object_key(made["upload_id"], 1, "a.csv")
    assert bucket.get_object(Bucket="test-bucket", Key=key)["Body"].read() == CSV


def test_asking_for_links_purges_expired(db):
    made = ask(("a.csv", 10))
    batch = batch_row(db, made["upload_id"])
    batch.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    ask(("b.csv", 10))
    db.expire_all()
    assert db.query(UploadBatch).count() == 1
