"""File uploads: a batch's life around the reading and Save jobs (spec §6).

  create_batch     check the announced files, open a batch and one row per file
  receive_local    store a file sent to our own API (no bucket configured)
  start            check every file arrived, then hand the batch to the reading job
  manifest / table_rows / original   the review screen and the original files
  delete_batch / purge_expired / reap_interrupted / startup_cleanup
                   unsaved batches go, interrupted ones fail; S3 is never touched

Every id that leaves this module is a row's `key` (its external UUID as text).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import BinaryIO

from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core import s3
from app.core.config import settings
from app.helpers.dataframe import json_safe_records
from app.models import UploadBatch, UploadFile, UploadFinding, UploadTable
from app.models.common import utcnow
from app.models.web_base import parse_key
from app.modules.scraping import store
from app.modules.scraping.service import public_signals
from app.modules.uploads import storage
from app.modules.uploads.names import clean_name, kind_refusal

logger = logging.getLogger(__name__)

# A batch in these states is being worked on by a job: never deleted or purged.
BUSY = ("reading", "importing")
DELETABLE = ("uploading", "done", "failed")
SAVED_MESSAGE = "This upload was saved; open the saved tables instead."


class UploadError(Exception):
    """An upload request that can't be served; `status` is the HTTP status."""
    status = 422


class UploadRequestError(UploadError):
    status = 422


class UploadTooBig(UploadError):
    status = 413


class UploadType(UploadError):
    status = 415


class UploadBusy(UploadError):
    status = 429


class UploadConflict(UploadError):
    status = 409


class UploadNotFound(UploadError):
    status = 404


def max_bytes() -> int:
    return settings.max_upload_mb * 1024 * 1024


def hold_until(start: datetime) -> datetime:
    return start + timedelta(hours=settings.scrape_hold_hours)


def file_link(batch: UploadBatch, file: UploadFile) -> str:
    """Our API's address for the original file (a 302 to S3, or the file itself)."""
    return f"/uploads/{batch.key}/files/{file.key}"


# Asking for links ---------------------------------------------------------------------------

def _checked_names(files: list[dict]) -> list[tuple[str, int]]:
    """(cleaned name, announced size) per file, or the first reason to refuse (spec §6.1)."""
    if not files:
        raise UploadRequestError("Pick at least one file.")
    if len(files) > settings.upload_max_files:
        raise UploadRequestError(f"Upload at most {settings.upload_max_files} files at once.")
    checked, seen = [], set()
    for announced in files:
        name, size = clean_name(announced.get("name")), int(announced.get("size") or 0)
        refusal = kind_refusal(name)
        if refusal:
            raise UploadType(refusal)
        if size > max_bytes():
            raise UploadTooBig(f"{name} is larger than {settings.max_upload_mb} MB.")
        if size < 1:
            raise UploadRequestError(f"{name} is empty.")
        if name in seen:
            raise UploadRequestError(f"Two files are named {name}; rename one.")
        seen.add(name)
        checked.append((name, size))
    return checked


def _new_file(batch: UploadBatch, position: int, name: str, size: int) -> UploadFile:
    file = UploadFile(batch_id=batch.id, position=position, name=name, size=size,
                      status="waiting")
    if s3.configured():
        file.storage, file.bucket = "s3", settings.aws_bucket
        file.s3_key = storage.object_key(batch.key, position, name)
    else:
        file.storage = "local"
        file.local_path = str(storage.local_path(batch.key, position, name))
    return file


def create_batch(db: Session, files: list[dict],
                 survey_id: int | None = None) -> tuple[UploadBatch, list[UploadFile]]:
    """Open a batch for the announced files ({name, size} each). The links are made by the
    caller from the rows' keys; nothing reaches storage here."""
    checked = _checked_names(files)
    purge_expired(db)
    waiting = db.query(UploadBatch).filter(UploadBatch.status == "uploading").count()
    if waiting >= settings.upload_max_pending:
        raise UploadBusy("Too many uploads are waiting to start; try again in a while.")
    now = utcnow()
    batch = UploadBatch(status="uploading", blocked=[], created_at=now, expires_at=hold_until(now),
                        survey_id=survey_id)
    db.add(batch)
    db.flush()
    rows = [_new_file(batch, position, name, size)
            for position, (name, size) in enumerate(checked, start=1)]
    db.add_all(rows)
    db.commit()
    return batch, rows


