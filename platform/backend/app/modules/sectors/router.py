"""Sector insights endpoints (spec docs/superpowers/specs/2026-12-21-sector-insights-design.md).

A sector holds any number of data; each has its own dashboard, estimates and links.

PUT    /sectors/{sector_id}                                      create or rename the sector
GET    /sectors/{sector_id}                                      the sector and its list of data
POST   /sectors/{sector_id}/uploads                              a new data (or more files for one): a link per file
POST   /sectors/{sector_id}/uploads/{upload_id}/files/{n}/local  the local stand-in for S3
POST   /sectors/{sector_id}/uploads/{upload_id}/start            build that data with the new files (202)

Under /sectors/{sector_id}/data/{data_id}, one data:
GET    ""                 status, files, "How we read your data"
PATCH  ""                 rename
DELETE ""                 remove it with its dashboard
DELETE /files/{file_id}   remove a file and rebuild (202)
POST   /rebuild           rebuild (202)
GET    /filters           what the dashboard can show
POST   /view              the dashboard for a figure, place, year
POST   /what-if           change figures, see what moves with them
POST   /levers            which factor to work on, what a goal takes
GET    /web               every link between figures, as a table
GET    /export.csv        every value and estimate
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy.orm import Session

from app.core.access import caller_of
from app.db.session import get_db
from app.modules.sectors import dashboard, levers, service, web, whatif
from app.modules.sectors.schemas import DataIn, LeversIn, SectorIn, UploadIn, ViewIn, WhatIfIn

router = APIRouter(prefix="/sectors", tags=["sectors"])


def _call(fn, *args):
    try:
        return fn(*args)
    except service.NotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except service.Refused as exc:
        raise HTTPException(exc.status, exc.detail) from exc


def _queued(job, **more) -> JSONResponse:
    return JSONResponse(status_code=202, content={"build_id": job.id, "status": job.status, **more})


@router.put("/{sector_id}")
def put_sector(sector_id: int, body: SectorIn, request: Request, db: Session = Depends(get_db)) -> dict:
    caller = caller_of(request)
    service.put_sector(db, sector_id, body.name, body.topic, caller.partner if caller else None)
    return service.sector_status(db, sector_id)


@router.get("/{sector_id}")
def get_sector(sector_id: int, db: Session = Depends(get_db)) -> dict:
    return _call(service.sector_status, db, sector_id)


@router.post("/{sector_id}/uploads")
def create_upload(sector_id: int, body: UploadIn, request: Request, db: Session = Depends(get_db)) -> dict:
    caller = caller_of(request)
    data, upload_id, files = _call(service.create_upload, db, sector_id, [f.model_dump() for f in body.files],
                                   caller.sub if caller else None, body.data_id, body.name, body.topic)
    return {"data_id": data.key, "upload_id": upload_id, "files": [
        {"n": f.position, "name": f.name, "size": f.size, "upload": service.upload_link(
            f, str(request.url_for("receive_sector_file", sector_id=sector_id, upload_id=upload_id, n=f.position)))}
        for f in files]}


@router.post("/{sector_id}/uploads/{upload_id}/files/{n}/local", name="receive_sector_file", status_code=204)
def receive_local(sector_id: int, upload_id: str, n: int, file: UploadFile = File(...),
                  db: Session = Depends(get_db)) -> Response:
    _call(service.receive_local, db, sector_id, upload_id, n, file.file)
    return Response(status_code=204)


@router.post("/{sector_id}/uploads/{upload_id}/start", status_code=202)
def start_upload(sector_id: int, upload_id: str, db: Session = Depends(get_db)):
    data, job = _call(service.start_upload, db, sector_id, upload_id)
    return _queued(job, data_id=data.key)


# --- one data ------------------------------------------------------------------------------------

ONE = "/{sector_id}/data/{data_id}"


@router.get(ONE)
def get_data(sector_id: int, data_id: str, db: Session = Depends(get_db)) -> dict:
    return service.data_status(db, _call(service.get_data, db, sector_id, data_id))


@router.patch(ONE)
def change_data(sector_id: int, data_id: str, body: DataIn, db: Session = Depends(get_db)) -> dict:
    return service.data_status(db, _call(service.change_data, db, sector_id, data_id, body.name, body.topic))


@router.delete(ONE, status_code=204)
def delete_data(sector_id: int, data_id: str, db: Session = Depends(get_db)) -> Response:
    _call(service.delete_data, db, sector_id, data_id)
    return Response(status_code=204)


@router.delete(ONE + "/files/{file_id}", status_code=202)
def delete_file(sector_id: int, data_id: str, file_id: str, db: Session = Depends(get_db)):
    return _queued(_call(service.delete_file, db, sector_id, data_id, file_id))


@router.post(ONE + "/rebuild", status_code=202)
def rebuild(sector_id: int, data_id: str, db: Session = Depends(get_db)):
    return _queued(service.queue_build(db, _call(service.get_data, db, sector_id, data_id), "manual"))


def _build(sector_id: int, data_id: str, db: Session = Depends(get_db)) -> dashboard.Build:
    try:
        return dashboard.current(db, _call(service.get_data, db, sector_id, data_id))
    except dashboard.NoDashboard as exc:
        raise HTTPException(409, str(exc)) from exc


def _answer(fn, *args) -> dict:
    try:
        return fn(*args)
    except dashboard.BadChoice as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get(ONE + "/filters")
def filters(build: dashboard.Build = Depends(_build)) -> dict:
    return dashboard.filters(build)


@router.post(ONE + "/view")
def view(body: ViewIn, build: dashboard.Build = Depends(_build)) -> dict:
    return _answer(dashboard.view, build, body.figure, body.place, body.year)


@router.post(ONE + "/what-if")
def what_if(body: WhatIfIn, build: dashboard.Build = Depends(_build)) -> dict:
    return _answer(whatif.what_if, build, body.place, [c.model_dump() for c in body.changes], body.year)


@router.post(ONE + "/levers")
def which_factor(body: LeversIn, build: dashboard.Build = Depends(_build)) -> dict:
    return _answer(levers.levers, build, body.place, body.figure, body.goal.model_dump() if body.goal else None)


@router.get(ONE + "/web")
def links(build: dashboard.Build = Depends(_build)) -> dict:
    return web.web(build)


@router.get(ONE + "/export.csv")
def export(sector_id: int, data_id: str, build: dashboard.Build = Depends(_build), db: Session = Depends(get_db)):
    name = service.get_data(db, sector_id, data_id).name
    slug = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower() or "data"
    return StreamingResponse(dashboard.export_rows(build), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{slug}.csv"'})
