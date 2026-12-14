"""The ETL capability's context block for the system prompt (kept short)."""
from sqlalchemy.orm import Session

from app.models import WorkflowRun
from app.modules.agent.capabilities.etl.common import find_workflow
from app.modules.agent.capabilities.etl.indexing import column_list
from app.modules.agent.scope import AgentScope

NOTES = ("HMIS values are cumulative within a financial year; compare the same period across "
         "years. Census is 2011.")


def data_line(db: Session, scope: AgentScope) -> str:
    """What the survey's merged data holds, by source, so the model looks there."""
    columns = column_list(db, scope.partner_id, scope.survey_id)
    if not columns:
        return "Merged data: none yet (merge the survey's sources first)."
    counts: dict[str, int] = {}
    for c in columns:
        counts[c["source"] or "other"] = counts.get(c["source"] or "other", 0) + 1
    parts = ", ".join(f"{n} {s}" for s, n in sorted(counts.items()))
    return (f"Merged data: {len(columns)} column(s) ({parts}); list_columns names them all. "
            "Website (web_...) and uploaded (upload_...) figures are per district per year. For an analysis of a state, "
            "call list_columns, then aggregate the relevant figures with state=<that state> "
            "(a column marked ready_made is the dashboard's own figure, e.g. Literacy Rate: "
            "always use it rather than dividing raw counts yourself) "
            "(group_by district to compare its districts). For 'worst / where to focus / compare' "
            "questions use a rate figure (kind rate, or a rate_... column) when one exists and say "
            "what it is based on; a raw count mostly shows which place is biggest. For a top or "
            "bottom N, let aggregate rank (order, limit) and list its rows in the order given. "
            "Say the period exactly as the tool gives it.")


def _data(db: Session, scope: AgentScope) -> str:
    """The data part of the instructions: the lookups' hints, or the query rules and tables."""
    from app.modules.agent.capabilities.etl.tools import query_mode
    if not query_mode():
        return data_line(db, scope)
    from app.modules.agent.capabilities.etl import query_prompt
    from app.modules.agent.capabilities.etl.query_tools import get_view
    from app.modules.dashboard_report.summary import SummaryError
    try:
        view = get_view(db, scope.survey_id)
    except SummaryError:
        return f"{query_prompt.RULES}\nMerged data: none yet (merge the survey's sources first)."
    return f"{query_prompt.rules(view)}\n{query_prompt.data_line(view)}"


def context(db: Session, scope: AgentScope) -> str:
    wf = find_workflow(db, scope)
    if wf is None:
        return (f"Survey {scope.survey_id}: no automatic refresh is set up yet "
                f"(propose_setup_refresh can create one from its past fetches).\n"
                f"{_data(db, scope)}\n{NOTES}")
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
    lines = lines[:14]
    lines.append(_data(db, scope))
    lines.append(NOTES)
    return "\n".join(lines)
