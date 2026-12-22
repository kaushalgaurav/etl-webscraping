"""Sector insights tables (prefix `sec_`; spec docs/superpowers/specs/2026-12-21-sector-insights-design.md).

A sector holds any number of data (`SecData`), each independent: its own files, build, dashboard,
estimates and links. A build is an ordinary job (`jobs`, type `sector_build`): its id stamps every
number it writes, and the data switches to it when it finishes. Figures, places and arrows are small
and read whole, so they sit in `SecData.model` (the current build's); only the numbers get a table.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Float, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import utcnow
from app.models.web_base import BIGINT_ID, WebTableBase


class SecSector(Base):
    """One sector. `id` is the portal's sector id; Laravel owns the list and who may open it."""

    __tablename__ = "sec_sectors"

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    topic: Mapped[str | None] = mapped_column(String(60))
    partner_id: Mapped[int | None] = mapped_column(Integer)          # stored, not used yet
    # The assistant's answers by fingerprint, kept across builds and shared by the sector's data (stage 2).
    assistant_answers: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow,
                                                 onupdate=utcnow)


class SecData(WebTableBase, Base):
    """One heading in a sector's list: the files of one upload (more can be added later) and the
    dashboard built from them alone. Listed once its files have arrived (`last_job_id`)."""

    __tablename__ = "sec_data"

    sector_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)   # the heading
    topic: Mapped[str | None] = mapped_column(String(60))            # what the figures are about, for the assistant
    current_job_id: Mapped[str | None] = mapped_column(String(16))   # the build the dashboard shows
    last_job_id: Mapped[str | None] = mapped_column(String(16))      # the latest build queued
    # The current build's figures, places, arrows, unusual years and "How we read your data".
    model: Mapped[dict | None] = mapped_column(JSON)
    about: Mapped[dict | None] = mapped_column(JSON)                 # for the list: {figures, places, first, last}
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SecFile(WebTableBase, Base):
    """One uploaded file; stored like the ETL's uploads (app/modules/uploads/storage.py).
    status: waiting (link given) | uploaded | replaced | deleted."""

    __tablename__ = "sec_files"

    sector_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    data_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)       # sec_data.id
    upload_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    storage: Mapped[str] = mapped_column(String(8), nullable=False)    # s3 | local
    bucket: Mapped[str | None] = mapped_column(String(255))
    s3_key: Mapped[str | None] = mapped_column(String(1024))
    local_path: Mapped[str | None] = mapped_column(String(1024))
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    read_result: Mapped[dict | None] = mapped_column(JSON)            # what the last build read or skipped
    uploaded_by: Mapped[str | None] = mapped_column(String(64))
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replaced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SecValue(Base):
    """Every number of a build: actuals (with the unusual flag and source file) and estimates
    (with their method). `job_id` is the build's job."""

    __tablename__ = "sec_values"
    __table_args__ = (Index("ix_sec_values_job_figure_place", "job_id", "figure_key", "place"),)

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(String(16), nullable=False)
    figure_key: Mapped[str] = mapped_column(String(40), nullable=False)
    place: Mapped[str] = mapped_column(Text, nullable=False)
    period: Mapped[str | None] = mapped_column(String(40))            # as written; None = a snapshot
    start_year: Mapped[int | None] = mapped_column(Integer)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float | None] = mapped_column(Float)
    high: Mapped[float | None] = mapped_column(Float)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)     # actual | estimate
    unusual: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str | None] = mapped_column(Text)                  # actuals: file name
    method: Mapped[str | None] = mapped_column(String(20))            # estimates: last | line | chronos
