"""Metric snapshots: the KPI values each run computed, kept as history.

One row per metric, place and period. Values are stored per period and never
summed across periods. Comparing runs, the report and the agent's answers
about the past all read from here; nothing recomputes old numbers.
"""
import math
from dataclasses import asdict, dataclass, fields

import pandas as pd
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import MetricSnapshot, WorkflowRun


@dataclass
class MetricRow:
    metric_key: str
    metric_name: str
    group_level: str  # india | state | district | <other>
    group_key: str | None
    group_label: str | None
    period: str
    period_order: int
    value: float | None
    unit: str | None
    source: str
    flags: dict | None = None


FIELDS = [f.name for f in fields(MetricRow)]


def _clean(value):
    if value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(value) or math.isinf(value) else value


def write_snapshots(db: Session, run: WorkflowRun, rows: list[MetricRow]) -> int:
    db.bulk_insert_mappings(MetricSnapshot, [
        {**asdict(row), "value": _clean(row.value), "run_id": run.id,
         "workflow_id": run.workflow_id}
        for row in rows])
    db.commit()
    return len(rows)


def _as_dict(snapshot: MetricSnapshot) -> dict:
    return {"run_id": snapshot.run_id, **{name: getattr(snapshot, name) for name in FIELDS}}


def load_run_frame(db: Session, run_id: str) -> pd.DataFrame:
    rows = db.query(MetricSnapshot).filter(MetricSnapshot.run_id == run_id).all()
    return pd.DataFrame([{name: getattr(r, name) for name in FIELDS} for r in rows],
                        columns=FIELDS)


def latest_snapshotted_run_id(db: Session, workflow_id: str) -> str | None:
    row = (db.query(MetricSnapshot.run_id)
           .join(WorkflowRun, WorkflowRun.id == MetricSnapshot.run_id)
           .filter(MetricSnapshot.workflow_id == workflow_id)
           .group_by(MetricSnapshot.run_id)
           .order_by(func.max(WorkflowRun.created_at).desc())
           .first())
    return row[0] if row else None


def query(db: Session, workflow_id: str, *, metric_key: str | None = None,
          group_level: str | None = None, group_key: str | None = None,
          period: str | None = None, run_id: str | None = None, limit: int = 1000) -> list[dict]:
    """Snapshot rows of one run (the latest that has any, by default)."""
    run_id = run_id or latest_snapshotted_run_id(db, workflow_id)
    if run_id is None:
        return []
    q = db.query(MetricSnapshot).filter(MetricSnapshot.workflow_id == workflow_id,
                                        MetricSnapshot.run_id == run_id)
    for column, value in ((MetricSnapshot.metric_key, metric_key),
                          (MetricSnapshot.group_level, group_level),
                          (MetricSnapshot.group_key, group_key),
                          (MetricSnapshot.period, period)):
        if value is not None:
            q = q.filter(column == value)
    q = q.order_by(MetricSnapshot.metric_key, MetricSnapshot.period_order, MetricSnapshot.id)
    return [_as_dict(s) for s in q.limit(limit).all()]
