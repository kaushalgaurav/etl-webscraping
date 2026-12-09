"""Report PDFs on S3 (moto) or in the local folder when no bucket is set."""
from datetime import datetime, timezone
from urllib.parse import unquote

import boto3
import pytest
from moto import mock_aws

from app.core.config import settings
from app.modules.dashboard_report import storage
from app.modules.dashboard_report.storage import StorageError


@pytest.fixture
def s3(monkeypatch):
    storage._client.cache_clear()   # a client made outside moto must not be reused inside it
    with mock_aws():
        client = boto3.client("s3", region_name="ap-south-1")
        client.create_bucket(Bucket="test-bucket",
                             CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})
        monkeypatch.setattr(settings, "aws_bucket", "test-bucket")
        yield client


def test_local_when_no_bucket(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "reports_dir", tmp_path)
    assert not storage.configured()
    assert storage.put("j1", "bihar", b"%PDF-x") == "local"
    assert storage.local_path("j1", "bihar").read_bytes() == b"%PDF-x"
    assert storage.local_path("j1", "bihar") == tmp_path / "state" / "j1" / "bihar.pdf"
    assert storage.read("j1", "bihar", "local") == b"%PDF-x"
    assert storage.read("j1", "nope", "local") is None


def test_put_on_s3_with_key_and_type(s3):
    assert storage.configured()
    assert storage.key("j1", "bihar-patna") == "nimbli-reports/state/j1/bihar-patna.pdf"
    assert storage.put("j1", "bihar-patna", b"%PDF-x") == "s3"
    obj = s3.get_object(Bucket="test-bucket", Key="nimbli-reports/state/j1/bihar-patna.pdf")
    assert obj["ContentType"] == "application/pdf" and obj["Body"].read() == b"%PDF-x"
    assert storage.read("j1", "bihar-patna", "s3") == b"%PDF-x"
    assert storage.read("j1", "missing", "s3") is None


def test_link_inline_or_attachment(s3):
    storage.put("j1", "bihar", b"%PDF-x")
    url, expires = storage.link("j1", "bihar")
    assert "inline" in unquote(url) and 'filename="bihar.pdf"' in unquote(url)
    assert expires > datetime.now(timezone.utc)
    assert "attachment" in unquote(storage.link("j1", "bihar", download=True)[0])


def test_put_failure_raises_storage_error(monkeypatch):
    monkeypatch.setattr(settings, "aws_bucket", "no-such-bucket-here")
    storage._client.cache_clear()
    with mock_aws(), pytest.raises(StorageError, match="Could not store the PDF"):
        storage.put("j1", "bihar", b"%PDF-x")


def test_client_reused_and_short_timeouts(s3, monkeypatch):
    import boto3 as boto

    made = []
    real = boto.client
    monkeypatch.setattr(boto, "client", lambda *a, **k: made.append(k) or real(*a, **k))
    storage._client.cache_clear()
    storage.put("j1", "a", b"%PDF")
    storage.link("j1", "a")
    storage.link("j1", "a")
    assert len(made) == 1
    cfg = made[0]["config"]
    tries = cfg.retries.get("total_max_attempts", cfg.retries.get("max_attempts", 99) + 1)  # botocore renames it
    assert cfg.connect_timeout <= 10 and cfg.read_timeout <= 30 and tries <= 3


def test_put_object_sets_type_and_cache(s3):
    storage.put_object("nimbli-reports/designs/blocks/cover-abc.png", b"\x89PNG", "image/png",
                       cache_control="public, max-age=31536000, immutable")
    obj = s3.get_object(Bucket="test-bucket", Key="nimbli-reports/designs/blocks/cover-abc.png")
    assert obj["ContentType"] == "image/png" and obj["Body"].read() == b"\x89PNG"
    assert obj["CacheControl"] == "public, max-age=31536000, immutable"


def test_has_object(s3):
    assert storage.has_object("nimbli-reports/designs/x.png") is False
    storage.put_object("nimbli-reports/designs/x.png", b"\x89PNG", "image/png")
    assert storage.has_object("nimbli-reports/designs/x.png") is True


def test_presign_plain_get(s3):
    url = storage.presign("nimbli-reports/designs/blocks/cover-abc.png", 3600)
    assert "nimbli-reports/designs/blocks/cover-abc.png" in url and "X-Amz-Expires=3600" in url
