"""The one S3 client the app uses (report PDFs, design previews, uploaded files).

The bucket and credentials have the same names as the portal's (`AWS_BUCKET`,
`AWS_DEFAULT_REGION`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`). With no bucket, callers
keep their files in a local folder instead.
"""
from __future__ import annotations

from functools import lru_cache

from app.core.config import settings


def configured() -> bool:
    """True when a bucket is set, so files go to S3."""
    return bool(settings.aws_bucket)


@lru_cache(maxsize=4)
def _cached_client(region: str, key_id: str | None, secret: str | None):
    import boto3
    from botocore.config import Config

    extra = {"aws_access_key_id": key_id, "aws_secret_access_key": secret} if key_id and secret else {}
    # Short timeouts and few retries: with S3 unreachable a call fails in seconds, not minutes.
    config = Config(connect_timeout=5, read_timeout=30, retries={"max_attempts": 2, "mode": "standard"})
    return boto3.client("s3", region_name=region, config=config, **extra)


def client():
    """One client per settings (building one costs ~10 ms; a list presigns many links)."""
    return _cached_client(settings.aws_region, settings.aws_access_key_id, settings.aws_secret_access_key)


client.cache_clear = _cached_client.cache_clear
