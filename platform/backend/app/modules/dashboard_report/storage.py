"""Where report PDFs (and design preview pictures) live: S3 when AWS_BUCKET is set, else locally.

S3 key `<PLATFORM_REPORTS_S3_PREFIX>state/<job_id>/<slug>.pdf` (the bucket is
shared with the portal's other files, hence the prefix). The bucket stays
private: a PDF is opened through a short-lived presigned link.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.core import s3
from app.core.config import settings


class StorageError(RuntimeError):
    """A PDF could not be written to (or read from) S3."""


configured = s3.configured


def key(job_id: str, slug: str) -> str:
    return f"{settings.reports_s3_prefix}state/{job_id}/{slug}.pdf"


def local_path(job_id: str, slug: str) -> Path:
    return Path(settings.reports_dir) / "state" / job_id / f"{slug}.pdf"


# The shared client (app/core/s3.py); kept under this name for the callers and tests here.
_client = s3.client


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
