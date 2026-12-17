"""Workflow endpoints: scheduled refreshes, their runs and history.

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

Partners are not exposed for now: every request works on Nimbli's rows (the
default partner). The tables keep `partner_id` for white-label later.
"""
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from app.core.api_docs import errors, example
from app.db.session import get_db
from app.models import Workflow, WorkflowRun, WorkflowStep
from app.modules.workflows import runner, service, snapshots
from app.modules.workflows.etl import TYPE_NAME as ETL_TYPE
from app.modules.workflows.etl import sources as etl_sources
from app.modules.workflows.etl.adopt import NothingToAdopt, draft_from_history
from app.modules.workflows.etl.validate import validate_against_db
from app.modules.workflows.schemas import (RunDetail, RunOut, StepOut,
                                           WorkflowCreate, WorkflowDetail, WorkflowOut,
                                           WorkflowUpdate)
from app.modules.workflows.scope import partner_filter

router = APIRouter(prefix="/workflows", tags=["workflows"])
_WF404 = errors(e404="No such workflow.")

# Every request is Nimbli's for now (white-label comes later). Then the partner
# will come from the caller's login, not from the address.
PARTNER = None  # None = Nimbli, the default partner


@router.post("/etl_refresh/adopt", summary="Draft a refresh setup from the survey's fetches",
             responses={200: example({
                 "draft": {"type": "etl_refresh", "survey_id": 7, "name": "Survey 7",
                           "config": {"survey_id": 7, "sources": ["…"]},
                           "schedule": {"kind": "daily", "time": None, "weekday": None}},
                 "source_state": {"census": {"last_fetched_at": "…", "last_status": "succeeded"}}}),
                        **errors(e404="The survey has nothing fetched yet: offer an empty setup or "
                                      "tell the user to fetch Census/HMIS/Website data first.",
                                 e422="")})
def adopt(survey_id: int, db: Session = Depends(get_db)):
    """Step 1 of "Set up auto refresh": a setup drafted from what was already fetched into the
    survey. **Not saved.** Show the sources (label + how often) and a schedule picker, then send
    the draft (with the chosen schedule) and `source_state` to `POST /workflows`."""
    try:
        config, source_state = draft_from_history(db, survey_id)
    except NothingToAdopt as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=service._validation_message(exc))
    try:
        validate_against_db(db, config)  # e.g. fewer than two sources, uploaded tables counted
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"draft": {"type": ETL_TYPE, "survey_id": survey_id, "name": f"Survey {survey_id}",
                      "config": config.model_dump(mode="json"),
                      "schedule": {"kind": "daily", "time": None, "weekday": None}},
            "source_state": source_state}


@router.post("", response_model=WorkflowOut, status_code=201, summary="Save the refresh setup",
             responses=errors(e409="The survey already has one.",
                              e422="Setup invalid, e.g. fewer than two sources: show `detail`."))
def create(body: WorkflowCreate,
           db: Session = Depends(get_db)):
    """Schedule `kind`: `daily` | `weekly` | `manual`; `time` `"HH:MM"` **IST** (omit/null → the
    server picks a time between 01:00 and 05:00); `weekday` 0 = Monday … 6 = Sunday (weekly only)."""
    try:
        return service.create_workflow(
            db, type=body.type, partner_id=PARTNER, survey_id=body.survey_id, name=body.name,
            config=body.config, schedule=body.schedule.model_dump(), enabled=body.enabled,
            source_state=body.source_state)
    except service.WorkflowExists as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("", response_model=list[WorkflowOut], summary="The survey's refresh (0 or 1)")
def list_workflows(survey_id: int | None = None, type: str | None = None, db: Session = Depends(get_db)):
    """`?survey_id=…` gives 0 or 1 items: empty → show "Set up auto refresh"; one → open the
    workflow screen for `list[0].id`."""
    q = db.query(Workflow).filter(partner_filter(Workflow.partner_id, PARTNER))
    if survey_id is not None:
        q = q.filter(Workflow.survey_id == survey_id)
    if type is not None:
        q = q.filter(Workflow.type == type)
    return q.order_by(Workflow.created_at.desc()).all()


@router.get("/runs/{run_id}", response_model=RunDetail, summary="One run with its steps",
            responses=errors(e404="No such run."))
def get_run(run_id: str, db: Session = Depends(get_db)):
    """Draw a step list (fetch, clean, merge, kpis, checks, report) with each step's
    status and warnings."""
    run = service.get_run(db, run_id, PARTNER)
    steps = (db.query(WorkflowStep).filter(WorkflowStep.run_id == run.id)
             .order_by(WorkflowStep.position).all())
    return RunDetail(**RunOut.model_validate(run).model_dump(),
                     steps=[StepOut.model_validate(s) for s in steps])


@router.get("/runs/{run_id}/report.pdf", summary="The run's PDF report",
            responses={200: {"description": "The PDF.", "content": {"application/pdf": {}}},
                       **errors(e404="No such run, or this run has no report.")})
def get_report(run_id: str, db: Session = Depends(get_db)):
    """Link to it when the run's `report_path` is not null."""
    run = service.get_run(db, run_id, PARTNER)
    if not run.report_path or not Path(run.report_path).is_file():
        raise HTTPException(status_code=404, detail="This run has no report.")
    return FileResponse(run.report_path, media_type="application/pdf",
                        filename=Path(run.report_path).name)


