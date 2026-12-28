"""Sectors, the data in them, their files and status (spec §5.2, §5.3). Each data stands alone.

Files are stored exactly like the ETL's uploads (app/modules/uploads/storage.py): S3 under
`PLATFORM_UPLOADS_S3_PREFIX` + `sectors/<sector>/<upload>/<n>-<name>`, or the local uploads folder.
A build is an ordinary job (`sector_build`) on the single forecast worker, so chronos never runs
twice at once; a restart's job reaper marks a cut-off build failed.
"""
from __future__ import annotations

import uuid
from pathlib import Path, PurePath
from typing import BinaryIO

from sqlalchemy.orm import Session, defer

from app.core import s3
from app.core.config import settings
from app.models import Job
from app.models.common import utcnow
from app.models.sectors import SecData, SecFile, SecSector, SecValue
from app.models.web_base import parse_key
from app.modules.jobs import service as jobs
from app.modules.uploads import storage
from app.modules.uploads.names import clean_name
from app.modules.uploads.service import max_bytes

EXTENSIONS = (".xlsx", ".xls", ".csv")
MAX_FILES = 20


class NotFound(LookupError):
    pass


class Refused(ValueError):
    """status: 409 | 413 | 422."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def iso(value) -> str | None:
    return value.isoformat() if value else None


def get_sector(db: Session, sector_id: int) -> SecSector:
    sector = db.get(SecSector, sector_id)
    if sector is None:
        raise NotFound("This sector has not been set up here yet (PUT it first).")
    return sector


def put_sector(db: Session, sector_id: int, name: str, topic: str | None, partner: int | None) -> SecSector:
    sector = db.get(SecSector, sector_id)
    if sector is None:
        sector = SecSector(id=sector_id, assistant_answers={})
        db.add(sector)
    sector.name, sector.topic = name.strip(), (topic or "").strip() or None
    if partner is not None:
        sector.partner_id = partner
    db.commit()
    return sector


def get_data(db: Session, sector_id: int, data_id: str) -> SecData:
    get_sector(db, sector_id)
    key = parse_key(data_id)
    data = db.query(SecData).filter_by(external_id=key, sector_id=sector_id).first() if key else None
    if data is None or data.deleted_at is not None:
        raise NotFound("No such data in this sector.")
    return data


def heading(names: list[str]) -> str:
    """The heading of a data nobody named: its file's name, in words."""
    first = " ".join(PurePath(names[0]).stem.replace("_", " ").split()) or names[0]
    more = len(names) - 1
    return (first[:180] + (f" and {more} more" if more else ""))


def change_data(db: Session, sector_id: int, data_id: str, name: str, topic: str | None) -> SecData:
    data = get_data(db, sector_id, data_id)
    if not name.strip():
        raise Refused(422, "Give this data a name.")
    data.name = name.strip()
    if topic is not None:
        data.topic = topic.strip() or None
    db.commit()
    return data


def delete_data(db: Session, sector_id: int, data_id: str) -> None:
    """The heading, its dashboard and its numbers go; the uploaded files stay in storage."""
    data, now = get_data(db, sector_id, data_id), utcnow()
    for f in db.query(SecFile).filter(SecFile.data_id == data.id, SecFile.status.in_(("uploaded", "waiting"))):
        f.status, f.replaced_at = "deleted", now
    if data.current_job_id:
        db.query(SecValue).filter(SecValue.job_id == data.current_job_id).delete(synchronize_session=False)
    data.deleted_at, data.current_job_id, data.model, data.about = now, None, None, None
    db.commit()


def live_files(db: Session, data: SecData) -> list[SecFile]:
    return (db.query(SecFile).filter_by(data_id=data.id, status="uploaded")
            .order_by(SecFile.uploaded_at, SecFile.id).all())


def file_entry(f: SecFile) -> dict:
    return {"file_id": f.key, "name": f.name, "size": f.size, "uploaded_at": iso(f.uploaded_at),
            "uploaded_by": f.uploaded_by, "read": f.read_result}