def upload_link(file: UploadFile, local_url: str) -> dict:
    """{url, fields} for one file: a presigned S3 POST, or our own local route."""
    if file.storage == "s3":
        return storage.presigned_post(file.s3_key, max_bytes())
    return {"url": local_url, "fields": {}}


# Lookups ------------------------------------------------------------------------------------

def get_batch(db: Session, upload_id: str) -> UploadBatch:
    key = parse_key(upload_id)
    batch = db.query(UploadBatch).filter(UploadBatch.external_id == key).first() if key else None
    if batch is None:
        raise UploadNotFound(f"Upload '{upload_id}' not found.")
    return batch


def get_file(db: Session, batch: UploadBatch, file_id: str) -> UploadFile:
    key = parse_key(file_id)
    file = db.query(UploadFile).filter(UploadFile.external_id == key).first() if key else None
    if file is None or file.batch_id != batch.id:
        raise UploadNotFound(f"File '{file_id}' not found in upload '{batch.key}'.")
    return file


def get_finding(db: Session, batch: UploadBatch, finding_id: str) -> UploadFinding:
    key = parse_key(finding_id)
    finding = (db.query(UploadFinding).filter(UploadFinding.external_id == key).first()
               if key else None)
    if finding is None or finding.batch_id != batch.id:
        raise UploadNotFound(f"Finding '{finding_id}' not found in upload '{batch.key}'.")
    return finding


def batch_files(db: Session, batch: UploadBatch) -> list[UploadFile]:
    return (db.query(UploadFile).filter(UploadFile.batch_id == batch.id)
            .order_by(UploadFile.position).all())


# Receiving and starting ---------------------------------------------------------------------

def receive_local(db: Session, upload_id: str, file_id: str, stream: BinaryIO) -> None:
    """Store a file the browser sent to our own API (only when no bucket is configured)."""
    if s3.configured():
        raise UploadNotFound("Files go straight to storage; use the upload link.")
    batch = get_batch(db, upload_id)
    file = get_file(db, batch, file_id)
    if batch.status != "uploading":
        raise UploadConflict("This upload was already started; its files can't change.")
    try:
        file.size = storage.save_local(file, stream, max_bytes())
    except ValueError as exc:
        raise UploadTooBig(f"{file.name} is larger than {settings.max_upload_mb} MB.") from exc
    file.status = "arrived"
    db.commit()


def _skipped_ids(batch: UploadBatch, files: list[UploadFile], skip: list[str]) -> set[int]:
    by_key = {file.key: file.id for file in files}
    unknown = [key for key in skip if key not in by_key]
    if unknown:
        raise UploadRequestError(f"File '{unknown[0]}' is not in upload '{batch.key}'.")
    return {by_key[key] for key in skip}


def start(db: Session, upload_id: str, skip: list[str] | None = None) -> UploadBatch:
    """Check each file reached storage (recording its real size), then mark the batch
    `reading`. The caller enqueues the reading job."""
    batch = get_batch(db, upload_id)
    if batch.status != "uploading":
        raise UploadConflict("This upload was already started.")
    files = batch_files(db, batch)
    skipped = _skipped_ids(batch, files, skip or [])
    if len(skipped) == len(files):
        raise UploadRequestError("Every file was skipped; there is nothing to read.")
    sizes = {}
    for file in files:
        if file.id in skipped:
            continue
        size = storage.stored_size(file)
        if size is None:
            raise UploadConflict(f"{file.name} hasn't reached storage yet; send it again or skip it.")
        sizes[file.id] = size
    claimed = db.execute(update(UploadBatch)
                         .where(UploadBatch.id == batch.id, UploadBatch.status == "uploading")
                         .values(status="reading", progress="Waiting to be read"))
    if claimed.rowcount != 1:
        db.rollback()
        raise UploadConflict("This upload was already started.")
    for file in files:
        if file.id in skipped:
            file.status = "skipped"
        else:
            file.size, file.status = sizes[file.id], "arrived"
    db.commit()
    db.refresh(batch)
    return batch


