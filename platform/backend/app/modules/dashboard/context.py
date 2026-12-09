"""A small cache of loaded surveys, so filter changes don't re-read the database.

Keyed by the survey's latest merge (the newest dashboard_master / dashboard_state
record card) and the KPIs an admin added, so a new merge or an added / removed KPI is
picked up on the next request. A Website table
renamed since keeps its merged column until the next merge, so a rename alone
doesn't reload. Dataset ids are random, so "latest" is by time, never max(id).
"""
from __future__ import annotations

import threading
from collections import OrderedDict

from sqlalchemy.orm import Session

from app.models import Dataset
from app.modules.dashboard_report import added_kpis
from app.modules.dashboard_report import service as report_service
from app.modules.dashboard_report.summary import Context
from app.modules.merging.schema import LAYERS

SIZE = 4
_cache: OrderedDict[tuple, Context] = OrderedDict()
_lock = threading.Lock()


def latest_merge(db: Session, survey_id: int) -> str | None:
    """Id of the survey's newest merge record card (dashboard_master or dashboard_state)."""
    row = (db.query(Dataset.id)
           .filter(Dataset.survey_id == survey_id, Dataset.table_name.in_(LAYERS))
           .order_by(Dataset.created_at.desc(), Dataset.id.desc()).first())
    return row[0] if row else None


def cache_key(db: Session, survey_id: int) -> tuple:
    """Survey + newest merge + the KPIs an admin added (adding or removing one reloads)."""
    return (survey_id, latest_merge(db, survey_id), added_kpis.version(db, survey_id))


def get_context(db: Session, survey_id: int) -> Context:
    """Raises SummaryError when the survey has nothing merged."""
    key = cache_key(db, survey_id)
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    ctx = report_service.load_context(db, survey_id)
    with _lock:
        for old in [k for k in _cache if k[0] == survey_id]:
            del _cache[old]
        _cache[key] = ctx
        while len(_cache) > SIZE:
            _cache.popitem(last=False)
    return ctx


def invalidate(survey_id: int) -> None:
    with _lock:
        for old in [k for k in _cache if k[0] == survey_id]:
            del _cache[old]