def _place(f: SecFile) -> None:
    name = f"{f.position}-{f.name}"
    if s3.configured():
        f.storage, f.bucket = "s3", settings.aws_bucket
        f.s3_key = f"{settings.uploads_s3_prefix}sectors/{f.sector_id}/{f.upload_id}/{name}"
    else:
        f.storage = "local"
        f.local_path = str(Path(settings.uploads_local_dir) / "sectors" / str(f.sector_id) / f.upload_id / name)


def upload_link(f: SecFile, local_url: str) -> dict:
    return storage.presigned_post(f.s3_key, max_bytes()) if f.storage == "s3" else {"url": local_url, "fields": {}}


def create_upload(db: Session, sector_id: int, files: list[dict], who: str | None, data_id: str | None = None,
                  name: str | None = None, topic: str | None = None) -> tuple[SecData, str, list[SecFile]]:
    """Links for the announced files: a new data of the sector, or more files for `data_id`."""
    get_sector(db, sector_id)
    data = get_data(db, sector_id, data_id) if data_id else None
    if len(files) > MAX_FILES:
        raise Refused(422, f"Upload at most {MAX_FILES} files at once.")
    names, rows = set(), []
    for announced in files:
        file_name, size = clean_name(announced["name"]), int(announced["size"] or 0)
        if not file_name.lower().endswith(EXTENSIONS):
            raise Refused(422, f"{file_name}: only Excel (.xlsx, .xls) and CSV files can be read.")
        if size > max_bytes():
            raise Refused(413, f"{file_name} is larger than {settings.max_upload_mb} MB.")
        if size < 1:
            raise Refused(422, f"{file_name} is empty.")
        if file_name.lower() in names:
            raise Refused(422, f"Two files are named {file_name}; rename one.")
        names.add(file_name.lower())
        rows.append((file_name, size))
    if data is None:
        data = SecData(sector_id=sector_id, name=(name or "").strip() or heading([r[0] for r in rows]),
                       topic=(topic or "").strip() or None)
        db.add(data)
        db.flush()
    upload_id = str(uuid.uuid4())
    out = []
    for position, (file_name, size) in enumerate(rows, start=1):
        f = SecFile(sector_id=sector_id, data_id=data.id, upload_id=upload_id, position=position, name=file_name,
                    size=size, status="waiting", uploaded_by=who)
        _place(f)
        out.append(f)
    db.add_all(out)
    db.commit()
    return data, upload_id, out


def _upload_files(db: Session, sector_id: int, upload_id: str) -> list[SecFile]:
    files = (db.query(SecFile).filter_by(sector_id=sector_id, upload_id=upload_id)
             .order_by(SecFile.position).all())
    if not files:
        raise NotFound("No such upload.")
    return files


def receive_local(db: Session, sector_id: int, upload_id: str, position: int, stream: BinaryIO) -> None:
    f = next((x for x in _upload_files(db, sector_id, upload_id) if x.position == position), None)
    if f is None or f.status != "waiting" or f.storage != "local":
        raise NotFound("No such file waiting for its content.")
    try:
        storage.save_local(f, stream, max_bytes())
    except ValueError as exc:
        raise Refused(413, str(exc)) from exc


def queue_build(db: Session, data: SecData, reason: str) -> Job:
    """A data has at most one queued build: new files that arrive while one waits join it (it reads
    every file when it runs). Other data's builds are never touched."""
    waiting = db.get(Job, data.last_job_id) if data.last_job_id else None
    if waiting is not None and waiting.status == "queued":
        return waiting
    job = jobs.enqueue(db, "sector_build", payload={"sector_id": data.sector_id, "data_id": data.key, "reason": reason})
    data.last_job_id = job.id
    db.commit()
    return job


