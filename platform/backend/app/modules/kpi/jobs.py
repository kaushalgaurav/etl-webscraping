"""The KPIs page's model calls, run as background jobs (a gpt-oss call can take a minute,
longer than the portal's proxy waits): `kpi_prompt` (Ask with a prompt), `kpi_generate`
(Auto-generate) and `kpi_suggest` (Suggest indicators). Each returns what the job's
`result` holds; the endpoints answer 202 and the portal polls GET /jobs/{id}.
"""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.core.config import settings
from app.helpers.dataframe import json_safe_records
from app.llm.client import LlmUnavailable
from app.models import Dataset, KpiRequest
from app.modules.kpi import dynamic, prompt_client, suggestions
from app.modules.kpi.service import execute_proposal
from app.modules.merging import survey, web_join
from app.modules.profiling.service import profile_dataframe

UNAVAILABLE = "The assistant is unavailable right now. Try again in a minute."


class KpiJobError(RuntimeError):
    """Shown as the job's error as it is."""


def merge_dataset(db: Session, survey_id: int) -> Dataset | None:
    """The most recent run that wrote this survey's dashboard_master rows (the lineage)."""
    return (db.query(Dataset)
            .filter(Dataset.table_name == survey.DASHBOARD_TABLE, Dataset.survey_id == survey_id)
            .order_by(Dataset.created_at.desc()).first())


def _dataset(db: Session, survey_id: int) -> Dataset:
    dataset = merge_dataset(db, survey_id)
    if dataset is None:
        raise KpiJobError(f"No merged data for survey {survey_id}. Merge it first.")
    return dataset


def _frame(db: Session, survey_id: int):
    try:
        df = survey.load_dashboard(db, survey_id)
    except survey.SurveyMergeError as exc:
        raise KpiJobError(str(exc)) from exc
    return df.dropna(axis=1, how="all")  # the shared table's columns this survey doesn't fill


def _failed(db: Session, record: KpiRequest, exc: Exception) -> KpiJobError:
    record.error = str(exc)
    db.add(record)
    db.commit()
    if isinstance(exc, LlmUnavailable):
        return KpiJobError(f"{UNAVAILABLE} ({exc})")
    return KpiJobError(f"The assistant's answer could not be used: {exc}")


def run_prompt(db: Session, payload: dict) -> dict:
    """Ask with a prompt: the model picks computations, the backend runs them."""
    survey_id, prompt = int(payload["survey_id"]), payload["prompt"]
    dataset = _dataset(db, survey_id)
    df = _frame(db, survey_id)
    profile = profile_dataframe(df, max_top_values=5)
    sample_rows = json_safe_records(df.head(settings.max_profile_sample_rows))
    record = KpiRequest(dataset_id=dataset.id, survey_id=survey_id, prompt=prompt)
    try:
        proposal = prompt_client.propose_kpis(prompt, profile, sample_rows)
    except (LlmUnavailable, ValueError) as exc:
        raise _failed(db, record, exc) from exc
    # Results go into a JSON column: anything pandas returns (dates, numpy) as plain JSON.
    executed = json.loads(json.dumps(execute_proposal(df, proposal), default=str))
    record.narrative = proposal.get("narrative")
    record.kpi_json = executed
    db.add(record)
    db.commit()
    db.refresh(record)
    return {"id": record.id, "survey_id": survey_id, "dataset_id": record.dataset_id, "prompt": prompt,
            "narrative": record.narrative, "kpis": executed,
            "column_labels": web_join.column_labels(db, survey_id, df.columns)}


def run_generate(db: Session, payload: dict) -> dict:
    """Auto-generate: about ten KPIs, every column checked, every value computed by pandas."""
    survey_id = int(payload["survey_id"])
    max_kpis, focus = int(payload.get("max_kpis") or 10), payload.get("focus")
    dataset = _dataset(db, survey_id)
    df = _frame(db, survey_id)
    record = KpiRequest(dataset_id=dataset.id, survey_id=survey_id,
                        prompt=f"[dynamic KPI generation] max_kpis={max_kpis}"
                               + (f", focus={focus}" if focus else ""))
    try:
        proposal = dynamic.propose(df, max_kpis=max_kpis, focus=focus)
    except (LlmUnavailable, ValueError) as exc:
        raise _failed(db, record, exc) from exc
    result = dynamic.validate_and_compute(df, proposal)
    record.narrative = result.get("dataset_understanding")
    record.kpi_json = result["kpis"]
    db.add(record)
    db.commit()
    db.refresh(record)
    return {"id": record.id, "survey_id": survey_id,
            "rows_analysed": int(df.shape[0]), "columns_analysed": int(df.shape[1]),
            **result, "column_labels": web_join.column_labels(db, survey_id, df.columns)}


def run_suggest(db: Session, payload: dict, job_id: str | None = None, progress=lambda m: None) -> dict:
    try:
        return suggestions.run(db, int(payload["survey_id"]), job_id=job_id, progress=progress)
    except LlmUnavailable as exc:
        raise KpiJobError(f"{UNAVAILABLE} ({exc})") from exc
    except ValueError as exc:   # bad JSON twice, or too few figures
        raise KpiJobError(str(exc)) from exc
