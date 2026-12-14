"""Uploads tests: each starts with no upload rows (the pending-batch cap counts them all),
and S3 tests get a moto bucket."""
import boto3
import pytest
from moto import mock_aws
from sqlalchemy import update

from app.core import s3
from app.core.config import settings
from app.db.session import SessionLocal
from app.models import (CleanScore, UploadBatch, UploadClean, UploadFile, UploadFinding,
                        UploadMaster, UploadRaw, UploadTable)


@pytest.fixture(autouse=True)
def no_uploads():
    db = SessionLocal()
    try:
        db.query(CleanScore).filter(CleanScore.upload_table_id.is_not(None)).delete()
        for model in (UploadMaster, UploadClean, UploadRaw):
            db.query(model).delete()
        db.execute(update(UploadFinding).values(imported_table_id=None))
        for model in (UploadTable, UploadFinding, UploadFile, UploadBatch):
            db.query(model).delete()
        db.commit()
    finally:
        db.close()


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
