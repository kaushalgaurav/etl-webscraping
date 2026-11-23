"""Start workflows when their schedule says so.

A daemon thread wakes every `workflow_tick_seconds`, finds enabled workflows
whose `next_run_at` has passed, and starts each once. The claim is a
conditional UPDATE on `next_run_at`, so two app processes waking together
start one run, not two. The next slot is computed from *now*: after hours of
downtime a workflow runs once to catch up, not once per missed slot.
"""
import hashlib
import logging
import threading
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import SessionLocal
from app.models import Workflow, utcnow
from app.modules.workflows import runner

log = logging.getLogger(__name__)

_thread: threading.Thread | None = None
_stop = threading.Event()


def _as_utc(moment: datetime) -> datetime:
    # SQLite hands back naive datetimes; everything stored here is UTC.
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment


def next_run_after(schedule: dict, after: datetime) -> datetime | None:
    """The first scheduled moment strictly after `after`, in UTC (None for manual)."""
    kind = (schedule or {}).get("kind", "manual")
    if kind not in ("daily", "weekly") or not schedule.get("time"):
        return None
    tz = ZoneInfo(settings.workflow_timezone)
    local = _as_utc(after).astimezone(tz)
    hour, minute = map(int, schedule["time"].split(":"))
    candidate = datetime.combine(local.date(), time(hour, minute), tzinfo=tz)
    if kind == "daily":
        if candidate <= local:
            candidate += timedelta(days=1)
    else:
        candidate += timedelta(days=(int(schedule["weekday"]) - candidate.weekday()) % 7)
        if candidate <= local:
            candidate += timedelta(days=7)
    return candidate.astimezone(timezone.utc)


def default_slot(workflow_id: str) -> str:
    """A stable time between 01:00 and 04:59 IST, so refreshes don't all start at once."""
    minutes = int(hashlib.sha1(workflow_id.encode()).hexdigest(), 16) % 240
    return f"{1 + minutes // 60:02d}:{minutes % 60:02d}"


def tick(db: Session, now: datetime) -> list[str]:
    """Start every due workflow once. Returns the ids of the runs started."""
    now = _as_utc(now)
    due = (db.query(Workflow.id, Workflow.next_run_at, Workflow.schedule)
           .filter(Workflow.enabled.is_(True), Workflow.next_run_at.is_not(None),
                   Workflow.next_run_at <= now)
           .all())
    started = []
    for workflow_id, old, schedule in due:
        new = next_run_after(schedule, now)
        claimed = db.execute(
            update(Workflow)
            .where(Workflow.id == workflow_id, Workflow.next_run_at == old)
            .values(next_run_at=new)
            .execution_options(synchronize_session=False)
        ).rowcount
        db.commit()
        if not claimed:
            continue  # another process got there first
        try:
            started.append(runner.start_run(db, workflow_id, "schedule").id)
        except Exception:  # noqa: BLE001 — one bad workflow must not stop the others
            db.rollback()
            log.exception("could not start scheduled run for workflow %s", workflow_id)
    return started


def _loop() -> None:
    while not _stop.is_set():
        db = SessionLocal()
        try:
            tick(db, utcnow())
        except Exception:  # noqa: BLE001
            log.exception("workflow scheduler tick failed")
        finally:
            db.close()
        _stop.wait(settings.workflow_tick_seconds)


def start() -> None:
    global _thread
    if not settings.workflow_scheduler_enabled or (_thread and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="workflow-scheduler", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
    if _thread is not None:
        _thread.join(timeout=5)
