"""Where report PDFs live: S3 when AWS_BUCKET is set, else the local reports folder.

S3 key `<PLATFORM_REPORTS_S3_PREFIX>state/<job_id>/<slug>.pdf` (the bucket is
shared with the portal's other files, hence the prefix). The bucket stays
private: a PDF is opened through a short-lived presigned link.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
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


def _client():
    """Built per call: cheap, and settings may change between calls (tests)."""
    import boto3

    extra = {}
    if settings.aws_access_key_id and settings.aws_secret_access_key:
        extra = {"aws_access_key_id": settings.aws_access_key_id,
                 "aws_secret_access_key": settings.aws_secret_access_key}
    return boto3.client("s3", region_name=settings.aws_region, **extra)


def put(job_id: str, slug: str, data: bytes) -> str:
    """Store one PDF; returns "s3" or "local"."""
    if not configured():
        path = local_path(job_id, slug)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return "local"
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        _client().put_object(Bucket=settings.aws_bucket, Key=key(job_id, slug), Body=data,
                             ContentType="application/pdf")
    except (BotoCoreError, ClientError) as exc:
        raise StorageError(f"Could not store the PDF: {exc}") from exc
    return "s3"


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
