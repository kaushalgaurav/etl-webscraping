"""Background job runner.

Ingesting a national dataset takes minutes (the Census pull is ~33 paginated
calls), so endpoints enqueue a Job and return its id immediately rather than
holding an HTTP connection open.

Execution uses a small thread pool — the work is I/O-bound (HTTP + SQLite),
and capping workers also avoids hammering government APIs with parallel
requests. Each job opens its own DB session; request-scoped sessions are gone
by the time a job runs.
"""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.models import Dataset, Job, Source

# 2 workers: enough to overlap a slow fetch with a quick one, low enough to
# stay polite to the source portals.
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="job")
# Report PDFs print one at a time (one headless Chrome) on their own worker, so a long
# report run or a second one waiting never takes a worker from fetches, merges and Searches.
_report_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="report")
# Predictive estimates run the Chronos model for minutes: their own single worker too.
_forecast_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="forecast")
# Sector builds run Chronos too (app/modules/sectors/pipeline.py): the same worker, never two at once.
_OWN_POOL = {"state_reports": _report_executor, "dashboard_forecast": _forecast_executor,
             "sector_build": _forecast_executor}
log = logging.getLogger(__name__)
_lock = threading.Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _update(db: Session, job: Job, **fields) -> None:
    for key, value in fields.items():
        setattr(job, key, value)
    db.add(job)
    db.commit()


def reap_orphaned_jobs(db: Session) -> int:
    """Fail any job left 'running' by a previous process.

    The worker pool lives in-process, so a restart kills its jobs — but their
    rows still say running, and they'd stay that way forever. Called on
    startup so job status reflects reality.
    """
    orphans = db.query(Job).filter(Job.status.in_(("running", "queued"))).all()
    for job in orphans:
        job.status = "failed"
        job.error = "Interrupted: the server restarted while this job was running."
        job.finished_at = _now()
        db.add(job)
    if orphans:
        db.commit()
    return len(orphans)


