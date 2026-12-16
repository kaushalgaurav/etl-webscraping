"""HMIS: re-pull the most recent financial years, replacing one year at a time.

The current year's HMIS report keeps filling in (cumulative up to June, then
September, December, March), and the portal's incremental crawl skips any
year it has already ingested, so without this the dashboard would show the
first quarter forever.

Each year's new data lands first; the year's old rows are deleted only once
the new pull succeeded. A failed year keeps its old rows, so a site outage
never leaves the dashboard with less than it had.
"""
import base64
from collections.abc import Callable
from urllib.parse import parse_qs, urlparse

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from app.models import Dataset, Job, utcnow
from app.modules.hmis_warehouse import schema as hmis_schema
from app.modules.ingestion import service as ingestion_service
from app.modules.ingestion.connectors import hmis_reports
from app.modules.workflows.etl.config import FetchSource
from app.modules.workflows.etl.fetch import SourceOutcome, _failed_chunks_message

CONNECTOR = "hmis_reports"


def delete_dataset_rows(db: Session, table: str, dataset_ids: list[str]) -> int:
    """Delete the rows of a shared layer table that came from these datasets."""
    if not dataset_ids:
        return 0
    conn = db.connection()
    if not inspect(conn).has_table(table):
        return 0
    quote = conn.dialect.identifier_preparer.quote
    removed = 0
    for dataset_id in dataset_ids:
        removed += conn.execute(
            text(f"DELETE FROM {quote(table)} WHERE {quote(hmis_schema.DATASET_COL)} = :d"),
            {"d": dataset_id}).rowcount or 0
    db.commit()
    return removed


def _ref_parts(ref: str | None) -> tuple[str | None, str | None]:
    """(folder path, file filter) of a dataset's source_ref."""
    if not ref:
        return None, None
    query = parse_qs(urlparse(ref).query)
    try:
        path = base64.b64decode(query["fpath"][0]).decode("utf-8")
    except (KeyError, ValueError):
        return None, None
    return path, (query.get("file") or [None])[0]


def _old_datasets(db: Session, survey_id: int, path: str, file_pattern: str | None) -> list[Dataset]:
    """The survey's earlier HMIS datasets for this folder, or for folders inside it.

    Inside it counts because the year may first have been crawled per period
    folder; this refresh pulls the whole year, so it replaces all of them.
    """
    wanted = (file_pattern or "").lower() or None
    found = []
    for ds in db.query(Dataset).filter(Dataset.connector == CONNECTOR,
                                       Dataset.survey_id == survey_id).all():
        ds_path, ds_file = _ref_parts(ds.source_ref)
        if ds_path is None or ds_file != wanted:
            continue
        if ds_path == path or ds_path.startswith(path.rstrip("/") + "/"):
            found.append(ds)
    return found


def _branch_payload(request: dict, branch: dict, survey_id: int) -> dict:
    payload = {"type": "api", "url": request.get("url") or hmis_reports.BASE,
               "path": branch["path"], "name": branch["name"], "survey_id": survey_id,
               "replace_survey": False}
    for key in ("file_pattern", "max_files_per_chunk"):
        if request.get(key):
            payload[key] = request[key]
    return payload


def refresh_recent_years(db: Session, survey_id: int, source: FetchSource,
                         progress: Callable[[str], None]) -> SourceOutcome:
    request = source.request
    branches = hmis_reports.plan_branches(
        request.get("path") or hmis_reports.ROOT, request.get("batch_by") or "year",
        report_type=request.get("report_type", hmis_reports.DEFAULT_REPORT_TYPE),
        last_years=source.recent_years)
    outcome = SourceOutcome(key=source.key, status="fetched", connector="hmis")
    if not branches:
        outcome.status = "failed"
        outcome.error = "No HMIS year folders found to refresh."
        return outcome
    errors: list[str] = []
    for index, branch in enumerate(branches, 1):
        progress(f"HMIS {index}/{len(branches)}: {branch['label']}")
        old = _old_datasets(db, survey_id, branch["path"], request.get("file_pattern"))
        old_ids = [d.id for d in old]
        before = {d.id for d in db.query(Dataset.id).filter(Dataset.connector == CONNECTOR,
                                                            Dataset.survey_id == survey_id)}
        payload = _branch_payload(request, branch, survey_id)
        dataset, error = None, None
        try:
            dataset, summary = ingestion_service.run_fetch(db, payload, progress)
            if dataset.error:
                error = dataset.error
            elif (summary or {}).get("failed_chunks"):
                error = _failed_chunks_message(summary["failed_chunks"])
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            error = str(exc) or type(exc).__name__

        if error:
            # Drop whatever the failed pull managed to write; keep the old year.
            # Only this branch's datasets: a fetch the admin started in the
            # portal meanwhile (another folder) must be left alone.
            new_ids = [d.id for d in _old_datasets(db, survey_id, branch["path"],
                                                  request.get("file_pattern"))
                       if d.id not in before]
            delete_dataset_rows(db, hmis_schema.RAW, new_ids)
            for ds in db.query(Dataset).filter(Dataset.id.in_(new_ids)).all():
                ds.notes = ((ds.notes or "") + " | rows removed: refresh of this year failed").strip(" |")
            db.commit()
            errors.append(f"{branch['label']}: {error}")
            continue

        delete_dataset_rows(db, hmis_schema.RAW, old_ids)
        for ds in old:
            ds.notes = ((ds.notes or "") + f" | superseded by {dataset.id}").strip(" |")
        # So the portal's own incremental crawl sees this year as ingested.
        db.add(Job(job_type="fetch", status="succeeded", dataset_id=dataset.id, survey_id=survey_id,
                   progress="Refreshed by a scheduled workflow",
                   result={"request": payload, "by_workflow": True}, finished_at=utcnow()))
        db.commit()
        outcome.dataset_ids.append(dataset.id)
        outcome.rows += int(dataset.row_count or 0)

    if errors and not outcome.dataset_ids:
        outcome.status = "failed"
        outcome.error = "; ".join(errors)
    elif errors:
        outcome.warnings = [f"Kept the previous data for {e}" for e in errors]
    return outcome
