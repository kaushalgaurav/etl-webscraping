"""A small cache of loaded surveys, so filter changes don't re-read the database.

Keyed by the survey's latest merge (dashboard_master / dashboard_state record
cards), the latest change to its Website tables (renames) and the dashboard
config version, so a new merge or rename is picked up on the next request.
"""
from __future__ import annotations

import threading
from collections import OrderedDict

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import Dataset, WebTable
from app.modules.dashboard_report import service as report_service
from app.modules.dashboard_report.summary import Context
from app.modules.merging.schema import LAYERS

SIZE = 4
_cache: OrderedDict[tuple, Context] = OrderedDict()
_lock = threading.Lock()


def config_version(db: Session, survey_id: int) -> int:
    """The survey's dashboard config version (0 until a config is saved)."""
    return 0


def cache_key(db: Session, survey_id: int) -> tuple:
    merged = (db.query(func.max(Dataset.id))
              .filter(Dataset.survey_id == survey_id, Dataset.table_name.in_(LAYERS)).scalar())
    renamed = db.query(func.max(WebTable.updated_at)).filter(WebTable.survey_id == survey_id).scalar()
    return (survey_id, merged, str(renamed) if renamed else None, config_version(db, survey_id))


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
