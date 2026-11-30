"""Workflow endpoints: scheduled refreshes, their runs, history and notifications.

  POST /workflows/etl_refresh/adopt     Draft a refresh setup from a survey's past fetches
  POST /workflows                       Save a workflow (201; 409 if the survey has one)
  GET  /workflows                       List (survey_id, type filters)
  GET  /workflows/{id}                  One, with its last run and current merge dataset
  PUT  /workflows/{id}                  Change setup / schedule / enabled / name
  GET  /workflows/{id}/sources/available   Sources the survey fetched that the refresh doesn't
  POST /workflows/{id}/sources          Add one of those
  DELETE /workflows/{id}/sources/{key}  Stop refreshing a source (its data is kept)
  POST /workflows/{id}/run              Run now: 202 + run id; 409 while a run is going
  GET  /workflows/{id}/runs             Runs, newest first
  GET  /workflows/runs/{run_id}         One run with its steps and summary
  GET  /workflows/runs/{run_id}/report.pdf   The run's PDF report
  GET  /workflows/{id}/snapshots        KPI history (latest run by default)
  GET  /notifications                   Notifications for a user
  POST /notifications/{id}/read         Mark read

Partners are not exposed for now: every request works on Nimbli's rows (the
default partner). The tables keep `partner_id` for white-label later.
"""
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models import Notification, Workflow, WorkflowRun, WorkflowStep
from app.modules.workflows import notifications, runner, service, snapshots
from app.modules.workflows.etl import TYPE_NAME as ETL_TYPE
from app.modules.workflows.etl import sources as etl_sources
from app.modules.workflows.etl.adopt import NothingToAdopt, draft_from_history
from app.modules.workflows.schemas import (NotificationOut, RunDetail, RunOut, StepOut,
                                           WorkflowCreate, WorkflowDetail, WorkflowOut,
                                           WorkflowUpdate)
from app.modules.workflows.scope import partner_filter

router = APIRouter(prefix="/workflows", tags=["workflows"])
notifications_router = APIRouter(prefix="/notifications", tags=["workflows"])

# Every request is Nimbli's for now (white-label comes later). Then the partner
# will come from the caller's login, not from the address.
PARTNER = None  # None = Nimbli, the default partner


@router.post("/etl_refresh/adopt")
def adopt(survey_id: int, db: Session = Depends(get_db)):
    """A refresh setup drafted from what was already fetched into the survey. Not saved."""
    try:
        config, source_state = draft_from_history(db, survey_id)
    except NothingToAdopt as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=service._validation_message(exc))
    return {"draft": {"type": ETL_TYPE, "survey_id": survey_id, "name": f"Survey {survey_id}",
                      "config": config.model_dump(mode="json"),
                      "schedule": {"kind": "daily", "time": None, "weekday": None}},
            "source_state": source_state}


@router.post("", response_model=WorkflowOut, status_code=201)
def create(body: WorkflowCreate,
           db: Session = Depends(get_db)):
    try:
        return service.create_workflow(
            db, type=body.type, partner_id=PARTNER, survey_id=body.survey_id, name=body.name,
            config=body.config, schedule=body.schedule.model_dump(), enabled=body.enabled,
            source_state=body.source_state)
    except service.WorkflowExists as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("", response_model=list[WorkflowOut])
def list_workflows(survey_id: int | None = None, type: str | None = None, db: Session = Depends(get_db)):
    q = db.query(Workflow).filter(partner_filter(Workflow.partner_id, PARTNER))
    if survey_id is not None:
        q = q.filter(Workflow.survey_id == survey_id)
    if type is not None:
        q = q.filter(Workflow.type == type)
    return q.order_by(Workflow.created_at.desc()).all()


@router.get("/runs/{run_id}", response_model=RunDetail)
def get_run(run_id: str, db: Session = Depends(get_db)):
    run = service.get_run(db, run_id, PARTNER)
    steps = (db.query(WorkflowStep).filter(WorkflowStep.run_id == run.id)
             .order_by(WorkflowStep.position).all())
    return RunDetail(**RunOut.model_validate(run).model_dump(),
                     steps=[StepOut.model_validate(s) for s in steps])


@router.get("/runs/{run_id}/report.pdf")
def get_report(run_id: str, db: Session = Depends(get_db)):
    run = service.get_run(db, run_id, PARTNER)
    if not run.report_path or not Path(run.report_path).is_file():
        raise HTTPException(status_code=404, detail="This run has no report.")
    return FileResponse(run.report_path, media_type="application/pdf",
                        filename=Path(run.report_path).name)