# The review screen --------------------------------------------------------------------------

def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _file_entry(batch: UploadBatch, file: UploadFile) -> dict:
    return {"file_id": file.key, "name": file.name, "size": file.size, "status": file.status,
            "extracted": file.extracted, "flags": file.flags or [],
            "link": file_link(batch, file)}


def _table_entry(finding: UploadFinding, file_keys: dict[int, str],
                 table_keys: dict[int, str]) -> dict:
    return {"finding_id": finding.key, "file_id": file_keys.get(finding.file_id),
            "kind": finding.kind, "title": finding.title, "locator": finding.locator,
            "rows": finding.rows, "columns": finding.columns,
            "column_names": finding.column_names, "preview": finding.preview,
            "signals": public_signals(finding.signals), "suggested": finding.suggested,
            # The reader's title already starts with the file name.
            "default_name": finding.title,
            "imported_table_id": table_keys.get(finding.imported_table_id)}


def _text_entry(finding: UploadFinding, file_keys: dict[int, str]) -> dict:
    details = finding.details or {}
    return {"finding_id": finding.key, "file_id": file_keys.get(finding.file_id),
            "title": finding.title, "characters": details.get("characters"),
            "snippet": details.get("snippet")}


def _saved_table_keys(db: Session, findings: list[UploadFinding]) -> dict[int, str]:
    ids = {f.imported_table_id for f in findings if f.imported_table_id}
    if not ids:
        return {}
    return {t.id: t.key for t in db.query(UploadTable).filter(UploadTable.id.in_(ids))}


def manifest(db: Session, upload_id: str) -> dict:
    """Everything the review screen draws for one upload, findings grouped by file."""
    batch = get_batch(db, upload_id)
    files = batch_files(db, batch)
    findings = (db.query(UploadFinding).filter(UploadFinding.batch_id == batch.id)
                .order_by(UploadFinding.position).all())
    file_keys = {file.id: file.key for file in files}
    table_keys = _saved_table_keys(db, findings)
    return {
        "upload_id": batch.key, "status": batch.status, "progress": batch.progress,
        "error": batch.error, "job_id": batch.job_id, "created_at": iso(batch.created_at),
        "finished_at": iso(batch.finished_at), "expires_at": iso(batch.expires_at),
        "summary": batch.summary, "blocked": batch.blocked or [],
        "files": [_file_entry(batch, file) for file in files],
        "tables": [_table_entry(f, file_keys, table_keys) for f in findings if f.kind != "text"],
        "text": [_text_entry(f, file_keys) for f in findings if f.kind == "text"],
    }


def staging_dir(batch: UploadBatch):
    return store.scan_dir(batch.key, settings.upload_staging_dir)


def read_staged_table(batch: UploadBatch, finding: UploadFinding):
    return store.read_table(batch.key, finding.storage_path, settings.upload_staging_dir)


def table_rows(db: Session, upload_id: str, finding_id: str, limit: int, offset: int) -> dict:
    """One found table's rows, paged (the Website `table_rows` shape)."""
    batch = get_batch(db, upload_id)
    finding = get_finding(db, batch, finding_id)
    if finding.kind == "text":
        raise UploadRequestError("Only tables have rows.")
    if batch.status == "imported" or not staging_dir(batch).exists():
        raise UploadConflict(SAVED_MESSAGE)
    df = read_staged_table(batch, finding)
    part = df.iloc[offset: offset + limit]
    return {"total": int(len(df)), "columns": [str(c) for c in df.columns],
            "rows": json_safe_records(part)}


def original(db: Session, upload_id: str, file_id: str) -> UploadFile:
    """The file row behind `GET /uploads/{id}/files/{file_id}`."""
    batch = get_batch(db, upload_id)
    return get_file(db, batch, file_id)


# Deleting unsaved batches (never S3) --------------------------------------------------------

