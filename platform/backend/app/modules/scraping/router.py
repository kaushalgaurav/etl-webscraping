"""Website tab endpoints (spec §7: plain pages, files, and JavaScript pages in a browser).

  POST   /scrape/scan                                       Search: 202 + job (scrape_scan)
  GET    /scrape/scans                                      recent searches
  GET    /scrape/scans/{scan_id}                            what was found (the review screen)
  GET    /scrape/scans/{scan_id}/findings/{id}/rows         one table, paged
  GET    /scrape/scans/{scan_id}/findings/{id}/download     table as CSV, file as fetched, text
  POST   /scrape/scans/{scan_id}/import                     Save the ticked tables: 202 + job (scrape_import)
  DELETE /scrape/scans/{scan_id}                            discard an unsaved search

The job id is returned at once; `result.request.scan_id` names the scan, so
the page can poll /jobs/{id} for progress and then read the manifest.
"""
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app.core.access import caller_of
from app.core.api_docs import errors
from app.db.session import get_db
from app.modules.jobs.schemas import JobOut
from app.modules.jobs.service import enqueue
from app.modules.scraping import importer, service
from app.modules.scraping.schemas import (
    ImportRequest,
    Manifest,
    RowsPage,
    ScanListItem,
    ScanRequest,
)

router = APIRouter(prefix="/scrape", tags=["website scraping"])

_STATUS = ((service.ScanNotFound, 404), (service.ScanConflict, 409), (service.ScanRequestError, 422))
_ERRORS = tuple(cls for cls, _ in _STATUS)


def _http(exc: Exception) -> HTTPException:
    for cls, status in _STATUS:
        if isinstance(exc, cls):
            return HTTPException(status_code=status, detail=str(exc.args[0] if exc.args else exc))
    raise exc


@router.post("/scan", response_model=JobOut, status_code=202, summary="Start a search of a page",
             responses=errors(e422="An address that can't be searched (not http/https, private address)."))
def start_scan(body: ScanRequest, request: Request, db: Session = Depends(get_db)):
    """Step 1 of Fetch Data → Website. Returns **202** + a job (`job_type: "scrape_scan"`).

    The scan id is in the job **right away**: `job.result.request.scan_id`; keep it, it's what
    the review screen reads. Poll `GET /jobs/{job_id}` and show `progress`: a search takes
    5 s – 10 min (hard limit 10 minutes). While it runs, `GET /scrape/scans/{scan_id}` shows
    `status: "running"`. The search belongs to the survey named in the portal's signed note.
    """
    caller = caller_of(request)
    survey_id = caller.survey if caller else None
    try:
        scan = service.create_scan(db, body.url, body.include_files, body.render, survey_id=survey_id)
    except _ERRORS as exc:
        raise _http(exc) from exc
    job = enqueue(db, "scrape_scan", payload={
        "scan_id": scan.key, "url": scan.url, "include_files": body.include_files,
        "render": body.render}, survey_id=survey_id)
    scan.job_id = job.id
    db.commit()
    db.refresh(job)
    return job


@router.get("/scans", response_model=list[ScanListItem], summary="Recent searches")
def list_scans(limit: int = Query(default=20, ge=1, le=100),
               survey_id: int | None = Query(default=None, description="Only this survey's searches "
                                             "(required unless the caller is an admin)."),
               db: Session = Depends(get_db)):
    """Newest first. For an optional "recent searches" list."""
    return service.list_scans(db, limit, survey_id)


@router.get("/scans/{scan_id}", response_model=Manifest, summary="What a search found (review screen)",
            responses=errors(e404="Scan expired or deleted."))
def get_scan(scan_id: str, db: Session = Depends(get_db)):
    """The manifest: header (`final_url`, `status`, `rendered_in_browser`, `error`), problems
    (`blocked`), tables with tick boxes (`tables`), and read-only `files` and `text`.

    Per table: tick by default when `suggested` is `keep`; disable the tick box when
    `imported_dataset_id` is set (already saved). Picker defaults come from
    `signals.joinable`; a live feed has `signals.live` and needs no pickers.
    """
    try:
        return service.manifest(db, scan_id)
    except _ERRORS as exc:
        raise _http(exc) from exc


