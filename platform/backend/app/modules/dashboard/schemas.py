"""Response models for /dashboards (OpenAPI docs only; services return plain dicts)."""
from __future__ import annotations

from pydantic import BaseModel


class PeriodOption(BaseModel):
    key: str
    label: str
    count: int


class NamedCount(BaseModel):
    name: str
    count: int


class IndicatorOption(BaseModel):
    id: str
    label: str
    theme: str | None = None


class FilterValues(BaseModel):
    period: str | None = None
    state: str | None = None
    district: str | None = None
    level: str | None = None
    theme: str | None = None
    indicator: str | None = None


class FilterOptions(BaseModel):
    periods: list[PeriodOption]
    states: list[NamedCount]
    districts: list[NamedCount]
    levels: list[str]
    themes: list[NamedCount]
    indicators: list[IndicatorOption]
    defaults: FilterValues


class ViewRequest(BaseModel):
    filters: dict = {}
    sections: list[str] | None = None


class PanelRequest(BaseModel):
    key: str
    filters: dict = {}
    chart: str | None = None