@router.get("/{workflow_id}", response_model=WorkflowDetail)
def get_workflow(workflow_id: str,
                 db: Session = Depends(get_db)):
    workflow = service.get_workflow(db, workflow_id, PARTNER)
    last = service.last_run(db, workflow.id)
    return WorkflowDetail(**WorkflowOut.model_validate(workflow).model_dump(),
                          last_run=RunOut.model_validate(last) if last else None,
                          current_merge_dataset_id=service.current_merge_dataset_id(db, workflow.id))


@router.put("/{workflow_id}", response_model=WorkflowOut)
def update(workflow_id: str, body: WorkflowUpdate,
           db: Session = Depends(get_db)):
    workflow = service.get_workflow(db, workflow_id, PARTNER)
    return service.update_workflow(
        db, workflow, config=body.config,
        schedule=body.schedule.model_dump() if body.schedule else None,
        enabled=body.enabled, name=body.name)


class SourceAdd(BaseModel):
    key: str = Field(description="A key from GET /workflows/{id}/sources/available.")
    refresh: Literal["once", "every_run", "recent_years"] | None = Field(
        default=None, description="How often it is fetched; omit for the suggested one.")
    recent_years: int | None = Field(default=None, ge=1, le=5,
                                     description="HMIS: how many of the latest years to re-pull.")


@router.get("/{workflow_id}/sources/available")
def available_sources(workflow_id: str,
                      db: Session = Depends(get_db)):
    """What the survey already fetched or saved that this refresh doesn't fetch yet."""
    workflow = service.get_workflow(db, workflow_id, PARTNER)
    return {"available": etl_sources.available(db, workflow)}


@router.post("/{workflow_id}/sources", response_model=WorkflowOut)
def add_source(workflow_id: str, body: SourceAdd,
               db: Session = Depends(get_db)):
    """Add one of the available sources; it is fetched from the next run on."""
    workflow = service.get_workflow(db, workflow_id, PARTNER)
    return etl_sources.add(db, workflow, body.key, body.refresh, body.recent_years)


@router.delete("/{workflow_id}/sources/{key}", response_model=WorkflowOut)
def remove_source(workflow_id: str, key: str,
                  db: Session = Depends(get_db)):
    """Stop refreshing a source. The data it already brought in is kept."""
    workflow = service.get_workflow(db, workflow_id, PARTNER)
    return etl_sources.remove(db, workflow, key)


@router.post("/{workflow_id}/run", status_code=202)
def run_now(workflow_id: str, db: Session = Depends(get_db)):
    workflow = service.get_workflow(db, workflow_id, PARTNER)
    try:
        run = runner.start_run(db, workflow.id, "manual")
    except runner.RunInProgress as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"run_id": run.id, "status": run.status}


@router.get("/{workflow_id}/runs", response_model=list[RunOut])
def list_runs(workflow_id: str, limit: int = Query(default=20, ge=1, le=200), db: Session = Depends(get_db)):
    workflow = service.get_workflow(db, workflow_id, PARTNER)
    return (db.query(WorkflowRun).filter(WorkflowRun.workflow_id == workflow.id)
            .order_by(WorkflowRun.created_at.desc()).limit(limit).all())


@router.get("/{workflow_id}/snapshots")
def get_snapshots(workflow_id: str, metric_key: str | None = None, group_level: str | None = None,
                  group_key: str | None = None, period: str | None = None,
                  run_id: str | None = None,
                  db: Session = Depends(get_db)):
    workflow = service.get_workflow(db, workflow_id, PARTNER)
    return snapshots.query(db, workflow.id, metric_key=metric_key, group_level=group_level,
                           group_key=group_key, period=period, run_id=run_id)


@notifications_router.get("", response_model=list[NotificationOut])
def list_notifications(user_id: str | None = None, unread_only: bool = False, db: Session = Depends(get_db)):
    return notifications.list_for(db, PARTNER, user_id, unread_only=unread_only)


@notifications_router.post("/{notification_id}/read", status_code=204)
def read_notification(notification_id: str,
                      db: Session = Depends(get_db)):
    note = (db.query(Notification)
            .filter(Notification.id == notification_id,
                    partner_filter(Notification.partner_id, PARTNER)).first())
    if note is None:
        raise HTTPException(status_code=404, detail="Notification not found.")
    notifications.mark_read(db, note.id)
    return Response(status_code=204)
