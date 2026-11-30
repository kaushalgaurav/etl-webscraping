"""Create, change and look up workflows (validation, version, next run time)."""
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Workflow, WorkflowRun, new_id, utcnow
from app.modules.workflows.registry import UnknownWorkflowType, get_type
from app.modules.workflows.scheduler import default_slot, next_run_after
from app.core.partner import resolve_partner_id
from app.modules.workflows.scope import partner_filter


class WorkflowExists(Exception):
    """This partner already has a workflow of this type for this survey."""


def _validation_message(exc: ValidationError) -> str:
    return "; ".join(e["msg"].removeprefix("Value error, ") for e in exc.errors())


def validate_config(type_name: str, config: dict, db: Session | None = None) -> dict:
    """The config as the type's model accepts it; 422 with the reason otherwise."""
    try:
        wtype = get_type(type_name)
    except UnknownWorkflowType:
        raise HTTPException(status_code=422, detail=f"Unknown workflow type '{type_name}'.")
    try:
        parsed = wtype.config_model.model_validate(config)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=_validation_message(exc)) from exc
    if db is not None and wtype.validate_against_db is not None:
        try:
            wtype.validate_against_db(db, parsed)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    return parsed.model_dump(mode="json")


def _schedule(workflow_id: str, schedule: dict) -> dict:
    schedule = {"kind": "manual", "time": None, "weekday": None, **(schedule or {})}
    if schedule["kind"] in ("daily", "weekly") and not schedule.get("time"):
        schedule["time"] = default_slot(workflow_id)
    if schedule["kind"] == "weekly" and schedule.get("weekday") is None:
        raise HTTPException(status_code=422, detail="A weekly schedule needs a weekday (0 = Monday).")
    return schedule


def _survey_of(clean: dict, survey_id: int | None) -> int | None:
    """The workflow's survey: the config's own, which every step uses. A
    different top-level survey_id would let two workflows refresh one survey."""
    configured = clean.get("survey_id")
    if configured is None:
        return survey_id
    if survey_id is not None and survey_id != configured:
        raise HTTPException(status_code=422, detail=(
            f"survey_id {survey_id} does not match the setup's survey_id {configured}."))
    return configured


def create_workflow(db: Session, *, type: str, partner_id: int | None, survey_id: int | None,
                    name: str, config: dict, schedule: dict, enabled: bool = True,
                    source_state: dict | None = None) -> Workflow:
    clean = validate_config(type, config, db)
    survey_id = _survey_of(clean, survey_id)
    workflow_id = new_id()
    schedule = _schedule(workflow_id, schedule)
    workflow = Workflow(id=workflow_id, type=type, partner_id=resolve_partner_id(partner_id),
                        survey_id=survey_id,
                        name=name, config=clean, schedule=schedule, enabled=enabled,
                        source_state=source_state or {},
                        next_run_at=next_run_after(schedule, utcnow()) if enabled else None)
    db.add(workflow)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise WorkflowExists(f"A {type} workflow already exists for survey {survey_id}.") from exc
    db.refresh(workflow)
    return workflow


def update_workflow(db: Session, workflow: Workflow, *, config: dict | None = None,
                    schedule: dict | None = None, enabled: bool | None = None,
                    name: str | None = None) -> Workflow:
    if config is not None:
        clean = validate_config(workflow.type, config, db)
        if workflow.survey_id is not None:
            _survey_of(clean, workflow.survey_id)  # a setup can't move to another survey
        if clean != workflow.config:
            workflow.config = clean
            workflow.version += 1
    if schedule is not None:
        workflow.schedule = _schedule(workflow.id, schedule)
    if enabled is not None:
        workflow.enabled = enabled
    if name is not None:
        workflow.name = name
    workflow.next_run_at = (next_run_after(workflow.schedule, utcnow())
                            if workflow.enabled else None)
    db.commit()
    db.refresh(workflow)
    return workflow


def get_workflow(db: Session, workflow_id: str, partner_id: int | None) -> Workflow:
    workflow = (db.query(Workflow)
                .filter(Workflow.id == workflow_id, partner_filter(Workflow.partner_id, partner_id))
                .first())
    if workflow is None:
        raise HTTPException(status_code=404, detail=f"Workflow '{workflow_id}' not found.")
    return workflow


def get_run(db: Session, run_id: str, partner_id: int | None) -> WorkflowRun:
    run = db.get(WorkflowRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
    get_workflow(db, run.workflow_id, partner_id)  # 404 for another partner's run
    return run


def last_run(db: Session, workflow_id: str) -> WorkflowRun | None:
    return (db.query(WorkflowRun).filter(WorkflowRun.workflow_id == workflow_id)
            .order_by(WorkflowRun.created_at.desc()).first())


def current_merge_dataset_id(db: Session, workflow_id: str) -> str | None:
    """The dataset the latest successful merge wrote (what the dashboard should show)."""
    for run in (db.query(WorkflowRun).filter(WorkflowRun.workflow_id == workflow_id)
                .order_by(WorkflowRun.created_at.desc()).limit(50)):
        merged = (run.state or {}).get("merge_dataset_id")
        if merged:
            return merged
    return None