def _whole_number(value) -> int | None:
    """An int (or digits as text) → int; anything else (None, "x", True) → None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def enqueue(
    db: Session, job_type: str, source_id: str | None = None, payload: dict | None = None,
    survey_id: int | None = None,
) -> Job:
    """Create a queued Job row and hand it to the worker pool.

    `payload` carries request parameters for jobs not tied to a registered
    source (e.g. POST /ingest/fetch). It is echoed into `result.request` so
    the job shows what it was asked to do.

    The job's survey (checked against the caller's note on GET /jobs/{id}) is `survey_id`
    when given, else the payload's `survey_id` when it is a whole number.
    """
    if survey_id is None:
        survey_id = _whole_number((payload or {}).get("survey_id"))
    job = Job(
        job_type=job_type, source_id=source_id, status="queued", survey_id=survey_id,
        result={"request": payload} if payload else None,
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    _OWN_POOL.get(job_type, _executor).submit(_run, job.id, payload)
    return job


def _run(job_id: str, payload: dict | None = None) -> None:
    """Worker entry point. Owns its own session and never raises."""
    db = SessionLocal()
    try:
        job = db.get(Job, job_id)
        if job is None:
            return
        _update(db, job, status="running", started_at=_now())

        try:
            if job.job_type == "source_run":
                _run_source_job(db, job)
            elif job.job_type == "source_run_all":
                _run_all_job(db, job)
            elif job.job_type == "fetch":
                _run_fetch_job(db, job, payload or {})
            elif job.job_type == "merge":
                _run_merge_job(db, job, payload or {})
            elif job.job_type == "merge_clean":
                _run_merge_clean_job(db, job, payload or {})
            elif job.job_type == "hmis_crawl":
                _run_hmis_crawl_job(db, job, payload or {})
            elif job.job_type == "scrape_scan":
                _run_scrape_scan_job(db, job, payload or {})
            elif job.job_type == "scrape_import":
                _run_scrape_import_job(db, job, payload or {})
            elif job.job_type == "upload_read":
                _run_upload_read_job(db, job, payload or {})
            elif job.job_type == "upload_import":
                _run_upload_import_job(db, job, payload or {})
            elif job.job_type == "state_reports":
                _run_state_reports_job(db, job, payload or {})
            elif job.job_type == "dashboard_prepare":
                _run_dashboard_prepare_job(db, job, payload or {})
            elif job.job_type == "dashboard_forecast":
                _run_dashboard_forecast_job(db, job, payload or {})
            elif job.job_type == "sector_build":
                _run_sector_build_job(db, job, payload or {})
            elif job.job_type == "kpi_template_match":
                _run_kpi_template_match_job(db, job, payload or {})
            elif job.job_type in KPI_JOBS:
                _run_kpi_job(db, job, payload or {})
            else:
                raise ValueError(f"Unknown job type '{job.job_type}'")
        except Exception as exc:
            # The failure may have left the session unusable (a failed flush or
            # statement); without a rollback the 'failed' update itself raises and
            # the job stays 'running' for ever.
            db.rollback()
            try:
                job = db.get(Job, job_id)
                _update(db, job, status="failed", error=str(exc)[:4000], finished_at=_now())
            except Exception:  # noqa: BLE001 - never raise from a worker
                db.rollback()
                log.exception("could not record job %s as failed", job_id)
    finally:
        db.close()


def _run_source_job(db: Session, job: Job) -> None:
    # Imported here to avoid a circular import (sources -> jobs -> sources).
    from app.modules.sources import service as sources_service

    source = db.get(Source, job.source_id)
    if source is None:
        raise ValueError(f"Source '{job.source_id}' not found.")

    def progress(message: str) -> None:
        with _lock:
            _update(db, job, progress=message)

    _update(db, job, progress=f"Starting '{source.name}'")
    dataset = sources_service.run_source(db, source, progress_callback=progress)
    _update(
        db, job,
        status="succeeded",
        dataset_id=dataset.id,
        progress=f"Done: {dataset.row_count} rows x {dataset.column_count} columns",
        result={
            "dataset_id": dataset.id,
            "rows": dataset.row_count,
            "columns": dataset.column_count,
        },
        finished_at=_now(),
    )


def _run_all_job(db: Session, job: Job) -> None:
    from app.modules.sources import service as sources_service

    def progress(message: str) -> None:
        with _lock:
            _update(db, job, progress=message)

    summary = sources_service.run_all(db, progress_callback=progress)
    _update(
        db, job,
        status="succeeded",
        result=summary,
        progress=f"{len(summary['succeeded'])} succeeded, {len(summary['failed'])} failed",
        finished_at=_now(),
    )


def _run_hmis_crawl_job(db: Session, job: Job, payload: dict) -> None:
    """Plan an HMIS subtree and enqueue one fetch job per branch.

    Lets a caller pass only the HMIS URL: this job does the discovery, names
    each branch after its own place in the tree, and queues the children. It
    finishes as soon as they are queued — the pool runs them, so one slow
    branch never blocks the rest, and each can be retried on its own.
    """
    from app.crud import dataset as dataset_crud
    from app.modules.hmis_warehouse import schema as hmis_schema
    from app.modules.ingestion.connectors import hmis_reports

    path = payload.get("path") or hmis_reports.ROOT
    batch_by = payload.get("batch_by") or "year"
    # Absent from the payload means "use the default scope" (F.1, latest 2
    # years); an explicit null means "no limit". `payload.get` cannot tell
    # those apart, so the keys are checked for presence.
    report_type = (
        payload["report_type"] if "report_type" in payload
        else hmis_reports.DEFAULT_REPORT_TYPE
    )
    last_years = (
        payload["last_years"] if "last_years" in payload
        else hmis_reports.DEFAULT_LAST_YEARS
    )
    scope = ", ".join(
        filter(None, [
            report_type.split("~", 1)[-1][:40] if report_type else "all report types",
            f"latest {last_years} year(s)" if last_years else "all years",
        ])
    )
    _update(db, job, progress=f"Planning '{path}' by {batch_by} ({scope})")

    branches = hmis_reports.plan_branches(
        path, batch_by, report_type=report_type, last_years=last_years
    )
    if not branches:
        raise ValueError(f"No crawlable branches found under '{path}'.")

    # A branch already ingested is skipped, so a later run picks up only the
    # years that have appeared since. `source_ref` is derived from the branch
    # path, which makes it the stable identity to match on — the dataset name
    # is not, because a caller can override it.
    survey_id = payload.get("survey_id")
    skipped: list[dict] = []
    if not payload.get("refresh"):
        # Completion is judged by the job, not the dataset. A crawl killed
        # mid-run (a restart, a crash) leaves a dataset with rows and no
        # error set — it never reached the code that records one — so
        # trusting the dataset alone would skip a half-ingested year forever.
        # Scoped to this survey: a year ingested under another survey_id is
        # not in this one, so it still has to be fetched.
        done = {
            row[0] for row in db.query(Dataset.source_ref)
            .join(Job, Job.dataset_id == Dataset.id)
            .filter(Dataset.connector == "hmis_reports",
                    Dataset.survey_id == survey_id,
                    Dataset.error.is_(None),
                    Dataset.row_count > 0,
                    Job.status == "succeeded")
            .all()
        }
        fresh = []
        for branch in branches:
            ref = hmis_reports.source_ref(branch["path"], payload.get("file_pattern"))
            if ref in done:
                skipped.append({"name": branch["name"], "path": branch["path"]})
            else:
                fresh.append(branch)
        branches = fresh

    if not branches:
        _update(
            db, job, status="succeeded",
            progress=f"Nothing new — {len(skipped)} branch(es) already ingested",
            result={"request": payload, "branches": 0, "children": [],
                    "skipped": len(skipped), "skipped_branches": skipped},
            finished_at=_now(),
        )
        return

    # A refresh replaces the survey, so it is cleared once here, before any
    # child runs. The children must not clear it themselves: they share the
    # survey_id and run in parallel, so each would delete its siblings' rows.
    # Without refresh the crawl is incremental — new years are added beside
    # the ones already in the survey.
    if payload.get("refresh") and survey_id is not None:
        cleared = dataset_crud.clear_survey(db, hmis_schema.RAW, survey_id)
        if cleared:
            _update(db, job, progress=f"Replacing survey '{survey_id}': removed {cleared:,} row(s)")

    children = []
    for i, branch in enumerate(branches, 1):
        child_payload = {
            "type": "api",
            "url": payload.get("url") or hmis_reports.BASE,
            "path": branch["path"],
            "name": branch["name"],
            "survey_id": survey_id,
            "replace_survey": False,
        }
        # Anything that changes *what* a branch ingests has to reach the child,
        # or the children quietly crawl something other than what was asked for.
        for key in ("file_pattern", "max_files_per_chunk", "refresh"):
            if payload.get(key):
                child_payload[key] = payload[key]
        child = enqueue(db, "fetch", payload=child_payload)
        children.append({"job_id": child.id, "name": branch["name"], "path": branch["path"]})
        _update(db, job, progress=f"Queued {i}/{len(branches)}: {branch['label']}")

    _update(
        db, job,
        status="succeeded",
        progress=f"Queued {len(children)} new branch job(s)"
                 + (f", skipped {len(skipped)} already ingested" if skipped else ""),
        result={"request": payload, "branches": len(children), "children": children,
                "skipped": len(skipped), "skipped_branches": skipped},
        finished_at=_now(),
    )


def _run_fetch_job(db: Session, job: Job, payload: dict) -> None:
    from app.modules.ingestion import service as ingestion_service

    def progress(message: str) -> None:
        with _lock:
            _update(db, job, progress=message)

    dataset, summary = ingestion_service.run_fetch(db, payload, progress_callback=progress)
    failed = summary.get("failed_chunks") or []
    _update(
        db, job,
        status="succeeded",
        dataset_id=dataset.id,
        progress=f"Done: {dataset.row_count} rows x {dataset.column_count} columns"
                 + (f", {len(failed)} chunk(s) failed" if failed else ""),
        result={"request": payload, **summary},
        finished_at=_now(),
    )


def _run_merge_job(db: Session, job: Job, payload: dict) -> None:
    """Merge a survey's sources into dashboard_master.

    A job rather than an inline response: the merge reads whole master layers
    into pandas, which outlives any sensible proxy timeout on real data.
    """
    from app.modules.merging.run import MergeRequestError, run_merge

    def progress(message: str) -> None:
        with _lock:
            _update(db, job, progress=message)

    try:
        dataset, summary = run_merge(db, payload, progress_callback=progress)
    except MergeRequestError as exc:
        # A request that cannot be satisfied — a bad connector, a survey with
        # only one source. Recorded as the job's error rather than raised, so
        # the caller reads the reason instead of a bare failure.
        _update(db, job, status="failed", error=str(exc),
                progress="Nothing merged", result={"request": payload},
                finished_at=_now())
        return

    if dataset is None:  # state-level sources only: dashboard_state was written
        _update(db, job, status="succeeded",
                progress=f"Done: {summary.get('state_rows', 0)} state row(s); no district merge",
                result={"request": payload, **summary}, finished_at=_now())
    else:
        _update(
            db, job, status="succeeded", dataset_id=dataset.id,
            progress=f"Done: {dataset.row_count:,} rows x {dataset.column_count} columns",
            result={"request": payload, **summary}, finished_at=_now(),
        )
    _prepare_dashboard(db, payload.get("survey_id"))


def _prepare_dashboard(db: Session, survey_id) -> None:
    """Queue the dynamic dashboard's preparation after a merge; never fails the merge."""
    from app.modules.dashboard.prepare import enqueue_after_merge
    enqueue_after_merge(db, survey_id)


