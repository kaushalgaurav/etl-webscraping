"""Job response model."""
from datetime import datetime

from pydantic import BaseModel, Field


class JobOut(BaseModel):
    id: str = Field(description="Poll `GET /jobs/{id}` with this.")
    job_type: str = Field(description="e.g. `scrape_scan`, `scrape_import`, `merge`, `state_reports`, "
                                      "`fetch`, `hmis_crawl`.")
    status: str = Field(description="`queued`, `running`, `succeeded` or `failed`.")
    source_id: str | None
    dataset_id: str | None
    progress: str | None = Field(description="A human sentence while queued/running, e.g. "
                                             "\"Reading file 3 of 12\".")
    result: dict | None = Field(description="`request` holds what was asked (a Website search's "
                                            "`scan_id` is in `result.request.scan_id` right away); "
                                            "the job's outcome is added when it succeeds.")
    error: str | None = Field(description="Human-readable reason when `failed`.")
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None

    model_config = {
        "from_attributes": True,
        "json_schema_extra": {"examples": [{
            "id": "4f2c…", "job_type": "scrape_scan", "status": "queued", "progress": None,
            "result": {"request": {"scan_id": "9b1e…", "url": "https://…"}}, "error": None,
            "source_id": None, "dataset_id": None, "created_at": "2026-11-30T10:12:01+05:30",
            "started_at": None, "finished_at": None}]},
    }
