"""Which survey (and, for Nima, which person) owns an object (spec 2026-12-16 §7.4).

Each object is found the way its own router finds it (primary key, or the public `external_id`),
so the login check compares the same row the request will read. Database errors are not caught
here: app/core/access.py decides what a failed lookup means (report mode lets the call through).
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from app.models import Job
from app.models.agent import AgentAction, AgentConversation
from app.models.dashboard import DashKpi
from app.models.dataset import Dataset
from app.models.kpi import KpiRequest
from app.models.scrape import ScrapeScan
from app.models.upload import UploadBatch, UploadTable
from app.models.web_base import parse_key
from app.models.web_warehouse import WebTable
from app.models.workflow import Workflow, WorkflowRun


@dataclass(frozen=True)
class Owner:
    found: bool
    survey: int | None = None
    user: str | None = None


MISSING = Owner(found=False)


def _by_id(model):
    def find(db: Session, key: str) -> Owner:
        row = db.get(model, key)
        if row is None:
            return MISSING
        return Owner(True, row.survey_id, getattr(row, "user_id", None))
    return find


def _by_key(model):
    def find(db: Session, key: str) -> Owner:
        uid = parse_key(key)
        row = db.query(model.survey_id).filter(model.external_id == uid).first() if uid else None
        return Owner(True, row[0]) if row else MISSING
    return find


def _run(db: Session, key: str) -> Owner:
    run = db.get(WorkflowRun, key)
    if run is None:
        return MISSING
    workflow = db.get(Workflow, run.workflow_id)
    return Owner(True, workflow.survey_id if workflow else None)


def _ai_fetch(db: Session, key: str) -> Owner:
    from app.modules.ai_data import store  # its tables are made on first use, with raw SQL

    if not inspect(db.get_bind()).has_table(store.FETCHES):
        return MISSING
    row = db.execute(text(f"SELECT survey_id FROM {store.FETCHES} WHERE id = :f"), {"f": key}).first()
    return Owner(True, row[0]) if row else MISSING


_LOOKUPS = {
    "job": _by_id(Job),
    "dataset": _by_id(Dataset),
    "scan": _by_key(ScrapeScan),
    "upload": _by_key(UploadBatch),
    "web_table": _by_key(WebTable),
    "upload_table": _by_key(UploadTable),
    "workflow": _by_id(Workflow),
    "run": _run,
    "ai_fetch": _ai_fetch,
    "kpi_request": _by_id(KpiRequest),
    "kpi_added": _by_key(DashKpi),
    "conversation": _by_id(AgentConversation),
    "action": _by_id(AgentAction),
}
KINDS = frozenset(_LOOKUPS)


def lookup(db: Session, kind: str, key: str) -> Owner:
    """The owner of object `key` of `kind`, or MISSING when there is no such object."""
    try:
        find = _LOOKUPS[kind]
    except KeyError:
        raise ValueError(f"Unknown object kind '{kind}'.") from None
    return find(db, str(key))