def _run_dashboard_prepare_job(db: Session, job: Job, payload: dict) -> None:
    """AI meaning suggestions for a survey's dashboard figures (never numbers)."""
    from app.modules.dashboard.prepare import run

    survey_id = payload.get("survey_id")
    _update(db, job, progress="Classifying figures")
    summary = run(db, int(survey_id), job_id=job.id)
    _update(db, job, status="succeeded", result={"request": payload, **summary},
            progress=f"Done: {summary['pending']} figure(s) still neutral", finished_at=_now())


def _run_kpi_template_match_job(db: Session, job: Job, payload: dict) -> None:
    """Match Sambodhi template indicators to the survey's figures (rules, then the assistant)."""
    from app.modules.kpi.template_job import run

    _update(db, job, progress="Matching template indicators")
    summary = run(db, int(payload.get("survey_id")), job_id=job.id)
    _update(db, job, status="succeeded", result={"request": payload, **summary},
            progress=f"Done: {summary['rule'] + summary['assistant']} indicator(s) matched",
            finished_at=_now())


def _run_dashboard_forecast_job(db: Session, job: Job, payload: dict) -> None:
    """Estimates for the next two years of a survey's dashboard figures (Chronos, own environment)."""
    from app.modules.forecast.job import run

    _update(db, job, progress="Estimating the next two years")
    summary = run(db, int(payload["survey_id"]), job_id=job.id)
    status = "failed" if summary["status"] == "failed" else "succeeded"
    _update(db, job, status=status, result={"request": payload, **summary},
            progress=f"Done: {summary['status']}", finished_at=_now())


