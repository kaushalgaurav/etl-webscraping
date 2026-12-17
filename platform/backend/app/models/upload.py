"""File uploads: upload_batches -> upload_files -> upload_findings -> upload_tables, then
the three layers upload_raw -> upload_clean -> upload_master.

Modelled on the Website flow (scrape_*, web_*): a batch is the short-lived holding
area, a saved table and its layers are the data. Spec:
docs/superpowers/specs/2026-12-14-file-uploads-design.md §5.
"""
from datetime import datetime

from sqlalchemy import (JSON, BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String,
                        Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.web_base import BIGINT_ID, WebTableBase
from app.models.web_warehouse import _district_key


class UploadBatch(WebTableBase, Base):
    __tablename__ = "upload_batches"

    # uploading | reading | done | failed | importing
    status: Mapped[str] = mapped_column(String(16), default="uploading")
    progress: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # "Couldn't read" entries: {"what", "code", "message", "suggestion"}
    blocked: Mapped[list] = mapped_column(JSON, default=list)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # The survey whose page opened the batch (from the caller's note; spec 2026-12-16 §7.4).
    survey_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # None once saved: a saved batch is provenance and is kept.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UploadFile(WebTableBase, Base):
    __tablename__ = "upload_files"

    batch_id: Mapped[int] = mapped_column(BIGINT_ID, ForeignKey("upload_batches.id"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(Text)
    size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    content_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    # s3 (bucket + s3_key) | local (local_path)
    storage: Mapped[str] = mapped_column(String(8))
    bucket: Mapped[str | None] = mapped_column(Text, nullable=True)
    s3_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    local_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    # waiting | arrived | read | unreadable | skipped
    status: Mapped[str] = mapped_column(String(16), default="waiting")
    # The reader's description, e.g. "Excel, 3 sheets".
    extracted: Mapped[str | None] = mapped_column(Text, nullable=True)
    flags: Mapped[list] = mapped_column(JSON, default=list)


class UploadFinding(WebTableBase, Base):
    __tablename__ = "upload_findings"

    batch_id: Mapped[int] = mapped_column(BIGINT_ID, ForeignKey("upload_batches.id"), index=True)
    file_id: Mapped[int] = mapped_column(BIGINT_ID, ForeignKey("upload_files.id"), index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    # file_table | pdf_table | docx_table | text
    kind: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(Text)
    # Where in the file: sheet / page / table_index / path.
    locator: Mapped[dict] = mapped_column(JSON, default=dict)
    rows: Mapped[int | None] = mapped_column(Integer, nullable=True)
    columns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    column_names: Mapped[list | None] = mapped_column(JSON, nullable=True)
    preview: Mapped[list | None] = mapped_column(JSON, nullable=True)
    signals: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    suggested: Mapped[str | None] = mapped_column(String(8), nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # The staged Parquet of the table.
    storage_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    imported_table_id: Mapped[int | None] = mapped_column(
        BIGINT_ID, ForeignKey("upload_tables.id"), nullable=True)


class UploadTable(WebTableBase, Base):
    __tablename__ = "upload_tables"

    survey_id: Mapped[int] = mapped_column(Integer, index=True)
    # The file it came from; moves to the newest file when Save replaces the table.
    file_id: Mapped[int] = mapped_column(BIGINT_ID, ForeignKey("upload_files.id"), index=True)
    # upload_findings points back at this table, so Postgres needs this FK added
    # after both tables exist (use_alter).
    finding_id: Mapped[int | None] = mapped_column(
        BIGINT_ID, ForeignKey("upload_findings.id", use_alter=True,
                              name="fk_upload_tables_finding_id"), nullable=True)
    # The record card in `datasets` for the newest Save.
    dataset_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    name: Mapped[str] = mapped_column(Text)
    file_name: Mapped[str] = mapped_column(Text)
    source_locator: Mapped[dict] = mapped_column(JSON, default=dict)
    place_column: Mapped[str | None] = mapped_column(Text, nullable=True)
    state_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    state_column: Mapped[str | None] = mapped_column(Text, nullable=True)
    year: Mapped[str | None] = mapped_column(String(40), nullable=True)
    year_column: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Long tables: the column naming each row's indicator.
    indicator_column: Mapped[str | None] = mapped_column(Text, nullable=True)
    kept_columns: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # saved | cleaned
    status: Mapped[str] = mapped_column(String(16), default="saved")
    match_summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class UploadRaw(WebTableBase, Base):
    __tablename__ = "upload_raw"

    survey_id: Mapped[int] = mapped_column(Integer, index=True)
    upload_table_id: Mapped[int] = mapped_column(
        BIGINT_ID, ForeignKey("upload_tables.id"), index=True)
    row_number: Mapped[int] = mapped_column(Integer)
    place_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    state_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    year_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    column_name: Mapped[str] = mapped_column(Text)
    value_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    level: Mapped[str] = mapped_column(String(8), default="district", server_default="district")


class UploadClean(WebTableBase, Base):
    __tablename__ = "upload_clean"

    survey_id: Mapped[int] = mapped_column(Integer, index=True)
    upload_table_id: Mapped[int] = mapped_column(
        BIGINT_ID, ForeignKey("upload_tables.id"), index=True)
    raw_id: Mapped[int | None] = mapped_column(BIGINT_ID, ForeignKey("upload_raw.id"),
                                               nullable=True)
    state_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    state_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    district_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    district_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unique_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    matched: Mapped[bool] = mapped_column(Boolean, default=False)
    year: Mapped[str | None] = mapped_column(String(40), nullable=True)
    indicator: Mapped[str] = mapped_column(Text)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    level: Mapped[str] = mapped_column(String(8), default="district", server_default="district")


class UploadMaster(WebTableBase, Base):
    __tablename__ = "upload_master"
    __table_args__ = (
        UniqueConstraint("upload_table_id", "place_key", "year", "indicator",
                         name="uq_upload_master_place"),
    )

    survey_id: Mapped[int] = mapped_column(Integer, index=True)
    upload_table_id: Mapped[int] = mapped_column(
        BIGINT_ID, ForeignKey("upload_tables.id"), index=True)
    state_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    state_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    district_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    district_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unique_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    year: Mapped[str] = mapped_column(String(40))
    indicator: Mapped[str] = mapped_column(Text)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    # "d:<unique_id>" for a district row.
    place_key: Mapped[str] = mapped_column(String(32), default=_district_key)
    level: Mapped[str] = mapped_column(String(8), default="district", server_default="district")
