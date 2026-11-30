"""What an ETL refresh workflow is set up with: its sources and how each refreshes.

Each source has a refresh policy:
- `once`: fetched when first set up, never again (Census 2011, an NFHS round).
- `every_run`: fetched on every run (a CSV or API that is updated in place).
- `recent_years`: HMIS only; the last N financial years are re-pulled each
  run, because the current year's report keeps filling in month by month.

A refresh ends in a merge, and a merge needs two sources, so a setup that can
never merge is refused when it is saved rather than failing every night.
"""
from typing import Annotated, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator, model_validator

from app.modules.ingestion.schemas import FetchRequest


def connector_for(request: dict) -> Literal["census", "hmis"] | None:
    """Which warehouse a fetch lands in; None for a generic `ds_<id>` source."""
    host = (urlparse(request.get("url") or "").hostname or "").lower()
    if host.endswith("censusindia.gov.in"):
        return "census"
    if host.endswith("hmis.mohfw.gov.in"):
        return "hmis"
    return None


class FetchSource(BaseModel):
    kind: Literal["fetch"] = "fetch"
    key: str
    label: str
    # The body POST /ingest/fetch takes.
    request: dict
    refresh: Literal["once", "every_run", "recent_years"]
    recent_years: int = Field(default=2, ge=1, le=5)

    @field_validator("request")
    @classmethod
    def _valid_request(cls, value: dict) -> dict:
        FetchRequest(**value)
        return value


class WebTableMapping(BaseModel):
    """How one table on the page is saved: what the Website tab's Save sends."""
    locator: dict
    name: str
    place_column: str | None = None
    state_name: str | None = None
    state_column: str | None = None
    year: str | None = None
    year_column: str | None = None
    indicator_column: str | None = None
    columns: list[str] | None = None


class WebSource(BaseModel):
    kind: Literal["web"] = "web"
    key: str
    label: str
    page_url: str
    render: Literal["auto", "always", "never"] = "auto"
    tables: list[WebTableMapping] = Field(min_length=1)
    refresh: Literal["once", "every_run"] = "once"


class MergeSettings(BaseModel):
    connectors: list[Literal["census", "hmis"]] | None = None
    name: str | None = None


class KpiSettings(BaseModel):
    dashboard_cards: bool = True
    template_themes: list[str] = []
    web_indicators: bool = True
    # How many of the latest periods also get district-level rows.
    district_periods: int = Field(default=2, ge=0)


class ReportSettings(BaseModel):
    enabled: bool = True
    headline_count: int = 8
    movers: int = 3


class CheckSettings(BaseModel):
    row_drop_pct: float = 20
    kpi_jump_pct: float = 25


Source = Annotated[FetchSource | WebSource, Field(discriminator="kind")]


class EtlConfig(BaseModel):
    survey_id: int
    sources: list[Source]
    merge: MergeSettings = MergeSettings()
    kpis: KpiSettings = KpiSettings()
    report: ReportSettings = ReportSettings()
    checks: CheckSettings = CheckSettings()
    # Sources someone removed from the refresh (`sources.identity`), so a run's
    # "add what the survey fetched since" doesn't bring them back.
    removed_sources: list[str] = []

    @model_validator(mode="after")
    def _check(self) -> "EtlConfig":
        keys = [s.key for s in self.sources]
        if len(set(keys)) != len(keys):
            raise ValueError("Source keys must be unique.")
        warehouses: set[str] = set()
        census_sources = 0
        for source in self.sources:
            if source.kind != "fetch":
                continue
            if source.request.get("survey_id") != self.survey_id:
                raise ValueError(f"Source '{source.key}' fetches into survey "
                                 f"{source.request.get('survey_id')}, not survey {self.survey_id}.")
            connector = connector_for(source.request)
            if connector == "hmis" and source.refresh == "every_run":
                raise ValueError("HMIS sources refresh 'recent_years' (or 'once'), not "
                                 "'every_run': a full HMIS re-crawl takes hours.")
            if connector:
                warehouses.add(connector)
            census_sources += connector == "census"
        if census_sources > 1:
            raise ValueError("Use one Census source per survey (all India, or one state): each "
                             "Census fetch replaces the survey's Census rows, so a second one "
                             "would erase the first.")
        if self.merge.connectors is not None:
            warehouses &= set(self.merge.connectors)
        # Each website source is its own source: two dashboard links make a survey.
        web = sum(1 for s in self.sources if s.kind == "web")
        if len(warehouses) + web < 2:
            have = sorted(warehouses) + (["website"] * web)
            raise ValueError(
                "A dashboard needs at least two sources to merge (e.g. Census + HMIS, or "
                f"HMIS + a website table). This survey has: {', '.join(have) or 'none'}.")
        return self