def _run_sector_build_job(db: Session, job: Job, payload: dict) -> None:
    """One data of a sector reworked from all its files (sector insights). People read its error, so an
    unexpected failure is logged and they get a fixed sentence, never the exception's text."""
    from app.modules.sectors import pipeline

    try:
        result = pipeline.run(db, job, payload["data_id"], lambda m: _update(db, job, progress=m))
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("sector build %s failed", job.id)
        result = {"status": "failed",
                  "error": "The build stopped on an unexpected error; it has been logged for the developers."}
    _update(db, job, status="failed" if result["status"] == "failed" else "succeeded",
            result={"request": payload, **result}, progress=f"Done: {result['status']}", finished_at=_now())


KPI_JOBS = ("kpi_prompt", "kpi_generate", "kpi_suggest")


def _run_kpi_job(db: Session, job: Job, payload: dict) -> None:
    """The KPIs page's model calls (kpi/jobs.py): Ask, Auto-generate, Suggest indicators."""
    from app.modules.kpi import jobs as kpi_jobs

    def progress(message: str) -> None:
        with _lock:
            _update(db, job, progress=message)

    if job.job_type == "kpi_prompt":
        result = kpi_jobs.run_prompt(db, payload)
    elif job.job_type == "kpi_generate":
        result = kpi_jobs.run_generate(db, payload)
    else:
        result = kpi_jobs.run_suggest(db, payload, job_id=job.id, progress=progress)
    _update(db, job, status="succeeded", result={"request": payload, **result},
            progress="Done", finished_at=_now())


