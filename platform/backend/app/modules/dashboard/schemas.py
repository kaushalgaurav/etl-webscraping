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


class LanguageOption(BaseModel):
    code: str           # send back as `language` in POST /dashboard-report/reports
    name: str           # in its own script ("हिन्दी")
    english_name: str


class FilterOptions(BaseModel):
    periods: list[PeriodOption]
    states: list[NamedCount]
    districts: list[NamedCount]
    levels: list[str]
    themes: list[NamedCount]
    indicators: list[IndicatorOption]
    languages: list[LanguageOption]   # report languages: English, plus Hindi when translation is set up
    defaults: FilterValues


class ViewRequest(BaseModel):
    filters: dict = {}
    sections: list[str] | None = None


class PanelRequest(BaseModel):
    key: str
    filters: dict = {}
    chart: str | None = None


class ConfigPatch(BaseModel):
    """Only the parts sent change. Figure ids as in /figures."""
    based_on_version: int
    updated_by: str | None = None
    figures: dict[str, dict] | None = None     # {id: {label, direction, theme, kind, hidden}}
    panels: dict[str, dict] | None = None      # {key: {hidden, pinned, chart}}
    findings: dict[str, dict] | None = None    # {"<type>:<figure ids>": {dismissed}}
    headline: str | None = None
    cards: list[str] | None = None
