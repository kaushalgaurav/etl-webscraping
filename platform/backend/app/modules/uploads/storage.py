"""Where uploaded files live: S3 when a bucket is set, else a local folder.

S3 key `<PLATFORM_UPLOADS_S3_PREFIX><upload_id>/<position>-<name>`. The browser sends each
file straight to S3 through a presigned POST that allows only that key and sizes from 1 byte
to the limit; our API only checks it arrived, reads it in the job and signs links to it.
Nothing here deletes from S3: the originals are kept (spec §1).
"""
from __future__ import annotations

from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote

from app.core import s3
from app.core.config import settings
from app.models import UploadFile

_CHUNK = 1024 * 1024
_MISSING = {"404", "NoSuchKey", "NotFound",
            # The upload key has no s3:ListBucket, so S3 answers 403 for a key never sent.
            "403", "Forbidden", "AccessDenied"}


class UploadStorageError(RuntimeError):
    """S3 could not be reached, or refused for another reason than a missing file."""


def object_key(upload_key: str, position: int, name: str) -> str:
    return f"{settings.uploads_s3_prefix}{upload_key}/{position}-{name}"


def local_path(upload_key: str, position: int, name: str) -> Path:
    return Path(settings.uploads_local_dir) / upload_key / f"{position}-{name}"


def presigned_post(key: str, max_bytes: int) -> dict:
    """{url, fields}: the browser posts `fields` + the file to `url`. S3 itself refuses any
    other key, an empty file or one over `max_bytes`, and the link after its time is up."""
    post = s3.client().generate_presigned_post(
        Bucket=settings.aws_bucket, Key=key,
        Conditions=[["content-length-range", 1, max_bytes]],
        ExpiresIn=settings.upload_link_seconds)
    return {"url": post["url"], "fields": post["fields"]}


def stored_size(file: UploadFile) -> int | None:
    """The size the file really has in storage, or None when it never arrived."""
    if file.storage != "s3":
        path = Path(file.local_path) if file.local_path else None
        return path.stat().st_size if path and path.is_file() else None
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        head = s3.client().head_object(Bucket=file.bucket, Key=file.s3_key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in _MISSING:
            return None
        raise UploadStorageError(f"Could not check {file.name}: {exc}") from exc
    except BotoCoreError as exc:
        raise UploadStorageError(f"Could not check {file.name}: {exc}") from exc
    return int(head["ContentLength"])


def read_bytes(file: UploadFile) -> bytes:
    """The whole file, from S3 or the local folder."""
    if file.storage != "s3":
        return Path(file.local_path).read_bytes()
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        return s3.client().get_object(Bucket=file.bucket, Key=file.s3_key)["Body"].read()
    except (BotoCoreError, ClientError) as exc:
        raise UploadStorageError(f"Could not read {file.name}: {exc}") from exc


def save_local(file: UploadFile, stream: BinaryIO, max_bytes: int) -> int:
    """Write a locally received file to its `local_path`, a chunk at a time; past
    `max_bytes` nothing is kept and ValueError is raised. Returns the size written."""
    path = Path(file.local_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    written = 0
    try:
        with part.open("wb") as out:
            while chunk := stream.read(_CHUNK):
                written += len(chunk)
                if written > max_bytes:
                    raise ValueError(f"{file.name} is larger than {max_bytes:,} bytes.")
                out.write(chunk)
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)
    return written


def content_disposition(name: str, disposition: str = "attachment") -> str:
    """A Content-Disposition naming the file, readable for any name (RFC 5987 for non-ASCII)."""
    fallback = name.encode("ascii", "ignore").decode().replace('"', "").replace("\\", "") or "download"
    return f"{disposition}; filename=\"{fallback}\"; filename*=UTF-8''{quote(name, safe='')}"


def open_link(file: UploadFile) -> str:
    """A short-lived presigned GET that downloads the S3 file under its own name. A local
    file has no link: the API streams it instead."""
    if file.storage != "s3":
        raise ValueError("A local file has no S3 link.")
    return s3.client().generate_presigned_url(
        "get_object", ExpiresIn=settings.reports_link_seconds,
        Params={"Bucket": file.bucket, "Key": file.s3_key,
                "ResponseContentDisposition": content_disposition(file.name)})
