"""Builds that miss the assistant's answers repair themselves (spec §5.3): nobody is there to press
rebuild, and the assistant's key has expired overnight before. Once an hour, every data whose
shown build misses answers gets a rebuild, at most one repair per data every 6 hours. A dashboard
built before the assistant was used (stage 1), or before patterns were looked for (stage 2), counts as
missing them too.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.log import get_logger
from app.db.session import SessionLocal
from app.models import Job
from app.models.common import utcnow
from app.models.sectors import SecData
from app.modules.sectors import service

log = get_logger(__name__)
EVERY_SECONDS = 3600
GAP = timedelta(hours=6)

_thread: threading.Thread | None = None
_stop = threading.Event()


def _utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment


def _due(data: SecData, last: Job | None, now: datetime) -> bool:
    model = data.model or {}
    if not model.get("missing_answers", True) and "patterns" in model:
        return False
    if last is None:
        return True
    if last.status in ("queued", "running"):
        return False
    reason = ((last.result or {}).get("request") or {}).get("reason")
    return reason != "repair" or now - _utc(last.created_at) >= GAP


def tick(db: Session, now: datetime) -> list[str]:
    """Queue the repairs that are due; the keys of the data they are for."""
    out = []
    for data in db.query(SecData).filter(SecData.current_job_id.is_not(None), SecData.deleted_at.is_(None)).all():
        last = db.get(Job, data.last_job_id) if data.last_job_id else None
        if _due(data, last, now):
            service.queue_build(db, data, "repair")
            out.append(data.key)
    return out


def _loop() -> None:
    while not _stop.wait(EVERY_SECONDS):
        db = SessionLocal()
        try:
            queued = tick(db, utcnow())
            if queued:
                log.info("sectors: queued a repair build for %s", queued)
        except (OperationalError, ProgrammingError):
            log.warning("sectors: tables missing (run alembic upgrade head); no repairs")
        except Exception:  # noqa: BLE001
            log.exception("sectors: the repair check failed")
        finally:
            db.close()


def start() -> None:
    """Off where the scheduler is off, and without an assistant key (nothing could be repaired)."""
    global _thread
    if not settings.workflow_scheduler_enabled or not settings.llm_api_key or (_thread and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="sector-repair", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
    if _thread is not None:
        _thread.join(timeout=5)
