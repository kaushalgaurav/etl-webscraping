"""Index each finished refresh for the assistant: what the run said, and the survey's columns.

Registered as a workflow-runner listener. `runs`: one document per run.
`columns`: one per measure column of the survey's merged data, rebuilt every
run (the merged columns change when sources do).
"""
import re

import pandas as pd
from sqlalchemy.orm import Session

from app.models import Workflow, WorkflowRun
from app.modules.agent.rag.indexer import hmis_labels
from app.modules.agent.rag.store import Doc, get_store
from app.modules.merging import survey
from app.modules.workflows.etl import TYPE_NAME
from app.modules.workflows.etl.report import _finding_text, summary_text

IDENTITY = {"unique_id", "year", "survey_id", "level", "area", "state_name", "state_id",
            "district_name", "district_id", "report_year", "period", "metric_year",
            "metric_year_prev", "parent_area", "source_file", "report_type", "sub_district_name",
            "sub_district_id", "town_village_name", "urbrur", "web_state_name",
            "web_district_name", "web_state_id", "web_district_id"}


def _base(column: str) -> tuple[str, str]:
    for suffix, source in (("_census", "census"), ("_hmis", "hmis")):
        if column.endswith(suffix):
            return column[: -len(suffix)], source
    return column, "web" if column.startswith("web_") else "other"


def measure_columns(df: pd.DataFrame) -> list[str]:
    out = []
    for column in df.columns:
        base, _ = _base(str(column))
        if str(column).startswith("_") or base in IDENTITY or column in IDENTITY:
            continue
        if df[column].notna().any():
            out.append(str(column))
    return out


def column_text(column: str, labels: dict[str, dict]) -> str:
    base, source = _base(column)
    previous = base.endswith("_prev")
    variable = base[:-5] if previous else base
    words = re.sub(r"_+", " ", variable).strip()
    text = f"{words} ({source})"
    if source == "hmis" and variable in labels:
        text = f"{labels[variable]['indicator']} | {text}"
    return text + (" — previous year" if previous else "")


def index_run(db: Session, run: WorkflowRun) -> None:
    workflow = db.get(Workflow, run.workflow_id)
    if workflow is None or workflow.type != TYPE_NAME:
        return
    store = get_store(db)
    summary = run.summary or {}
    findings = [t for t in map(_finding_text, summary.get("findings") or []) if t]
    when = (run.finished_at or run.created_at).date().isoformat()
    text = f"Refresh run {run.id} on {when}: {run.status}. " + (
        summary_text(summary) if summary else (run.error or "")) + " " + " ".join(findings)
    store.upsert(db, [Doc("runs", run.id, text.strip(), {"status": run.status, "date": when},
                          workflow.partner_id, workflow.survey_id)])
    try:
        df = survey.load_dashboard(db, workflow.survey_id)
    except survey.SurveyMergeError:
        return
    labels = hmis_labels()
    docs = [Doc("columns", c, column_text(c, labels), {"source": _base(c)[1]},
                workflow.partner_id, workflow.survey_id) for c in measure_columns(df)]
    store.delete(db, "columns", partner_id=workflow.partner_id, survey_id=workflow.survey_id)
    store.upsert(db, docs)