def has_saved_tables(db: Session, batch: UploadBatch) -> bool:
    """True once a table was saved from this batch: it is then the record of where that
    table came from (its findings say so, and a saved table points at one of its files)."""
    saved_finding = db.query(UploadFinding.id).filter(
        UploadFinding.batch_id == batch.id, UploadFinding.imported_table_id.is_not(None))
    file_in_use = (db.query(UploadTable.id).join(UploadFile, UploadFile.id == UploadTable.file_id)
                   .filter(UploadFile.batch_id == batch.id))
    return saved_finding.first() is not None or file_in_use.first() is not None


def _delete_rows(db: Session, batch: UploadBatch) -> None:
    """The batch, its files and findings; staging is the caller's next step."""
    for model in (UploadFinding, UploadFile):
        db.query(model).filter(model.batch_id == batch.id).delete(synchronize_session=False)
    db.delete(batch)


def delete_batch(db: Session, upload_id: str) -> None:
    """Discard an unsaved upload: its rows and staged tables. Its files stay in storage."""
    batch = get_batch(db, upload_id)
    if batch.status not in DELETABLE:
        raise UploadConflict(f"This upload is {batch.status} and can't be deleted.")
    if has_saved_tables(db, batch):
        raise UploadConflict("Some of this upload's tables were saved, so it is kept as the "
                             "record of where they came from.")
    key = batch.key
    _delete_rows(db, batch)
    db.commit()
    store.delete_scan_dir(key, settings.upload_staging_dir)


def trim_unsaved(db: Session, batch: UploadBatch) -> None:
    """A batch some tables were saved from: the unsaved findings and the staged tables go; the
    batch, its files and the saved findings stay as the record of where the tables came from."""
    in_use = db.query(UploadTable.finding_id).filter(UploadTable.finding_id.is_not(None))
    (db.query(UploadFinding)
     .filter(UploadFinding.batch_id == batch.id, UploadFinding.imported_table_id.is_(None),
             UploadFinding.id.not_in(in_use.scalar_subquery()))
     .delete(synchronize_session=False))
    batch.status, batch.expires_at = "imported", None
    db.commit()
    store.delete_scan_dir(batch.key, settings.upload_staging_dir)


def purge_expired(db: Session, now: datetime | None = None) -> int:
    """Delete unsaved batches past their hold (rows + staging, never S3). A batch with a
    saved table is provenance: only its unsaved leftovers go (`trim_unsaved`), and it loses
    its expiry (before 2026-12-16 its staged tables stayed on disk for good)."""
    now = now or utcnow()
    expired = (db.query(UploadBatch)
               .filter(UploadBatch.expires_at.is_not(None), UploadBatch.expires_at < now,
                       UploadBatch.status.not_in(BUSY))
               .all())
    purged = 0
    for batch in expired:
        if has_saved_tables(db, batch):
            trim_unsaved(db, batch)
            continue
        key = batch.key
        _delete_rows(db, batch)
        db.commit()
        store.delete_scan_dir(key, settings.upload_staging_dir)
        purged += 1
    return purged


RESTARTED_MESSAGE = "The server restarted while reading; upload the files again."


def reap_interrupted(db: Session) -> int:
    """At startup: a restart killed the jobs. A batch left reading is failed (its files stay
    in storage); one left saving goes back to `done`, keeping what was saved."""
    count = 0
    for batch in db.query(UploadBatch).filter(UploadBatch.status.in_(BUSY)):
        if batch.status == "reading":
            batch.status, batch.error, batch.finished_at = "failed", RESTARTED_MESSAGE, utcnow()
        else:
            batch.status = "done"  # what was saved stays; the rest can be saved until its hold ends
        count += 1
    if count:
        db.commit()
    return count


def startup_cleanup(db: Session) -> bool:
    """Reap interrupted batches and purge expired ones at startup; never block startup (the
    tables may not exist until the user applies the migration)."""
    try:
        reap_interrupted(db)
        purge_expired(db)
        return True
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Upload tables are missing or unreadable (%s); run `alembic upgrade "
                       "head`. The rest of the app is unaffected.", exc.__class__.__name__)
        return False
