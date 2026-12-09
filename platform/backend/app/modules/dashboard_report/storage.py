"""Where report PDFs (and design preview pictures) live: S3 when AWS_BUCKET is set, else locally.

S3 key `<PLATFORM_REPORTS_S3_PREFIX>state/<job_id>/<slug>.pdf` (the bucket is
shared with the portal's other files, hence the prefix). The bucket stays
private: a PDF is opened through a short-lived presigned link.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from app.core.config import settings


class StorageError(RuntimeError):
    """A PDF could not be written to (or read from) S3."""


def configured() -> bool:
    return bool(settings.aws_bucket)


def key(job_id: str, slug: str) -> str:
    return f"{settings.reports_s3_prefix}state/{job_id}/{slug}.pdf"


def local_path(job_id: str, slug: str) -> Path:
    return Path(settings.reports_dir) / "state" / job_id / f"{slug}.pdf"


@lru_cache(maxsize=4)
def _cached_client(region: str, key_id: str | None, secret: str | None):
    import boto3
    from botocore.config import Config

    extra = {"aws_access_key_id": key_id, "aws_secret_access_key": secret} if key_id and secret else {}
    # Short timeouts and few retries: with S3 unreachable a place fails in seconds, not minutes.
    config = Config(connect_timeout=5, read_timeout=30, retries={"max_attempts": 2, "mode": "standard"})
    return boto3.client("s3", region_name=region, config=config, **extra)


def _client():
    """One client per settings (building one costs ~10 ms; the list presigns many links)."""
    return _cached_client(settings.aws_region, settings.aws_access_key_id, settings.aws_secret_access_key)


_client.cache_clear = _cached_client.cache_clear


def put(job_id: str, slug: str, data: bytes) -> str:
    """Store one PDF; returns "s3" or "local"."""
    if not configured():
        path = local_path(job_id, slug)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return "local"
    put_object(key(job_id, slug), data, "application/pdf")
    return "s3"


def put_object(object_key: str, data: bytes, content_type: str, cache_control: str | None = None) -> None:
    """Write one object to the bucket (a PDF, or a design's preview picture)."""
    from botocore.exceptions import BotoCoreError, ClientError

    extra = {"CacheControl": cache_control} if cache_control else {}
    try:
        _client().put_object(Bucket=settings.aws_bucket, Key=object_key, Body=data,
                             ContentType=content_type, **extra)
    except (BotoCoreError, ClientError) as exc:
        what = "the PDF" if content_type == "application/pdf" else object_key
        raise StorageError(f"Could not store {what}: {exc}") from exc


def has_object(object_key: str) -> bool:
    """True when the bucket already holds this key."""
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        _client().head_object(Bucket=settings.aws_bucket, Key=object_key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404", "NotFound"):
            return False
        raise StorageError(f"Could not check {object_key}: {exc}") from exc
    except BotoCoreError as exc:
        raise StorageError(f"Could not check {object_key}: {exc}") from exc
    return True


def presign(object_key: str, seconds: int) -> str:
    """A plain presigned GET for one object (signing is local: no call to S3)."""
    return _client().generate_presigned_url(
        "get_object", ExpiresIn=seconds, Params={"Bucket": settings.aws_bucket, "Key": object_key})


def link(job_id: str, slug: str, *, download: bool = False) -> tuple[str, datetime]:
    """A presigned GET that opens the PDF in the browser (or downloads it)."""
    seconds = settings.reports_link_seconds
    disposition = f'{"attachment" if download else "inline"}; filename="{slug}.pdf"'
    url = _client().generate_presigned_url(
        "get_object", ExpiresIn=seconds,
        Params={"Bucket": settings.aws_bucket, "Key": key(job_id, slug),
                "ResponseContentDisposition": disposition, "ResponseContentType": "application/pdf"})
    return url, datetime.now(timezone.utc) + timedelta(seconds=seconds)


def read(job_id: str, slug: str, stored: str) -> bytes | None:
    """The PDF's bytes, or None when it isn't there."""
    if stored != "s3":
        path = local_path(job_id, slug)
        return path.read_bytes() if path.exists() else None
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        obj = _client().get_object(Bucket=settings.aws_bucket, Key=key(job_id, slug))
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return None
        raise StorageError(f"Could not read the PDF: {exc}") from exc
    except BotoCoreError as exc:
        raise StorageError(f"Could not read the PDF: {exc}") from exc
    return obj["Body"].read()