@router.get("/scans/{scan_id}/findings/{finding_id}/rows", response_model=RowsPage,
            summary="See all rows of a found table", responses=errors(e404="No such scan or finding."))
def finding_rows(scan_id: str, finding_id: str,
                 limit: int = Query(default=50, ge=1, le=1000),
                 offset: int = Query(default=0, ge=0),
                 db: Session = Depends(get_db)):
    """`{total, columns, rows: [{column: value}]}`, paged with `limit` (up to 1000) and `offset`."""
    try:
        return service.table_rows(db, scan_id, finding_id, limit, offset)
    except _ERRORS as exc:
        raise _http(exc) from exc


@router.get("/scans/{scan_id}/findings/{finding_id}/download", summary="Download a finding",
            responses={**errors(e404="No such scan or finding."),
                       200: {"description": "The file (attachment).",
                             "content": {"text/csv": {}, "application/octet-stream": {}}}})
def finding_download(scan_id: str, finding_id: str, db: Session = Depends(get_db)):
    """A table as CSV; a file finding as it was fetched; a text finding as text. Use as a link."""
    try:
        body, filename, media_type = service.download(db, scan_id, finding_id)
    except _ERRORS as exc:
        raise _http(exc) from exc
    ascii_name = filename.encode("ascii", "replace").decode().replace("?", "_").replace('"', "")
    disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"
    return Response(content=body, media_type=media_type,
                    headers={"Content-Disposition": disposition})


@router.post("/scans/{scan_id}/import", response_model=JobOut, status_code=202,
             summary="Save the ticked tables to the survey",
             responses=errors(e404="Scan expired or deleted.",
                              e409="This scan is already being saved, or a table was already saved.",
                              e422=""))
def import_tables(scan_id: str, body: ImportRequest, db: Session = Depends(get_db)):
    """**One request for all ticked tables.** Returns **202** + a job (`job_type: "scrape_import"`);
    poll it. Disable the Save button while saving: a second click gets a 409.

    Ordinary table: `place_column`, a state (`state_column` **or** `state_name`) and a year
    (`year` from `GET /warehouse/web/years` **or** `year_column`); `indicator_column` only for
    long tables (e.g. NFHS); `columns` to keep only some value columns. Live feed: no pickers,
    just `name` and optionally `indicators` (name / kind / keep per figure).

    On `succeeded`, `job.result.items` has one entry per table:
    `{finding_id, web_table_id, dataset_id, rows, values, replaced, kept_years}`. `replaced:
    true` = an earlier save of the same page + table + year was replaced (another year is added
    beside it). A table whose years come from the data (a year column, or years as headings)
    replaces only the years this save holds; earlier years it doesn't show stay, listed in
    `kept_years`.
    For a live feed, `states_failed` lists states that couldn't be read this time.

    Next: Fetched Data → Website tables → Clean (`/warehouse/web/...`), then Merge.
    """
    items = [item.model_dump() for item in body.items]
    try:
        importer.claim_for_import(db, scan_id, items)
    except _ERRORS as exc:
        raise _http(exc) from exc
    return enqueue(db, "scrape_import", payload={
        "scan_id": scan_id, "survey_id": body.survey_id, "items": items})


@router.delete("/scans/{scan_id}", status_code=204, summary="Discard an unsaved search",
               responses=errors(e404="No such scan.", e409="The scan is being saved or was saved."))
def delete_scan(scan_id: str, db: Session = Depends(get_db)):
    """Only for searches that weren't saved. Unsaved searches also expire after 24 hours."""
    try:
        service.delete_scan(db, scan_id)
    except _ERRORS as exc:
        raise _http(exc) from exc
    return Response(status_code=204)