@router.get("/{workflow_id}", response_model=WorkflowDetail, summary="The workflow screen",
            responses=_WF404)
def get_workflow(workflow_id: str,
                 db: Session = Depends(get_db)):
    """Show the name, enabled badge, schedule text and `next_run_at`, then one Sources row per
    `config.sources[]` (label, what it covers, how often, last fetched from
    `source_state[key]`)."""
    workflow = service.get_workflow(db, workflow_id, PARTNER)
    last = service.last_run(db, workflow.id)
    return WorkflowDetail(**WorkflowOut.model_validate(workflow).model_dump(),
                          last_run=RunOut.model_validate(last) if last else None,
                          current_merge_dataset_id=service.current_merge_dataset_id(db, workflow.id))


@router.put("/{workflow_id}", response_model=WorkflowOut, summary="Enable/disable, schedule, rename",
            responses={**_WF404, **errors(e422="")})
def update(workflow_id: str, body: WorkflowUpdate,
           db: Session = Depends(get_db)):
    """Send only what changes: `{"enabled": false}`, `{"schedule": {…}}` or `{"name": "…"}`."""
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


@router.get("/{workflow_id}/sources/available", summary="New in this survey",
            responses={200: example({"available": [{
                "key": "…", "label": "example.gov.in", "tables": ["Table A"], "address": "https://…",
                "adds_to": None, "refresh": "every_run", "recent_years": None,
                "options": [{"refresh": "every_run", "label": "Every run"},
                            {"refresh": "once", "label": "Only once"}],
                "last_fetched_at": "…"}]}), **_WF404})
def available_sources(workflow_id: str,
                      db: Session = Depends(get_db)):
    """What the survey already fetched or saved that this refresh doesn't fetch yet (the
    "New in this survey" box). The next run adds them by itself; **Add now** =
    `POST /workflows/{id}/sources`. `adds_to` set = a new table on a page the refresh already
    reads: show "new figures for <label>", no picker. `options` = the allowed `refresh` choices."""
    workflow = service.get_workflow(db, workflow_id, PARTNER)
    return {"available": etl_sources.available(db, workflow)}


@router.post("/{workflow_id}/sources", response_model=WorkflowOut, summary="Add a source now",
             responses={**_WF404, **errors(e422="Not an allowed refresh choice for this source.")})
def add_source(workflow_id: str, body: SourceAdd,
               db: Session = Depends(get_db)):
    """Add one of the available sources; it is fetched from the next run on. Omit `refresh` for
    the suggested one; `recent_years` 1–5 for HMIS."""
    workflow = service.get_workflow(db, workflow_id, PARTNER)
    return etl_sources.add(db, workflow, body.key, body.refresh, body.recent_years)


@router.delete("/{workflow_id}/sources/{key}", response_model=WorkflowOut, summary="Remove a source",
               responses={**_WF404, **errors(e422="Fewer than two sources would remain.")})
def remove_source(workflow_id: str, key: str,
                  db: Session = Depends(get_db)):
    """Stop refreshing a source (URL-encode the key). The data it already brought in is kept,
    and later runs won't add it back."""
    workflow = service.get_workflow(db, workflow_id, PARTNER)
    return etl_sources.remove(db, workflow, key)


@router.post("/{workflow_id}/run", status_code=202, summary="Run now",
             responses={202: example({"run_id": "…", "status": "queued"}, "Run started."),
                        **_WF404, **errors(e409="A run is already going.")})
def run_now(workflow_id: str, db: Session = Depends(get_db)):
    """Returns the run id; poll `GET /workflows/runs/{run_id}` every 2–4 s while `running`."""
    workflow = service.get_workflow(db, workflow_id, PARTNER)
    try:
        run = runner.start_run(db, workflow.id, "manual")
    except runner.RunInProgress as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"run_id": run.id, "status": run.status}


@router.get("/{workflow_id}/runs", response_model=list[RunOut], summary="Runs, newest first",
            responses=_WF404)
def list_runs(workflow_id: str, limit: int = Query(default=20, ge=1, le=200), db: Session = Depends(get_db)):
    workflow = service.get_workflow(db, workflow_id, PARTNER)
    return (db.query(WorkflowRun).filter(WorkflowRun.workflow_id == workflow.id)
            .order_by(WorkflowRun.created_at.desc()).limit(limit).all())


@router.get("/{workflow_id}/snapshots", summary="KPI history",
            responses={200: example([{
                "metric_key": "KPI-01", "metric_name": "…", "group_level": "india", "group_key": "india",
                "group_label": "India", "period": "2025-2026", "value": 1234.0, "unit": "…",
                "source": "hmis", "run_id": "…"}]), **_WF404})
def get_snapshots(workflow_id: str,
                  metric_key: str | None = Query(default=None, examples=["KPI-01"]),
                  group_level: str | None = Query(default=None, description="e.g. india, state, district."),
                  group_key: str | None = None, period: str | None = None,
                  run_id: str | None = Query(default=None, description="Default: the latest run."),
                  db: Session = Depends(get_db)):
    """Values are per period; never add them across periods."""
    workflow = service.get_workflow(db, workflow_id, PARTNER)
    return snapshots.query(db, workflow.id, metric_key=metric_key, group_level=group_level,
                           group_key=group_key, period=period, run_id=run_id)
