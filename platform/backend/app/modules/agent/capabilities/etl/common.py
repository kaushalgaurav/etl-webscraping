"""Shared lookups for the ETL capability."""
from sqlalchemy.orm import Session

from app.models import Workflow
from app.modules.agent.capability import ToolError
from app.modules.agent.scope import AgentScope
from app.modules.workflows.etl import TYPE_NAME
from app.modules.workflows.scope import partner_filter

NO_WORKFLOW = ("This survey has no automatic refresh yet. I can set one up from its past "
               "fetches (propose_setup_refresh).")


def find_workflow(db: Session, scope: AgentScope) -> Workflow | None:
    return (db.query(Workflow)
            .filter(Workflow.type == TYPE_NAME, Workflow.survey_id == scope.survey_id,
                    partner_filter(Workflow.partner_id, scope.partner_id))
            .first())


def require_workflow(db: Session, scope: AgentScope) -> Workflow:
    workflow = find_workflow(db, scope)
    if workflow is None:
        raise ToolError(NO_WORKFLOW)
    return workflow


def based_on(workflow: Workflow | None) -> dict:
    return {"workflow_id": workflow.id if workflow else None,
            "version": workflow.version if workflow else 0}
