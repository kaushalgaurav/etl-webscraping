"""Workflow engine tables.

A workflow is a saved, scheduled flow (an ETL refresh now; monitoring later).
Every run, and every step of a run, is a row, so what happened at 2 AM can be
read the next morning. Metric snapshots keep each run's KPI values so later
runs (and the agent) can compare against history. Nothing here knows what an
ETL refresh is — the workflow `type` decides that.

`partner_id` points at the partners table that lives outside this backend
(white-label clients on one shared deployment). It is required, defaults to
Nimbli's row (`PLATFORM_DEFAULT_PARTNER_ID`), and has no foreign key until
that table exists here.
"""
from datetime import datetime

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String,
                        Text, func, text)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.partner import default_partner_id
from app.db.base import Base
from app.models.common import new_id, utcnow


class Workflow(Base):
    __tablename__ = "workflows"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    type: Mapped[str] = mapped_column(String(32))
    partner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True,
                                            default=default_partner_id)
    survey_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    # {"kind": "daily"|"weekly"|"manual", "time": "HH:MM", "weekday": 0-6|None}
    schedule: Mapped[dict] = mapped_column(JSON, default=dict)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True,
                                                         index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Bumped on every config/schedule change; runs and agent proposals record
    # the version they were based on.
    version: Mapped[int] = mapped_column(Integer, default=1)
    # Per source: {key: {"last_fetched_at": iso, "last_status": str}}.
    source_state: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow,
                                                 onupdate=utcnow)

    # One workflow of a type per survey per partner. A plain unique constraint
    # would not do: Postgres and SQLite treat NULLs as distinct, so rows with
    # no survey would never clash. Coalescing to 0 makes them. (partner_id is
    # NOT NULL now; its coalesce is kept so the migration's index matches.)
    __table_args__ = (
        Index("uq_workflows_partner_type_survey",
              func.coalesce(partner_id, 0), type, func.coalesce(survey_id, 0), unique=True),
    )


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    workflow_id: Mapped[str] = mapped_column(String(16), ForeignKey("workflows.id"), index=True)
    workflow_version: Mapped[int] = mapped_column(Integer)
    trigger: Mapped[str] = mapped_column(String(16))  # schedule | manual
    # queued|running|succeeded|partial|failed|interrupted|skipped
    status: Mapped[str] = mapped_column(String(16), default="queued")
    # Values steps hand to later steps (dataset ids, outcomes); kept for audit.
    state: Mapped[dict] = mapped_column(JSON, default=dict)
    summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    report_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # At most one queued/running run per workflow, enforced by the database:
    # two "Run now" presses at the same instant both pass the check in code.
    __table_args__ = (
        Index("uq_workflow_runs_one_active", "workflow_id", unique=True,
              sqlite_where=text("status IN ('queued', 'running')"),
              postgresql_where=text("status IN ('queued', 'running')")),
    )


class WorkflowStep(Base):
    __tablename__ = "workflow_steps"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(String(16), ForeignKey("workflow_runs.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="queued")
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MetricSnapshot(Base):
    """One KPI value for one place and one period, as a run computed it.

    Stored per period and never summed across periods: HMIS periods are
    cumulative year-to-date, so adding them would double count.
    """
    __tablename__ = "metric_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(16), ForeignKey("workflow_runs.id"), index=True)
    workflow_id: Mapped[str] = mapped_column(String(16), index=True)
    metric_key: Mapped[str] = mapped_column(String(128))
    metric_name: Mapped[str] = mapped_column(Text)
    group_level: Mapped[str] = mapped_column(String(16))  # india|state|district|<other>
    group_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    group_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    period: Mapped[str] = mapped_column(String(32))
    period_order: Mapped[int] = mapped_column(Integer, default=0)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source: Mapped[str] = mapped_column(String(32))
    flags: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    __table_args__ = (
        Index("ix_metric_snapshots_lookup", "workflow_id", "metric_key", "group_level", "period"),
    )


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    partner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True,
                                            default=default_partner_id)
    # None = everyone in the partner.
    user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    kind: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    link: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
