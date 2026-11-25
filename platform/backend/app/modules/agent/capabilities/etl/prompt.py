"""The ETL capability's context block for the system prompt (kept short)."""
from sqlalchemy.orm import Session

from app.models import WorkflowRun
from app.modules.agent.capabilities.etl.common import find_workflow
from app.modules.agent.scope import AgentScope

NOTES = ("HMIS values are cumulative within a financial year; compare the same period across "
         "years. Census is 2011.")


def context(db: Session, scope: AgentScope) -> str:
    wf = find_workflow(db, scope)
    if wf is None:
        return (f"Survey {scope.survey_id}: no automatic refresh is set up yet "
                f"(propose_setup_refresh can create one from its past fetches).\n{NOTES}")
    lines = [f"Survey {scope.survey_id}: automatic refresh '{wf.name}', "
             f"{wf.schedule.get('kind', 'manual')} schedule."]
    sources = wf.config.get("sources", [])
    for source in sources[:8]:
        lines.append(f"- source {source['key']}: {source['label']} ({source.get('refresh')})")
    if len(sources) > 8:
        lines.append(f"- and {len(sources) - 8} more source(s)")
    last = (db.query(WorkflowRun).filter(WorkflowRun.workflow_id == wf.id)
            .order_by(WorkflowRun.created_at.desc()).first())
    if last:
        when = (last.finished_at or last.created_at).date().isoformat()
        lines.append(f"Latest run: {when}, {last.status}.")
    lines.append(NOTES)
    return "\n".join(lines[:15])
