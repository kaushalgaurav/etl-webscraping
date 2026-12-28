"""Request bodies of the sector app."""
from __future__ import annotations

from pydantic import BaseModel, Field


class SectorIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    topic: str | None = Field(default=None, max_length=60)


class AnnouncedFile(BaseModel):
    name: str
    size: int


class UploadIn(BaseModel):
    """A new data of the sector (with its heading), or with `data_id` more files for one already there."""
    files: list[AnnouncedFile] = Field(min_length=1, max_length=20)
    data_id: str | None = None
    name: str | None = Field(default=None, max_length=200)
    topic: str | None = Field(default=None, max_length=60)


class DataIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    topic: str | None = Field(default=None, max_length=60)


class ViewIn(BaseModel):
    figure: str | None = None
    place: str | None = None
    year: str | None = None


class ChangeIn(BaseModel):
    """One changed figure: `percent` (−30 = 30% less) or `value` (as shown: 0.25 for 0.25%)."""
    figure: str
    percent: float | None = None
    value: float | None = None
    from_year: str | None = None


class WhatIfIn(BaseModel):
    place: str
    changes: list[ChangeIn] = Field(max_length=5)
    year: str | None = None


class GoalIn(BaseModel):
    """`value` as shown (0.25 for 0.25%), reached by `year` (an estimate year)."""
    value: float
    year: str


class LeversIn(BaseModel):
    place: str
    figure: str
    goal: GoalIn | None = None