def start_upload(db: Session, sector_id: int, upload_id: str) -> tuple[SecData, Job]:
    """Every file must have arrived; then the data's same-named older files are replaced and its build queued."""
    get_sector(db, sector_id)
    files = [f for f in _upload_files(db, sector_id, upload_id) if f.status == "waiting"]
    if not files:
        raise Refused(409, "This upload has already started.")
    data = db.get(SecData, files[0].data_id)
    if data is None or data.deleted_at is not None:
        raise NotFound("No such data in this sector.")
    sizes = {}
    for f in files:
        try:
            size = storage.stored_size(f)
        except storage.UploadStorageError as exc:
            raise Refused(409, str(exc)) from exc
        if size is None:
            raise Refused(409, f"{f.name} hasn't arrived yet.")
        sizes[f.id] = size
    now = utcnow()
    names = {f.name.lower() for f in files}
    for old in live_files(db, data):
        if old.name.lower() in names:
            old.status, old.replaced_at = "replaced", now
    for f in files:
        f.status, f.size, f.uploaded_at = "uploaded", sizes[f.id], now
    db.commit()
    return data, queue_build(db, data, "upload")


def delete_file(db: Session, sector_id: int, data_id: str, file_key: str) -> Job:
    data = get_data(db, sector_id, data_id)
    f = next((x for x in live_files(db, data) if x.key == file_key), None)
    if f is None:
        raise NotFound("No such file in this data.")
    f.status, f.replaced_at = "deleted", utcnow()
    db.commit()
    return queue_build(db, data, "delete")


def build_entry(job: Job | None) -> dict | None:
    if job is None:
        return None
    result = job.result or {}
    return {"build_id": job.id, "status": result.get("status") or job.status,
            "reason": (result.get("request") or {}).get("reason"), "step": job.progress,
            "queued_at": iso(job.created_at), "started_at": iso(job.started_at),
            "finished_at": iso(job.finished_at), "error": result.get("error") or job.error}


def _state(latest: Job | None, current: Job | None) -> str:
    if latest is not None and latest.status in ("queued", "running"):
        return "building"
    if current is not None:
        return "ready"
    return "failed" if latest is not None and latest.status == "failed" else "empty"


def data_status(db: Session, data: SecData) -> dict:
    latest = db.get(Job, data.last_job_id) if data.last_job_id else None
    current = db.get(Job, data.current_job_id) if data.current_job_id else None
    state = _state(latest, current)
    return {"data_id": data.key, "sector_id": data.sector_id, "name": data.name, "topic": data.topic, "status": state,
            "step": latest.progress if state == "building" else None,
            "has_dashboard": current is not None, "latest_build": build_entry(latest),
            "current_build": build_entry(current), "files": [file_entry(f) for f in live_files(db, data)],
            # "How we read your data": everything the build decided, open to anyone (spec §5.3).
            "summary": (data.model or {}).get("summary") if current is not None else None}


def sector_status(db: Session, sector_id: int) -> dict:
    """The sector and its list of data, newest first. Whole models are never loaded for it."""
    sector = get_sector(db, sector_id)
    rows = (db.query(SecData).options(defer(SecData.model))
            .filter(SecData.sector_id == sector_id, SecData.deleted_at.is_(None), SecData.last_job_id.is_not(None))
            .order_by(SecData.created_at.desc(), SecData.id.desc()).all())
    ids = {j for d in rows for j in (d.last_job_id, d.current_job_id) if j}
    found = {j.id: j for j in db.query(Job).filter(Job.id.in_(ids))} if ids else {}
    files: dict[int, list[SecFile]] = {}
    for f in db.query(SecFile).filter_by(sector_id=sector_id, status="uploaded").order_by(SecFile.uploaded_at, SecFile.id):
        files.setdefault(f.data_id, []).append(f)
    out = []
    for d in rows:
        latest, current, mine = found.get(d.last_job_id), found.get(d.current_job_id), files.get(d.id, [])
        state = _state(latest, current)
        out.append({"data_id": d.key, "name": d.name, "status": state,
                    "step": latest.progress if state == "building" and latest else None,
                    "has_dashboard": current is not None, "error": (build_entry(latest) or {}).get("error"),
                    "created_at": iso(d.created_at), "updated_at": iso(current.finished_at) if current else None,
                    "files": [f.name for f in mine], "about": d.about})
    return {"id": sector.id, "name": sector.name, "topic": sector.topic, "data": out}
