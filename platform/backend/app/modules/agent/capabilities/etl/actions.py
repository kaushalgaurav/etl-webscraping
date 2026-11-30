"""What approving an ETL proposal does. Each first checks the setup hasn't changed."""
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import AgentAction, Workflow
from app.modules.agent.actions import StaleAction
from app.modules.agent.capabilities.etl.common import find_workflow
from app.modules.agent.capability import ToolError
from app.modules.agent.scope import AgentScope
from app.modules.workflows import runner, service
from app.modules.workflows.etl import TYPE_NAME
from app.modules.workflows.etl.adopt import NothingToAdopt, draft_from_history

STALE = "The refresh setup changed since this was proposed; ask again."


def _current(db: Session, scope: AgentScope, action: AgentAction) -> Workflow:
    based = action.based_on or {}
    workflow = find_workflow(db, scope)
    if (workflow is None or workflow.id != based.get("workflow_id")
            or workflow.version != based.get("version")):
        raise StaleAction(STALE)
    return workflow


def _update(db: Session, workflow: Workflow, **changes) -> Workflow:
    try:
        return service.update_workflow(db, workflow, **changes)
    except HTTPException as exc:
        db.rollback()
        raise ToolError(str(exc.detail))


def setup_refresh(db: Session, scope: AgentScope, action: AgentAction) -> dict:
    if find_workflow(db, scope) is not None:
        raise StaleAction("This survey already has an automatic refresh.")
    try:
        if "config" in action.payload:  # exactly what was previewed
            config, source_state = action.payload["config"], action.payload.get("source_state")
        else:  # proposals made before the setup was stored with them
            draft, source_state = draft_from_history(db, scope.survey_id)
            config = draft.model_dump(mode="json")
        workflow = service.create_workflow(
            db, type=TYPE_NAME, partner_id=scope.partner_id, survey_id=scope.survey_id,
            name=f"Survey {scope.survey_id}", config=config,
            schedule=action.payload.get("schedule") or {"kind": "daily"},
            source_state=source_state)
    except (NothingToAdopt, service.WorkflowExists) as exc:
        raise ToolError(str(exc))
    except HTTPException as exc:
        raise ToolError(str(exc.detail))
    return {"workflow_id": workflow.id, "next_run_at":
            workflow.next_run_at.isoformat() if workflow.next_run_at else None}


def add_source(db: Session, scope: AgentScope, action: AgentAction) -> dict:
    workflow = _current(db, scope, action)
    config = {**workflow.config,
              "sources": [*workflow.config["sources"], action.payload["source"]]}
    workflow = _update(db, workflow, config=config)
    return {"workflow_id": workflow.id, "version": workflow.version,
            "added": action.payload["source"]["key"]}


def remove_source(db: Session, scope: AgentScope, action: AgentAction) -> dict:
    workflow = _current(db, scope, action)
    key = action.payload["key"]
    config = {**workflow.config,
              "sources": [s for s in workflow.config["sources"] if s["key"] != key]}
    workflow = _update(db, workflow, config=config)
    return {"workflow_id": workflow.id, "version": workflow.version, "removed": key}


def set_schedule(db: Session, scope: AgentScope, action: AgentAction) -> dict:
    workflow = _current(db, scope, action)
    workflow = _update(db, workflow, schedule=action.payload["schedule"])
    return {"workflow_id": workflow.id, "schedule": workflow.schedule,
            "next_run_at": workflow.next_run_at.isoformat() if workflow.next_run_at else None}


def run_now(db: Session, scope: AgentScope, action: AgentAction) -> dict:
    workflow = _current(db, scope, action)
    try:
        run = runner.start_run(db, workflow.id, "manual")
    except runner.RunInProgress:
        raise ToolError("A refresh is already running.")
    return {"workflow_id": workflow.id, "run_id": run.id}


HANDLERS = {"setup_refresh": setup_refresh, "add_source": add_source,
            "remove_source": remove_source, "set_schedule": set_schedule, "run_now": run_now}
