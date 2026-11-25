"""Run a workflow: its steps in order, each recorded, on the engine's own worker.

Runs use a separate one-thread pool, not the jobs pool: an ETL refresh can
take an hour, and the jobs pool's two workers serve the portal's own fetches
and merges. One thread also means two refreshes never hit the government
sites at the same time.
"""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models import Workflow, WorkflowRun, WorkflowStep, utcnow
from app.modules.workflows.context import RunContext, StepResult, overall_status
from app.modules.workflows.registry import get_type

log = logging.getLogger(__name__)

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="workflow")
# Called with (db, run) after every run finishes, e.g. to index it for the assistant.
_listeners: list = []
_progress_lock = threading.Lock()

ACTIVE = ("queued", "running")
INTERRUPTED_MESSAGE = "Interrupted: the server restarted while this run was going."


def add_listener(fn) -> None:
    if fn not in _listeners:
        _listeners.append(fn)


def _notify_listeners(db: Session, run: WorkflowRun) -> None:
    for fn in list(_listeners):
        try:
            fn(db, run)
        except Exception:  # noqa: BLE001 — a listener must never affect the run
            db.rollback()
            log.exception("workflow run listener failed for run %s", run.id)


class RunInProgress(Exception):
    """A manual run was asked for while one is queued or running."""


def _busy_run(db: Session, workflow_id: str) -> WorkflowRun | None:
    return (db.query(WorkflowRun)
            .filter(WorkflowRun.workflow_id == workflow_id, WorkflowRun.status.in_(ACTIVE))
            .first())


def _refuse(db: Session, workflow: Workflow, trigger: str, busy: WorkflowRun | None) -> WorkflowRun:
    """A run is already going: refuse a manual start, record a scheduled one as skipped."""
    what = f"{busy.status} ({busy.id})" if busy else "starting"
    if trigger != "schedule":
        raise RunInProgress(f"A run of this workflow is already {what}.")
    run = WorkflowRun(workflow_id=workflow.id, workflow_version=workflow.version,
                      trigger=trigger, status="skipped", finished_at=utcnow(),
                      error=f"Skipped: another run was already {what}.")
    db.add(run); db.commit(); db.refresh(run)
    return run


def start_run(db: Session, workflow_id: str, trigger: str, *, submit: bool = True) -> WorkflowRun:
    """Queue a run. A scheduled run that finds one going is recorded as skipped."""
    workflow = db.get(Workflow, workflow_id)
    if workflow is None:
        raise KeyError(workflow_id)
    busy = _busy_run(db, workflow_id)
    if busy is not None:
        return _refuse(db, workflow, trigger, busy)
    run = WorkflowRun(workflow_id=workflow_id, workflow_version=workflow.version,
                      trigger=trigger, status="queued")
    db.add(run)
    try:
        db.commit()
    except IntegrityError:
        # Lost a race with another start: the database allows one active run.
        db.rollback()
        winner = (db.query(WorkflowRun)
                  .filter(WorkflowRun.workflow_id == workflow_id, WorkflowRun.status.in_(ACTIVE))
                  .first())
        return _refuse(db, workflow, trigger, winner)
    db.refresh(run)
    if submit:
        _executor.submit(execute_run, run.id)
    return run


def _progress_writer(run_id: str):
    """Show the latest progress message on the run, from a session of its own.

    A separate session so a progress line never commits a step's half-done
    work. Best effort: a locked database must not fail the step.
    """
    def progress(message: str) -> None:
        with _progress_lock:
            db = SessionLocal()
            try:
                run = db.get(WorkflowRun, run_id)
                run.state = {**(run.state or {}), "progress": message}
                db.commit()
            except Exception:  # noqa: BLE001
                db.rollback()
                log.debug("progress update failed for run %s", run_id, exc_info=True)
            finally:
                db.close()
    return progress


def _previous_run(db: Session, run: WorkflowRun) -> WorkflowRun | None:
    return (db.query(WorkflowRun)
            .filter(WorkflowRun.workflow_id == run.workflow_id, WorkflowRun.id != run.id,
                    WorkflowRun.status.in_(("succeeded", "partial")),
                    WorkflowRun.created_at <= run.created_at)
            .order_by(WorkflowRun.created_at.desc())
            .first())


def _finish(db: Session, run: WorkflowRun, status: str, error: str | None = None) -> None:
    run.status = status
    run.error = error
    run.finished_at = utcnow()
    db.commit()


def execute_run(run_id: str) -> None:
    """Run every step of one run. Never raises: everything ends up on the run row."""
    db = SessionLocal()
    try:
        run = db.get(WorkflowRun, run_id)
        if run is None:
            return
        workflow = db.get(Workflow, run.workflow_id)
        run.status = "running"
        run.started_at = utcnow()
        db.commit()
        try:
            wtype = get_type(workflow.type)
            config = wtype.config_model.model_validate(workflow.config or {})
        except Exception as exc:  # noqa: BLE001 — unknown type or invalid config
            _finish(db, run, "failed", f"Invalid workflow setup: {exc}")
            return

        ctx = RunContext(db=db, workflow=workflow, run=run, config=config, state={},
                         previous_run=_previous_run(db, run), steps_so_far=[],
                         progress=_progress_writer(run.id))
        stopped = False
        for position, step in enumerate(wtype.steps):
            record = WorkflowStep(run_id=run.id, position=position, name=step.name)
            if stopped and not step.always:
                record.status = "skipped"
                db.add(record); db.commit()
                continue
            record.status = "running"
            record.started_at = utcnow()
            db.add(record); db.commit()
            try:
                result = step.fn(ctx)
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                log.exception("workflow step %s failed in run %s", step.name, run.id)
                result = StepResult("failed", error=str(exc) or type(exc).__name__)
            record.status = result.status
            record.result = result.result
            record.warnings = list(result.warnings)
            record.error = result.error
            record.finished_at = utcnow()
            db.commit()
            ctx.steps_so_far.append((step, result))
            if result.status == "failed" and step.on_failure == "stop":
                stopped = True

        run.state = ctx.state
        _finish(db, run, overall_status(ctx.steps_so_far))
        _notify_listeners(db, run)
    except Exception as exc:  # noqa: BLE001 — the engine itself broke
        log.exception("workflow run %s crashed", run_id)
        db.rollback()
        run = db.get(WorkflowRun, run_id)
        if run is not None:
            _finish(db, run, "failed", f"Run crashed: {exc}")
    finally:
        db.close()


def reap_interrupted_runs(db: Session) -> int:
    """At startup: runs left queued/running by a restart can never finish."""
    stuck = db.query(WorkflowRun).filter(WorkflowRun.status.in_(ACTIVE)).all()
    for run in stuck:
        run.status = "interrupted"
        run.error = INTERRUPTED_MESSAGE
        run.finished_at = utcnow()
    db.commit()
    return len(stuck)


def shutdown() -> None:
    _executor.shutdown(wait=False, cancel_futures=True)
