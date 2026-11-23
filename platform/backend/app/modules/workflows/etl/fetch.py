"""Fetch one source of a refresh, under its refresh policy.

Census, CSV and API sources go through the same `run_fetch` the portal's
fetch button uses. HMIS and Website sources have their own refresh paths
(per-year replace; re-scan and re-import). Never raises: a failed source is
an outcome, so one broken site doesn't stop the others.
"""
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy.orm import Session

from app.modules.ingestion import service as ingestion_service
from app.modules.workflows.etl.config import FetchSource, WebSource, connector_for


@dataclass
class SourceOutcome:
    key: str
    status: Literal["fetched", "skipped", "failed", "needs_review"]
    connector: str | None = None  # census | hmis | web | None
    rows: int = 0
    dataset_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None


def is_due(source: FetchSource | WebSource, source_state: dict) -> bool:
    """`once` sources are due until they have been fetched; the rest every run."""
    if source.refresh == "once":
        return (source_state.get(source.key) or {}).get("last_status") != "fetched"
    return True


def _failed_chunks_message(failed: list) -> str:
    names = [str(c.get("chunk") or c.get("path") or c.get("name") or c) if isinstance(c, dict)
             else str(c) for c in failed]
    shown = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
    return f"{len(names)} part(s) failed to fetch: {shown}"


def fetch_source(db: Session, survey_id: int, source: FetchSource | WebSource,
                 progress: Callable[[str], None]) -> SourceOutcome:
    try:
        if isinstance(source, WebSource):
            from app.modules.workflows.etl import web_refresh
            return web_refresh.refresh_web_source(db, survey_id, source, progress)
        connector = connector_for(source.request)
        if connector == "hmis":
            # Every HMIS source, `once` included: a plain run_fetch on the
            # HMIS root clears the survey first and crawls the whole tree.
            from app.modules.workflows.etl import hmis_refresh
            return hmis_refresh.refresh_recent_years(db, survey_id, source, progress)
        dataset, summary = ingestion_service.run_fetch(db, dict(source.request), progress)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        return SourceOutcome(key=source.key, status="failed",
                             connector="web" if isinstance(source, WebSource)
                             else connector_for(source.request),
                             error=str(exc) or type(exc).__name__)
    summary = summary or {}
    if getattr(dataset, "error", None):
        return SourceOutcome(key=source.key, status="failed", connector=connector,
                             dataset_ids=[dataset.id], error=dataset.error)
    if summary.get("failed_chunks"):
        return SourceOutcome(key=source.key, status="failed", connector=connector,
                             dataset_ids=[dataset.id],
                             error=_failed_chunks_message(summary["failed_chunks"]))
    return SourceOutcome(key=source.key, status="fetched", connector=connector,
                         rows=int(dataset.row_count or 0), dataset_ids=[dataset.id])
