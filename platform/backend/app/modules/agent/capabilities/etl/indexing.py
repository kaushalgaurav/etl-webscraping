"""Index each finished refresh for the assistant: what the run said, and the survey's columns.

Registered as a workflow-runner listener. `runs`: one document per run.
`columns`: one per measure column of the survey's merged data, rebuilt every
run (the merged columns change when sources do).
"""
import re

import pandas as pd
from sqlalchemy.orm import Session

from app.models import AgentDocument, Dataset, Workflow, WorkflowRun
from app.modules.agent.rag.indexer import hmis_labels
from app.modules.agent.rag.store import Doc, get_store
from app.modules.merging import survey, web_join
from app.modules.merging.schema import DASHBOARD_TABLE
from app.modules.workflows.etl import TYPE_NAME
from app.modules.workflows.etl.report import _finding_text, summary_text

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December")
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


def column_text(column: str, labels: dict[str, dict], web_labels: dict[str, str] | None = None) -> str:
    base, source = _base(column)
    if web_labels and column in web_labels:  # the Website table's own figure name
        return f"{web_labels[column]} (website)"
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
    day = (run.finished_at or run.created_at).date()
    when = day.isoformat()
    # The month in words too, so "the March refresh" finds it.
    text = f"Refresh run {run.id} on {when} ({MONTHS[day.month - 1]} {day.year}): {run.status}. " + (
        summary_text(summary) if summary else (run.error or "")) + " " + " ".join(findings)
    store.upsert(db, [Doc("runs", run.id, text.strip(), {"status": run.status, "date": when},
                          workflow.partner_id, workflow.survey_id)])
    index_columns(db, workflow.partner_id, workflow.survey_id)


def _latest_merge(db: Session, survey_id: int) -> str | None:
    row = (db.query(Dataset.id).filter(Dataset.table_name == DASHBOARD_TABLE,
                                       Dataset.survey_id == survey_id)
           .order_by(Dataset.created_at.desc()).first())
    return row[0] if row else None


def _column_rows(db: Session, partner_id: int | None, survey_id: int) -> list[AgentDocument]:
    q = db.query(AgentDocument).filter(AgentDocument.collection == "columns",
                                       AgentDocument.survey_id == survey_id)
    q = q.filter(AgentDocument.partner_id.is_(None) if partner_id is None
                 else AgentDocument.partner_id == partner_id)
    return q.order_by(AgentDocument.doc_key).all()


def index_columns(db: Session, partner_id: int | None, survey_id: int) -> None:
    """Rebuild the survey's `columns` documents from its merged data, stamped with the
    merge they describe. Nothing to index (no merged rows yet) leaves them as they are."""
    try:
        df = survey.load_dashboard(db, survey_id)
    except survey.SurveyMergeError:
        return
    merge = _latest_merge(db, survey_id)
    labels, web_labels = hmis_labels(), web_join.column_labels(db, survey_id, df.columns)
    docs = [Doc("columns", c, column_text(c, labels, web_labels),
                {"source": _base(c)[1], "merge": merge}, partner_id, survey_id)
            for c in measure_columns(df)]
    store = get_store(db)
    store.delete(db, "columns", partner_id=partner_id, survey_id=survey_id)
    store.upsert(db, docs)


def ensure_columns(db: Session, partner_id: int | None, survey_id: int | None) -> None:
    """Index the survey's columns when they describe an older merge or none at all.

    A refresh run indexes them itself; a survey merged by hand from the Merge page
    has no run, so the assistant's tools call this before reading the index."""
    if survey_id is None:
        return
    merge = _latest_merge(db, survey_id)
    if merge is None:
        return
    rows = _column_rows(db, partner_id, survey_id)
    if rows and all((r.meta or {}).get("merge") == merge for r in rows):
        return
    index_columns(db, partner_id, survey_id)


def column_list(db: Session, partner_id: int | None, survey_id: int) -> list[dict]:
    """Every indexed column of the survey: its name in the data, readable name, source."""
    ensure_columns(db, partner_id, survey_id)
    return [{"column": r.doc_key, "name": r.text, "source": (r.meta or {}).get("source")}
            for r in _column_rows(db, partner_id, survey_id)]
