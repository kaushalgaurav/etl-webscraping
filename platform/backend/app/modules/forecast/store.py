"""Storage of predictive estimates: one run per job, many rows per run.

A succeeded/partial run deletes every older run of the survey (rows cascade), so a
survey holds one current set. A failed/unavailable run leaves the previous one current.
"""
from datetime import datetime, timezone

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.models import DashForecast, DashForecastRun

INTERRUPTED = "Interrupted: the server restarted while this run was going."
_KEEP = ("succeeded", "partial")


def start_run(db: Session, survey_id: int, merged_dataset_id: str | None,
              job_id: str | None, model: str) -> DashForecastRun:
    run = DashForecastRun(survey_id=survey_id, merged_dataset_id=merged_dataset_id,
                          job_id=job_id, model=model, status="running")
    db.add(run)
    db.commit()
    return run


def save(db: Session, run: DashForecastRun, rows: list[dict]) -> None:
    if not rows:
        return
    db.bulk_insert_mappings(DashForecast, [
        {**r, "run_id": run.id, "survey_id": run.survey_id} for r in rows])
    db.commit()


def finish(db: Session, run: DashForecastRun, status: str, counts: dict,
           seconds: float, error: str | None = None) -> None:
    run.status = status
    run.counts = counts
    run.seconds = seconds
    run.error = error
    run.finished_at = datetime.now(timezone.utc)
    if status in _KEEP:
        # Rows go with their run: done here too, because SQLite ignores ON DELETE
        # CASCADE unless foreign keys are on.
        old = [r for (r,) in db.query(DashForecastRun.id).filter(
            DashForecastRun.survey_id == run.survey_id, DashForecastRun.id != run.id)]
        if old:
            db.execute(delete(DashForecast).where(DashForecast.run_id.in_(old)))
            db.execute(delete(DashForecastRun).where(DashForecastRun.id.in_(old)))
    db.commit()


def current(db: Session, survey_id: int) -> DashForecastRun | None:
    return (db.query(DashForecastRun)
            .filter(DashForecastRun.survey_id == survey_id, DashForecastRun.status.in_(_KEEP))
            .order_by(DashForecastRun.id.desc()).first())


def latest(db: Session, survey_id: int) -> DashForecastRun | None:
    """The newest run that has ended, whatever its status (to tell "unavailable" from "updating")."""
    return (db.query(DashForecastRun)
            .filter(DashForecastRun.survey_id == survey_id,
                    DashForecastRun.status.notin_(("running", "queued")))
            .order_by(DashForecastRun.id.desc()).first())


def rows_for_place(db: Session, run_id: int, place_key: str) -> list[DashForecast]:
    return (db.query(DashForecast)
            .filter(DashForecast.run_id == run_id, DashForecast.place_key == place_key)
            .order_by(DashForecast.figure_key, DashForecast.step).all())


def reap_interrupted(db: Session) -> list[int]:
    """Marks runs a restart cut off as failed; -> their survey ids (to queue them again)."""
    runs = db.query(DashForecastRun).filter(
        DashForecastRun.status.in_(("running", "queued"))).all()
    for run in runs:
        run.status = "failed"
        run.error = INTERRUPTED
        run.finished_at = datetime.now(timezone.utc)
    db.commit()
    return [run.survey_id for run in runs]
