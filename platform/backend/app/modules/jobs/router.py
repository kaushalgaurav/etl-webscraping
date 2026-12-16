"""Job status endpoints."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.api_docs import errors
from app.db.session import get_db
from app.models import Job
from app.modules.jobs.schemas import JobOut

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("", response_model=list[JobOut], summary="Recent jobs")
def list_jobs(status: str | None = Query(default=None, description="Only jobs in this status."),
              survey_id: int | None = Query(default=None, description="Only this survey's jobs "
                                            "(required unless the caller is an admin)."),
              limit: int = 50, db: Session = Depends(get_db)):
    """Newest first."""
    stmt = select(Job).order_by(Job.created_at.desc()).limit(limit)
    if status:
        stmt = stmt.where(Job.status == status)
    if survey_id is not None:
        stmt = stmt.where(Job.survey_id == survey_id)
    return db.execute(stmt).scalars().all()


@router.get("/{job_id}", response_model=JobOut, summary="Poll a background job",
            responses=errors(e404="No such job."))
def get_job(job_id: str, db: Session = Depends(get_db)):
    """Poll every ~2 seconds until `status` is `succeeded` (details in `result`) or `failed`
    (`error`). Show `progress` while `queued` / `running`."""
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
    return job
