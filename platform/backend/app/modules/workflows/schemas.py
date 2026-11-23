"""API shapes for workflows, runs, steps and notifications."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class Schedule(BaseModel):
    kind: str = Field(default="manual", pattern="^(daily|weekly|manual)$")
    time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$",
                             description="HH:MM in the workflow timezone (IST). Filled in "
                                         "between 01:00 and 05:00 when omitted.")
    weekday: int | None = Field(default=None, ge=0, le=6, description="0 = Monday; weekly only.")


class WorkflowCreate(BaseModel):
    type: str = Field(examples=["etl_refresh"])
    survey_id: int | None = None
    name: str
    config: dict
    schedule: Schedule = Schedule()
    enabled: bool = True
    source_state: dict | None = Field(default=None, description="From /adopt: which sources "
                                      "were already fetched, so `once` sources aren't re-pulled.")


class WorkflowUpdate(BaseModel):
    config: dict | None = None
    schedule: Schedule | None = None
    enabled: bool | None = None
    name: str | None = None


class WorkflowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    type: str
    partner_id: int | None
    survey_id: int | None
    name: str
    config: dict
    schedule: dict
    next_run_at: datetime | None
    enabled: bool
    version: int
    source_state: dict
    created_at: datetime
    updated_at: datetime


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workflow_id: str
    workflow_version: int
    trigger: str
    status: str
    state: dict | None
    summary: dict | None
    report_path: str | None
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class StepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    position: int
    name: str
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


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    partner_id: int | None
    user_id: str | None
    kind: str
    title: str
    body: str
    link: dict | None
    read_at: datetime | None
    created_at: datetime
