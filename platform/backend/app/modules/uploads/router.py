"""File upload endpoints (spec §6): files go straight from the browser to S3.

  POST   /uploads                                    links for the picked files (201)
  POST   /uploads/{upload_id}/files/{file_id}/local  the local stand-in for S3 (no bucket)
  POST   /uploads/{upload_id}/start                  read the files: 202 + job (upload_read)
  GET    /uploads/{upload_id}                        what was found (the review screen)
  GET    /uploads/{upload_id}/findings/{id}/rows     one found table, paged
  GET    /uploads/{upload_id}/files/{file_id}        the original file (302 to S3)
  POST   /uploads/{upload_id}/import                 Save the ticked tables: 202 + job (upload_import)
  DELETE /uploads/{upload_id}                        discard an unsaved upload (not its files)
"""
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response
from fastapi import UploadFile as FormFile
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.access import caller_of
from app.core.api_docs import errors
from app.db.session import get_db
from app.modules.jobs.schemas import JobOut
from app.modules.jobs.service import enqueue
from app.modules.scraping.schemas import ImportRequest, RowsPage
from app.modules.uploads import saving, service, storage
from app.modules.uploads.schemas import CreatedUpload, CreateRequest, StartRequest

router = APIRouter(prefix="/uploads", tags=["uploads"])


def _http(exc: service.UploadError | storage.UploadStorageError) -> HTTPException:
    if isinstance(exc, storage.UploadStorageError):
        return HTTPException(status_code=503, detail=str(exc))
    return HTTPException(status_code=exc.status, detail=str(exc))


_ERRORS = (service.UploadError, storage.UploadStorageError)


@router.post("", response_model=CreatedUpload, status_code=201,
             summary="Ask for upload links for the picked files",
             responses=errors(e413="A file is larger than the limit (50 MB).",
                              e415="A kind of file that can't be read.",
                              e422="No files, too many files, or two files with one name.",
                              e429="Too many uploads are waiting to start."))
def create_upload(body: CreateRequest, request: Request, db: Session = Depends(get_db)):
    """Step 1 of Fetch Data → Uploads. For each file, send `upload.fields` and then the file
    (field `file`) as `multipart/form-data` to `upload.url`; the links last 15 minutes.
    Then call `POST /uploads/{upload_id}/start`. Unsaved uploads expire after 24 hours.
    The upload belongs to the survey named in the portal's signed note."""
    caller = caller_of(request)
    try:
        batch, files = service.create_batch(db, [f.model_dump() for f in body.files],
                                            survey_id=caller.survey if caller else None)
        links = [service.upload_link(file, str(request.url_for(
            "receive_local", upload_id=batch.key, file_id=file.key))) for file in files]
    except _ERRORS as exc:
        raise _http(exc) from exc
    return {"upload_id": batch.key, "expires_at": service.iso(batch.expires_at),
            "files": [{"file_id": file.key, "name": file.name, "upload": link}
                      for file, link in zip(files, links)]}


@router.post("/{upload_id}/files/{file_id}/local", name="receive_local", status_code=204,
             summary="Receive a file (only when no bucket is configured)",
             responses=errors(e404="No such upload or file, or files go to S3.",
                              e409="The upload was already started.",
                              e413="The file is larger than the limit."))
def receive_local(upload_id: str, file_id: str, file: FormFile = File(...),
                  db: Session = Depends(get_db)):
    """The stand-in for S3 on a developer machine: the link from `POST /uploads` points here."""
    try:
        service.receive_local(db, upload_id, file_id, file.file)
    except _ERRORS as exc:
        raise _http(exc) from exc
    return Response(status_code=204)


@router.post("/{upload_id}/start", response_model=JobOut, status_code=202,
             summary="Read the uploaded files",
             responses=errors(e404="No such upload.",
                              e409="A file hasn't reached storage, or the upload was started.",
                              e422="A skipped file isn't in this upload, or every file is skipped."))
def start_upload(upload_id: str, body: StartRequest | None = None, db: Session = Depends(get_db)):
    """Checks every file arrived, then returns **202** + a job (`job_type: "upload_read"`).
    A file that didn't arrive gives 409 naming it: send it again, or `skip` it. Poll
    `GET /jobs/{job_id}`, then read `GET /uploads/{upload_id}`."""
    try:
        batch = service.start(db, upload_id, (body.skip if body else []))
    except _ERRORS as exc:
        raise _http(exc) from exc
    job = enqueue(db, "upload_read", payload={"upload_id": batch.key}, survey_id=batch.survey_id)
    batch.job_id = job.id
    db.commit()
    db.refresh(job)
    return job


