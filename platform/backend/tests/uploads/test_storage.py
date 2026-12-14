"""Upload file names, and the files' storage: S3 (moto) or the local folder."""
import base64
import io
import json
from pathlib import Path
from urllib.parse import unquote

import boto3
import pytest
import requests
from botocore.exceptions import ClientError
from moto import mock_aws

from app.core import s3
from app.core.config import settings
from app.models import UploadBatch, UploadFile
from app.modules.dashboard_report import storage as report_storage
from app.modules.uploads import storage
from app.modules.uploads.names import clean_name, kind_refusal

HINDI = "जिला डेटा 2023 (final)+v2.xlsx"


@pytest.fixture
def bucket(monkeypatch):
    s3.client.cache_clear()   # a client made outside moto must not be reused inside it
    with mock_aws():
        client = boto3.client("s3", region_name="ap-south-1")
        client.create_bucket(Bucket="test-bucket",
                             CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
        monkeypatch.setattr(settings, "aws_bucket", "test-bucket")
        yield client
    s3.client.cache_clear()


def s3_file(db, name="a.csv", position=1):
    batch = UploadBatch()
    db.add(batch)
    db.flush()
    key = storage.object_key(str(batch.key), position, name)
    file = UploadFile(batch_id=batch.id, position=position, name=name, storage="s3",
                      bucket="test-bucket", s3_key=key)
    db.add(file)
    db.commit()
    return file


def local_file(db, name="a.csv", position=1):
    batch = UploadBatch()
    db.add(batch)
    db.flush()
    file = UploadFile(batch_id=batch.id, position=position, name=name, storage="local",
                      local_path=str(storage.local_path(batch.key, position, name)))
    db.add(file)
    db.commit()
    return file


# --- names -----------------------------------------------------------------------------------

@pytest.mark.parametrize("raw,clean", [
    ("../../x.csv", "x.csv"), ("/tmp/x.csv", "x.csv"), ("C:\\data\\x.csv", "x.csv"),
    ("..hidden.csv", "hidden.csv"), ("a\x00b.csv", "ab.csv"), ("", "upload"), (None, "upload"),
    (".csv", "upload.csv"), (HINDI, HINDI)])
def test_clean_name(raw, clean):
    assert clean_name(raw) == clean


def test_long_name_keeps_extension():
    name = clean_name("x" * 300 + ".xlsx")
    assert len(name) <= 120 and name.endswith(".xlsx")


def test_kind_refusal():
    assert kind_refusal("photo.png") == ("Pictures can't be read yet. Upload the spreadsheet, "
                                         "or a PDF whose text can be selected.")
    assert kind_refusal("tool.exe") == ("tool.exe: this kind of file can't be read. "
                                        "Upload CSV, Excel, JSON, PDF, Word or ZIP.")
    assert kind_refusal("data.XLSX") is None and kind_refusal("data.csv") is None


# --- S3 --------------------------------------------------------------------------------------

def test_object_key():
    assert storage.object_key("u1", 2, "a.csv") == "nimbli-uploads/u1/2-a.csv"


def test_presigned_post_conditions(bucket):
    key = storage.object_key("u1", 1, "a.csv")
    post = storage.presigned_post(key, 52428800)
    assert post["fields"]["key"] == key
    policy = json.loads(base64.b64decode(post["fields"]["policy"]))
    assert ["content-length-range", 1, 52428800] in policy["conditions"]
    assert {"key": key} in policy["conditions"]


def test_post_then_size_and_bytes(bucket, db):
    file = s3_file(db, HINDI)
    post = storage.presigned_post(file.s3_key, 1000)
    body = b"district,beds\nPatna,10\n"
    answer = requests.post(post["url"], data=post["fields"], files={"file": (HINDI, body)})
    assert answer.status_code in (200, 204)
    assert storage.stored_size(file) == len(body)
    assert storage.read_bytes(file) == body


def test_missing_object_is_none(bucket, db, monkeypatch):
    file = s3_file(db)
    assert storage.stored_size(file) is None

    def forbidden(**_):
        raise ClientError({"Error": {"Code": "403", "Message": "Forbidden"}}, "HeadObject")

    monkeypatch.setattr(s3.client(), "head_object", forbidden)
    assert storage.stored_size(file) is None


def test_open_link_names_the_file(bucket, db):
    file = s3_file(db, HINDI)
    url = unquote(storage.open_link(file))
    assert file.s3_key in url
    assert "filename*=UTF-8''" + "%E0%A4%9C" in url   # the Hindi name, UTF-8 encoded


# --- local -----------------------------------------------------------------------------------

def test_local_save_then_size_and_bytes(tmp_path, monkeypatch, db):
    monkeypatch.setattr(settings, "uploads_local_dir", tmp_path)
    file = local_file(db, HINDI)
    assert storage.stored_size(file) is None
    assert storage.save_local(file, io.BytesIO(b"abc"), 10) == 3
    assert Path(file.local_path).is_relative_to(tmp_path)
    assert Path(file.local_path).name == f"1-{HINDI}"
    assert storage.stored_size(file) == 3 and storage.read_bytes(file) == b"abc"


def test_local_save_caps_size(tmp_path, monkeypatch, db):
    monkeypatch.setattr(settings, "uploads_local_dir", tmp_path)
    file = local_file(db)
    with pytest.raises(ValueError):
        storage.save_local(file, io.BytesIO(b"x" * 11), 10)
    assert not any(p.is_file() for p in tmp_path.rglob("*"))


# --- shared client, no deletes -----------------------------------------------------------------

def test_reports_storage_uses_shared_client(bucket):
    assert report_storage._client() is s3.client()
    assert report_storage.configured() == s3.configured()


def test_no_delete_anywhere():
    app = Path(__file__).resolve().parents[2] / "app"
    sources = [app / "core" / "s3.py", *sorted((app / "modules" / "uploads").rglob("*.py"))]
    for source in sources:
        assert "delete_object" not in source.read_text(), source