def _run_merge_clean_job(db: Session, job: Job, payload: dict) -> None:
    """Re-clean dashboard_master. A job for the same reason the merge is one."""
    from app.modules.merging.run import MergeRequestError, run_clean

    def progress(message: str) -> None:
        with _lock:
            _update(db, job, progress=message)

    try:
        dataset, summary = run_clean(db, payload, progress_callback=progress)
    except MergeRequestError as exc:
        _update(db, job, status="failed", error=str(exc),
                progress="Nothing cleaned", result={"request": payload},
                finished_at=_now())
        return

    _update(
        db, job, status="succeeded", dataset_id=dataset.id,
        progress=f"Done: {dataset.row_count:,} rows x {dataset.column_count} columns",
        result={"request": payload, **summary}, finished_at=_now(),
    )


def _run_scrape_scan_job(db: Session, job: Job, payload: dict) -> None:
    """Website tab Search: read one page and its linked files into a scan."""
    from app.modules.scraping import scan as scan_module

    def progress(message: str) -> None:
        with _lock:
            _update(db, job, progress=message)

    summary = scan_module.run_scan(db, payload["scan_id"], progress)
    counts = summary.get("summary") or {}
    _update(
        db, job, status="succeeded",
        progress=f"Done: {counts.get('tables', 0)} table(s), {counts.get('files', 0)} file(s), "
                 f"{counts.get('blocked', 0)} couldn't be read",
        result={"request": payload, **summary}, finished_at=_now(),
    )


def _run_scrape_import_job(db: Session, job: Job, payload: dict) -> None:
    """Website tab Save: each ticked table becomes a raw + clean dataset."""
    from app.modules.scraping import importer

    def progress(message: str) -> None:
        with _lock:
            _update(db, job, progress=message)

    summary = importer.run_import(db, payload["scan_id"], payload["survey_id"],
                                  payload["items"], progress)
    items = summary["items"]
    _update(
        db, job, status="succeeded",
        dataset_id=items[0]["dataset_id"] if items else None,
        progress=f"Done: saved {len(items)} table(s)",
        result={"request": payload, **summary}, finished_at=_now(),
    )


def _run_upload_read_job(db: Session, job: Job, payload: dict) -> None:
    """File uploads: read an upload's files into findings."""
    from app.modules.uploads import reading

    def progress(message: str) -> None:
        with _lock:
            _update(db, job, progress=message)

    summary = reading.run_read(db, payload["upload_id"], progress)
    counts = summary.get("summary") or {}
    _update(
        db, job, status="succeeded",
        progress=f"Done: {counts.get('tables', 0)} table(s) in {counts.get('files', 0)} file(s), "
                 f"{counts.get('unreadable', 0)} couldn't be read",
        result={"request": payload, **summary}, finished_at=_now(),
    )


def _run_upload_import_job(db: Session, job: Job, payload: dict) -> None:
    """File uploads Save: each ticked table becomes an uploaded table."""
    from app.modules.uploads import saving

    def progress(message: str) -> None:
        with _lock:
            _update(db, job, progress=message)

    summary = saving.run_import(db, payload["upload_id"], payload["survey_id"],
                                payload["items"], progress)
    items = summary["items"]
    _update(
        db, job, status="succeeded",
        dataset_id=items[0]["dataset_id"] if items else None,
        progress=f"Done: saved {len(items)} table(s)",
        result={"request": payload, **summary}, finished_at=_now(),
    )


def shutdown() -> None:
    _executor.shutdown(wait=False, cancel_futures=True)
    _report_executor.shutdown(wait=False, cancel_futures=True)
    _forecast_executor.shutdown(wait=False, cancel_futures=True)


def _run_state_reports_job(db: Session, job: Job, payload: dict) -> None:
    """One PDF per chosen place (Report page)."""
    from app.modules.dashboard_report.reports import run_job

    def update(**fields) -> None:
        if fields.get("status") in ("succeeded", "failed"):
            fields["finished_at"] = _now()
        with _lock:
            _update(db, job, **fields)

    run_job(db, job, payload, update)
