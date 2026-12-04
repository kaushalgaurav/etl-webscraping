"""API shapes for workflows, runs and steps."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class Schedule(BaseModel):
    kind: str = Field(default="manual", pattern="^(daily|weekly|manual)$",
                      description="`daily`, `weekly` or `manual`.")
    time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$",
                             description="HH:MM in the workflow timezone (IST). Filled in "
                                         "between 01:00 and 05:00 when omitted.")
    weekday: int | None = Field(default=None, ge=0, le=6, description="0 = Monday; weekly only.")


class WorkflowCreate(BaseModel):
    type: str = Field(examples=["etl_refresh"])
    survey_id: int | None = None
    name: str
    config: dict = Field(description="`draft.config` from `POST /workflows/etl_refresh/adopt`.")
    schedule: Schedule = Schedule()
    enabled: bool = True
    source_state: dict | None = Field(default=None, description="From /adopt: which sources "
                                      "were already fetched, so `once` sources aren't re-pulled.")

    model_config = {"json_schema_extra": {"examples": [{
        "type": "etl_refresh", "survey_id": 7, "name": "Survey 7",
        "config": {"survey_id": 7, "sources": ["…draft.config.sources…"]},
        "schedule": {"kind": "daily", "time": "02:30", "weekday": None},
        "enabled": True, "source_state": {"census": {"last_fetched_at": "…", "last_status": "succeeded"}}}]}}


class WorkflowUpdate(BaseModel):
    config: dict | None = None
    schedule: Schedule | None = None
    enabled: bool | None = None
    name: str | None = None


class WorkflowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    type: str
    survey_id: int | None
    name: str
    config: dict = Field(description=(
        "`sources[]`: one row each on the Sources table: `key`, `label`, `kind` (`fetch` | `web`), "
        "`refresh` (`once` → \"Only once\", `every_run` → \"Every run\", `recent_years` → "
        "\"Latest N years, every run\" with `recent_years`), `request.url` for fetch sources, "
        "`tables[].name` for web sources."))
    schedule: dict = Field(description="`{kind, time (HH:MM IST), weekday (0 = Monday)}`.")
    next_run_at: datetime | None
    enabled: bool
    version: int = Field(description="Goes up on every change to the setup.")
    source_state: dict = Field(description="Per source key: `{last_fetched_at, last_status}`.")
    created_at: datetime
    updated_at: datetime


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workflow_id: str
    workflow_version: int
    trigger: str = Field(description="`manual` or `schedule`.")
    status: str = Field(description="`queued`, `running` (poll every 2–4 s), `succeeded`, `partial`, "
                                    "`failed`, `skipped`, `interrupted`.")
    state: dict | None = Field(description="Internal bookkeeping of the run; not for display.")
    summary: dict | None = Field(description=(
        "When finished: `first_run`, `latest_period`, `new_periods[]`, `kpi_changes[]`, `findings[]`. "
        "One line, e.g. \"Compared with the previous run · latest period 2025-26 · 4 KPI changes\"."))
    report_path: str | None = Field(description="Not null → link to `GET /workflows/runs/{run_id}/report.pdf`.")
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class StepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    position: int
    name: str = Field(description="fetch, clean, merge, kpis, checks, report.")
    status: str
    result: dict | None
    warnings: list
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None


class RunDetail(RunOut):
    steps: list[StepOut]


class WorkflowDetail(WorkflowOut):
    last_run: RunOut | None
    current_merge_dataset_id: str | None

