"""Start and stop the workflow engine with the app."""
import logging

from sqlalchemy.exc import SQLAlchemyError

from app.db.session import SessionLocal
from app.modules.workflows import runner, scheduler

log = logging.getLogger(__name__)


def start() -> bool:
    """Mark runs a restart cut off, then start the scheduler. False if the engine is off.

    Migrations are applied by hand, so the code can be deployed before its
    tables exist; the rest of the app must still start then.
    """
    db = SessionLocal()
    try:
        runner.reap_interrupted_runs(db)
    except SQLAlchemyError:
        db.rollback()
        log.warning("Workflow engine not started: its tables are missing. Apply the "
                    "migration (alembic upgrade head) and restart.", exc_info=True)
        return False
    finally:
        db.close()
    scheduler.start()  # no-op when PLATFORM_WORKFLOW_SCHEDULER_ENABLED=false
    return True


def stop() -> None:
    scheduler.stop()
    runner.shutdown()