@router.get("/{upload_id}", summary="What an upload holds (review screen)",
            responses=errors(e404="Upload expired or deleted."))
def get_upload(upload_id: str, db: Session = Depends(get_db)):
    """The batch (`status`: uploading · reading · done · failed · importing · imported), its
    `files` (status, what was read, `link` to the original), the `tables` found (grouped by
    `file_id`, same fields as a Website search's tables) and `text`, plus `blocked`."""
    try:
        return service.manifest(db, upload_id)
    except _ERRORS as exc:
        raise _http(exc) from exc


@router.get("/{upload_id}/findings/{finding_id}/rows", response_model=RowsPage,
            summary="See all rows of a found table",
            responses=errors(e404="No such upload or finding.", e409="The upload was saved."))
def finding_rows(upload_id: str, finding_id: str,
                 limit: int = Query(default=50, ge=1, le=1000),
                 offset: int = Query(default=0, ge=0),
                 db: Session = Depends(get_db)):
    """`{total, columns, rows: [{column: value}]}`, paged with `limit` (up to 1000) and `offset`."""
    try:
        return service.table_rows(db, upload_id, finding_id, limit, offset)
    except _ERRORS as exc:
        raise _http(exc) from exc


@router.get("/{upload_id}/files/{file_id}", summary="Open the original file",
            responses={**errors(e404="No such upload or file."),
                       302: {"description": "To a short-lived S3 link."}})
def original_file(upload_id: str, file_id: str, db: Session = Depends(get_db)):
    """The file as it was uploaded, under its own name. Use as a link."""
    try:
        file = service.original(db, upload_id, file_id)
        if file.storage == "s3":
            return RedirectResponse(storage.open_link(file), status_code=302)
    except _ERRORS as exc:
        raise _http(exc) from exc
    if storage.stored_size(file) is None:
        raise HTTPException(status_code=404, detail=f"{file.name} hasn't reached storage.")
    return FileResponse(file.local_path,
                        headers={"Content-Disposition": storage.content_disposition(file.name)})


@router.post("/{upload_id}/import", response_model=JobOut, status_code=202,
             summary="Save the ticked tables to the survey",
             responses=errors(e404="Upload expired or deleted.",
                              e409="The upload is still being read, is being saved, or a table "
                                   "was already saved.",
                              e422="A choice doesn't fit the table, or the table is too big."))
def import_tables(upload_id: str, body: ImportRequest, db: Session = Depends(get_db)):
    """**One request for all ticked tables**, with the same item fields as a Website Save
    (`place_column`, `state_name` or `state_column`, `year` or `year_column`,
    `indicator_column` for long tables, `columns`; `indicators` is for live feeds and not
    used here). Returns **202** + a job (`job_type: "upload_import"`); poll it. A second
    click gets a 409. A table over 2,000,000 cells (rows x kept columns) is refused.

    On `succeeded`, `job.result.items` has one entry per table:
    `{finding_id, upload_table_id, dataset_id, rows, values, replaced, kept_years}`.
    `replaced: true` = an earlier save of the same file name + sheet/table + year was replaced
    (a corrected file); another year is added beside it. A table with a Year column (or years
    as headings) replaces only the years the new file holds: earlier years it doesn't have
    stay, listed in `kept_years`. Next: `/warehouse/upload/...` Clean.
    """
    items = [item.model_dump() for item in body.items]
    try:
        saving.claim_for_import(db, upload_id, items)
    except _ERRORS as exc:
        raise _http(exc) from exc
    return enqueue(db, "upload_import", payload={
        "upload_id": upload_id, "survey_id": body.survey_id, "items": items})


@router.delete("/{upload_id}", status_code=204, summary="Discard an unsaved upload",
               responses=errors(e404="No such upload.",
                                e409="The upload is being read or saved, or was saved."))
def delete_upload(upload_id: str, db: Session = Depends(get_db)):
    """Deletes the upload's rows and the tables found; the files themselves stay in storage."""
    try:
        service.delete_batch(db, upload_id)
    except _ERRORS as exc:
        raise _http(exc) from exc
    return Response(status_code=204)
