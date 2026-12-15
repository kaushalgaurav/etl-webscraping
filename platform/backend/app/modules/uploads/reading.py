"""The reading job (upload_read, spec §6.3): an upload's files, one at a time, through the
Website file reader; each table found is staged and scored as a Website search's tables are.

A file is fetched into memory, read, and let go before the next one: no copy of it is kept
on the server, only the staged tables (Parquet) and texts. A file that can't be read is
marked `unreadable` with the reader's reason; the others still go through.
"""
from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import UploadBatch, UploadFile, UploadFinding
from app.models.common import utcnow
from app.modules.scraping import files, staging, store, understand_model
from app.modules.scraping.fetcher import Deadline
from app.modules.scraping.items import FileExtract, TableItem, TextItem
from app.modules.uploads import service, storage

MB = 1_048_576
TIME_RAN_OUT = "not read: time ran out"
NO_TABLES = {
    "what": "upload", "code": "no_tables_in_file",
    "message": "No table was found in these files.",
    "suggestion": "A scanned PDF or a picture needs its text first; upload the spreadsheet if "
                  "you have it.",
}


def _unreadable(extract: FileExtract, tables_found: int) -> bool:
    """Scanned, refused by the reader, or nothing in it at all."""
    reader_gave_up = (extract.description == files.UNSUPPORTED
                      or extract.description.endswith("could not be read"))
    return ("scanned" in extract.flags or reader_gave_up
            or (tables_found == 0 and not extract.texts))


class _BatchReader:
    def __init__(self, db: Session, batch: UploadBatch, progress: Callable[[str], None]):
        self.db = db
        self.batch = batch
        self.say = progress
        self.deadline = Deadline(settings.upload_max_seconds)
        self.bytes_used = 0
        self.position = 0
        self.tables: list[UploadFinding] = []
        self.texts: list[UploadFinding] = []

    # findings ---------------------------------------------------------------------------
    def _next_position(self) -> int:
        self.position += 1
        return self.position

    def stage_table(self, item: TableItem, file: UploadFile) -> None:
        fid = uuid.uuid4()
        table = staging.staged_table(item)
        self.tables.append(UploadFinding(
            external_id=fid, batch_id=self.batch.id, file_id=file.id,
            position=self._next_position(), kind=item.kind, title=item.title,
            locator=item.locator, rows=table.rows, columns=table.columns,
            column_names=table.column_names, preview=table.preview, signals=table.signals,
            content_hash=table.content_hash,
            storage_path=store.write_table(self.batch.key, str(fid), table.df,
                                           settings.upload_staging_dir)))

    def add_text(self, item: TextItem, file: UploadFile) -> None:
        fid = uuid.uuid4()
        self.texts.append(UploadFinding(
            external_id=fid, batch_id=self.batch.id, file_id=file.id,
            position=self._next_position(), kind="text", title=item.title,
            locator={"source": "file", "file_url": item.source},
            details={"characters": len(item.text),
                     "snippet": item.text[: settings.scrape_snippet_chars]},
            storage_path=store.write_text(self.batch.key, str(fid), item.text,
                                          settings.upload_staging_dir)))

    # files ------------------------------------------------------------------------------
    def read_file(self, file: UploadFile) -> None:
        """Fetch, read and let go of one file; its status says how it went."""
        try:
            content = storage.read_bytes(file)
        except storage.UploadStorageError as exc:
            file.status, file.extracted = "unreadable", f"not read: {exc}"
            return
        before = len(self.tables)
        extract = files.read_file(
            content, file.name, f"upload:{file.name}", file.content_type, self.deadline,
            on_table=lambda table: self.stage_table(table, file),
            byte_budget=max(0, settings.scrape_total_mb * MB - self.bytes_used))
        del content
        self.bytes_used += extract.unpacked_bytes
        for text in extract.texts:
            self.add_text(text, file)
        file.extracted, file.flags = extract.description, list(extract.flags)
        file.status = "unreadable" if _unreadable(extract, len(self.tables) - before) else "read"

    def read_all(self) -> list[UploadFile]:
        to_read = [f for f in service.batch_files(self.db, self.batch) if f.status != "skipped"]
        for number, file in enumerate(to_read, start=1):
            if self.deadline.expired():
                file.status, file.extracted = "unreadable", TIME_RAN_OUT
                continue
            self.say(f"Reading {number} of {len(to_read)}: {file.name}")
            self.batch.progress = f"Reading {number} of {len(to_read)}: {file.name}"
            self.read_file(file)
            self.db.commit()
        return to_read

    def finish(self, read: list[UploadFile]) -> None:
        self.say("Judging tables")
        staging.judge(self.tables)
        understand_model.complete(
            self.tables,
            lambda f: store.read_table(self.batch.key, f.storage_path, settings.upload_staging_dir),
            self.deadline)
        self.db.add_all(self.tables + self.texts)
        blocked = [] if self.tables else [dict(NO_TABLES)]
        now = utcnow()
        self.batch.blocked = blocked
        self.batch.summary = {
            "tables": len(self.tables), "text": len(self.texts), "files": len(read),
            "unreadable": sum(f.status == "unreadable" for f in read), "blocked": len(blocked),
        }
        self.batch.status, self.batch.progress = "done", None
        self.batch.finished_at, self.batch.expires_at = now, service.hold_until(now)
        self.db.commit()


def run_read(db: Session, upload_id: str, progress: Callable[[str], None]) -> dict:
    """Read every arrived file of a started upload; the batch ends `done` (or `failed` on an
    unexpected error, which is raised for the job to record)."""
    batch = service.get_batch(db, upload_id)
    reader = _BatchReader(db, batch, progress)
    try:
        reader.finish(reader.read_all())
    except Exception as exc:
        db.rollback()
        batch = service.get_batch(db, upload_id)
        batch.status, batch.error, batch.finished_at = "failed", str(exc), utcnow()
        db.commit()
        raise
    return {"upload_id": batch.key, "summary": batch.summary}
