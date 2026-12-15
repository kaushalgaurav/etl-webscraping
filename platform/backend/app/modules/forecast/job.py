"""Job `dashboard_forecast`: estimates for a survey's dashboard figures after every merge.

Runs on its own single worker (jobs/service._forecast_executor). Never fails a merge, a
view or a report: a missing forecast environment ends the run `unavailable`, a crash
`failed`, a time-out `partial` (the rows that came back are kept).
"""
from __future__ import annotations

import time

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.log import get_logger
from app.models import Job
from app.modules.dashboard import config, context
from app.modules.dashboard_report.summary import SummaryError
from app.modules.forecast import estimate, runner, series as series_mod, store

JOB_TYPE = "dashboard_forecast"
log = get_logger(__name__)


def enqueue(db: Session, survey_id: int | None) -> None:
    """Queue a run after a merge. No-op when off; skipped when one is already queued; never raises."""
    if not survey_id or not settings.forecast_enabled:
        return
    try:
        from app.modules.jobs import service as jobs
        queued = db.query(Job).filter(Job.job_type == JOB_TYPE, Job.status == "queued").all()
        if any(((j.result or {}).get("request") or {}).get("survey_id") == survey_id for j in queued):
            return
        jobs.enqueue(db, JOB_TYPE, payload={"survey_id": survey_id})
    except Exception:  # noqa: BLE001 - estimates never break the caller
        db.rollback()
        log.exception("dashboard_forecast not queued for survey %s", survey_id)


def start(db: Session, survey_id: int) -> dict:
    """POST /dashboards/{id}/forecast. Raises SummaryError when nothing is merged."""
    from app.modules.jobs import service as jobs
    context.get_context(db, survey_id)
    return {"job_id": jobs.enqueue(db, JOB_TYPE, payload={"survey_id": survey_id}).id}


def summary(db: Session, survey_id: int) -> dict:
    run = store.current(db, survey_id)
    if run is None:
        last = store.latest(db, survey_id)       # e.g. unavailable: say so instead of "none"
        if last is not None:
            return {"status": last.status, "merged_dataset_id": last.merged_dataset_id, "up_to_date": False,
                    "counts": last.counts, "finished_at": last.finished_at, "error": last.error}
        return {"status": "none", "merged_dataset_id": None, "up_to_date": False,
                "counts": None, "finished_at": None, "error": None}
    return {"status": run.status, "merged_dataset_id": run.merged_dataset_id,
            "up_to_date": run.merged_dataset_id == context.latest_merge(db, survey_id),
            "counts": run.counts, "finished_at": run.finished_at, "error": run.error}


def _chunks(figures, series: list[series_mod.Series]) -> list[list[series_mod.Series]]:
    """Named figures first, then the rest; per figure: India + states, then districts."""
    order = sorted(range(len(figures)), key=lambda i: (not figures[i].named, i))
    chunks = []
    for i in order:
        mine = [s for s in series if s.figure_id == figures[i].id]
        for districts in (False, True):
            part = [s for s in mine if s.place_key.startswith("d:") == districts]
            if part:
                chunks.append(part)
    return chunks


def run(db: Session, survey_id: int, job_id: str | None = None,
        budget_seconds: float | None = None) -> dict:
    started = time.monotonic()
    merged = context.latest_merge(db, survey_id)     # read before loading: a merge landing meanwhile reads as stale
    try:
        ctx = context.get_context(db, survey_id)
    except SummaryError:
        return {"status": "skipped"}
    row = store.start_run(db, survey_id, merged, job_id, settings.forecast_model)
    log.info("forecast survey %s: started (merge %s, model %s)", survey_id, merged, settings.forecast_model)
    counts = {"series": 0, "estimated": 0, "irregular": 0, "too_few": 0, "break": 0, "outdated": 0}

    def end(status: str, error: str | None = None) -> dict:
        seconds = round(time.monotonic() - started, 1)
        store.finish(db, row, status, counts, seconds, error)
        (log.info if status in ("succeeded", "partial") else log.warning)(
            "forecast survey %s: %s in %ss — %s%s", survey_id, status, seconds, counts,
            f" — {error}" if error else "")
        return {"run_id": row.id, "status": status, "counts": counts, "seconds": seconds}

    try:
        runner.check_available()
        keys = config.key_maps(db, survey_id, ctx.figures)[0]
        built, refusals = series_mod.build(ctx, ctx.figures)
        counts["series"] = len(built)
        for r in refusals:
            counts[r.reason] += 1
        chunks = _chunks(ctx.figures, built)
        log.info("forecast survey %s: %s series to estimate in %s chunks; %s refused (%s too short, %s recording break, "
                 "%s data too old); built in %.1fs", survey_id, len(built), len(chunks), len(refusals),
                 counts["too_few"], counts["break"], counts["outdated"], time.monotonic() - started)
        if not chunks:
            log.info("forecast survey %s: nothing to estimate (needs %s yearly points or %s quarters)",
                     survey_id, series_mod.MIN_YEARS, series_mod.MIN_QUARTERS)
        results, timed_out = (runner.run(chunks, budget_seconds or settings.forecast_timeout_seconds)
                              if chunks else ({}, False))
        rows = []
        for s in built:
            quantiles = results.get((s.figure_id, s.place_key))
            if quantiles is None:
                continue
            estimates = estimate.finish(s, quantiles)
            counts["irregular" if estimates[0].status == "irregular" else "estimated"] += 1
            rows += estimate.rows(s, estimates, keys[s.figure_id][:255])
        if timed_out and not rows:
            return end("failed", "The time budget ran out before any estimate was made.")
        note = None
        if timed_out:
            made = counts["estimated"] + counts["irregular"]
            before = store.current(db, survey_id)
            had = ((before.counts or {}).get("estimated", 0) + (before.counts or {}).get("irregular", 0)) if before else 0
            if before is not None and before.merged_dataset_id == merged and had >= made:
                return end("failed", f"Time budget reached with {made} estimates, fewer than the previous run's "
                                     f"{had}; the previous run was kept.")
            note = f"Time budget reached: {made} of {counts['series']} series estimated."
        for r in refusals:
            rows += estimate.rows(r, None, keys[r.figure_id][:255])
        store.save(db, row, rows)
        return end("partial" if timed_out else "succeeded", note)
    except runner.ForecastUnavailable as exc:
        db.rollback()
        return end("unavailable", str(exc))
    except Exception as exc:  # noqa: BLE001 - recorded, never raised
        db.rollback()
        log.exception("forecast survey %s: failed", survey_id)
        return end("failed", str(exc)[:2000])
