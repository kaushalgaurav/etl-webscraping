"""KPI service.

The assistant proposes *which* computations to run; this module executes them via the
deterministic analytics engine. The LLM never touches the data or the DB, so
results stay reproducible and auditable.
"""
from typing import Literal

import pandas as pd
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.modules.kpi import explorer
from app.modules.live_feeds import state_dashboard
from app.modules.merging import survey

from app.modules.analytics.service import run_computation


def execute_proposal(df: pd.DataFrame, proposal: dict) -> list[dict]:
    """Run every KPI computation the assistant proposed against the dataset."""
    executed = []
    for kpi in proposal.get("kpis", []):
        outcome = run_computation(df, kpi.get("computation", {}))
        executed.append({
            "name": kpi.get("name"),
            "description": kpi.get("description"),
            "computation": kpi.get("computation"),
            "result": outcome.get("result"),
            "error": outcome.get("error"),
        })
    return executed


# --- /kpi/aggregate, shared with the assistant's `aggregate` tool -----------------

class AggregateKpi(BaseModel):
    id: str = Field(max_length=100)
    aggregation: Literal[explorer.AGGREGATIONS]  # type: ignore[valid-type]
    numerator: str = Field(max_length=200)
    denominator: str | None = Field(default=None, max_length=200)
    scale: float | None = None


class AggregateSource(BaseModel):
    suffix: str = Field(default="", max_length=50,
                        description="Columns ending with this belong to the source ('' = fallback).")
    place_key: list[str] = Field(default_factory=list, max_length=4,
                                 description="Columns identifying one place of this source.")
    time: list[str] = Field(default_factory=list, max_length=4,
                            description="Columns this source varies over (e.g. year, period).")


class AggregateDimension(BaseModel):
    columns: list[str] = Field(min_length=1, max_length=6,
                               description="Coalesced in order: the first non-null wins.")
    tag: bool = Field(default=False,
                      description="Prefix values with their column when sources number places differently.")


class KpiAggregateRequest(BaseModel):
    """Declarative KPIs over one filtered, time-sliced, grouped selection of a survey."""

    survey_id: int
    kpis: list[AggregateKpi] = Field(min_length=1, max_length=200)
    sources: list[AggregateSource] = Field(min_length=1, max_length=10)
    dimensions: dict[str, AggregateDimension] = Field(default_factory=dict)
    filters: dict[str, list[str | int | float]] = Field(
        default_factory=dict, description="Dimension name -> allowed values (IN).")
    time: dict[str, str | int | float] | None = Field(
        default=None,
        description="Time slice for time-varying sources, e.g. "
                    "{'report_year_hmis': '2019-2020', 'period_hmis': 'MonthUpToMarch'}.")
    group_by: list[str] = Field(default_factory=list, max_length=3, description="Dimension names.")
    labels: dict[str, list[str]] = Field(default_factory=dict,
                                         description="Label name -> columns coalesced per group, for display.")
    pair_on: str | None = Field(default=None,
                                description="Dimension on which ratio numerators and denominators are paired.")
    previous_time: dict[str, str | int | float] | None = Field(
        default=None, description="A comparison slice (e.g. same period last year), computed with the same grouping.")
    trend_times: list[dict[str, str | int | float]] = Field(
        default_factory=list, max_length=60, description="Slices for a trend: overall values only.")
    trend_kpis: list[str] = Field(default_factory=list, max_length=20,
                                  description="KPI ids for the trend; empty = all.")

    model_config = {
        "json_schema_extra": {
            "examples": [{
                "survey_id": 1,
                "kpis": [{"id": "anc_per_1000", "aggregation": "ratio_of_sums", "numerator": "anc_reg_hmis",
                          "denominator": "total_population_both_sexes_census", "scale": 1000}],
                "sources": [
                    {"suffix": "_census", "place_key": ["district_census"]},
                    {"suffix": "_hmis", "place_key": ["state_id_hmis", "district_id_hmis"],
                     "time": ["report_year_hmis", "period_hmis"]},
                ],
                "dimensions": {
                    "state": {"columns": ["state_census", "state_id_hmis"]},
                    "district": {"columns": ["district_census", "district_id_hmis"], "tag": True},
                },
                "filters": {"state": ["10"]},
                "time": {"report_year_hmis": "2019-2020", "period_hmis": "MonthUpToMarch"},
                "group_by": ["district"],
                "labels": {"name": ["district_name_census", "district_name_hmis"]},
                "pair_on": "district",
            }]
        }
    }


WEB_SOURCE = {"suffix": "", "prefix": "web_", "place_key": ["unique_id"], "time": ["year"]}


def with_web_source(df, sources: list[dict]) -> list[dict]:
    """Add the Website source when the merged frame has Website columns.

    The portal declares Census and HMIS; Website tables come and go per survey,
    so the backend declares them: one value per district per year.
    """
    if not _has_web(df) or "year" not in df.columns or any(s.get("prefix") == "web_" for s in sources):
        return sources
    return [*sources, dict(WEB_SOURCE)]


def _has_web(df) -> bool:
    return any(str(c).startswith(WEB_SOURCE["prefix"]) for c in df.columns)


def with_web_dimensions(df, dimensions: dict[str, dict]) -> dict[str, dict]:
    """Let a state / district dimension also read the Website place columns.

    A row that exists only because of a Website table has its place only in
    web_state_* / web_district_*. Which one is appended follows the
    dimension's first column: a name dimension gets the name, an id one the id.
    """
    if not _has_web(df):
        return dimensions
    out = {}
    for name, dim in dimensions.items():
        columns = list(dim.get("columns") or [])
        first = str(columns[0]).lower() if columns else ""
        tokens = set(first.split("_"))
        kind = "state" if "state" in tokens else "district" if "district" in tokens else None
        if kind:
            extra = f"web_{kind}_{'id' if 'id' in tokens else 'name'}"
            if extra in df.columns and extra not in columns:
                columns.append(extra)
        out[name] = {**dim, "columns": columns}
    return out


def with_web_time_slices(df, slices: list[dict], time_columns: list[str]) -> list[dict]:
    """Add the years only Website rows have, as full-year slices.

    The portal picks a slice and sends it back as `time`; with_web_year then
    adds `year`, so HMIS columns come out empty for that year and Website
    columns are counted.
    """
    if not _has_web(df) or "year" not in df.columns or "report_year_hmis" not in time_columns:
        return slices
    known = {s.get("report_year_hmis") for s in slices}
    web_rows = df[[c for c in df.columns if str(c).startswith(WEB_SOURCE["prefix"])]].notna().any(axis=1)
    extra = []
    for year in sorted(df.loc[web_rows, "year"].dropna().astype(str).unique()):
        if year not in known:
            extra.append({c: year if c == "report_year_hmis" else
                          "MonthUpToMarch" if c == "period_hmis" else None for c in time_columns})
    return slices + extra


def with_web_year(time: dict | None) -> dict | None:
    """A time slice also names the shared `year`, taken from HMIS's report year."""
    if time is None or "year" in time or "report_year_hmis" not in time:
        return time
    return {**time, "year": time["report_year_hmis"]}



def aggregate_for_survey(db: Session, body: KpiAggregateRequest,
                         frame: pd.DataFrame | None = None) -> dict:
    """POST /kpi/aggregate's work. Raises survey.SurveyMergeError (no data) or
    explorer.ExplorerError (unknown columns / operations). `frame`: the survey's rows
    already loaded (with any columns the caller added), instead of reading them again."""
    all_kpis = [k.model_dump() for k in body.kpis]
    year = (with_web_year(body.time) or {}).get("year")
    try:
        df, missing = (frame if frame is not None else survey.load_dashboard(db, body.survey_id)), None
    except survey.SurveyMergeError as exc:  # a survey with only state-level sources
        df, missing = None, exc
    district_columns = set(df.columns) if df is not None else set()
    state_values = state_dashboard.kpi_values(db, body.survey_id, all_kpis, body.group_by, year,
                                              district_columns)
    kpis = [k for k in all_kpis if k["id"] not in state_values]
    if not kpis:  # only state-level figures asked for: no district table needed
        return {"survey_id": body.survey_id, "time": body.time, "group_by": body.group_by,
                "overall": {}, "groups": [], "previous": None, "trend": [], "kpi_meta": {},
                "state_values": state_values}
    if df is None:
        raise missing
    sources = with_web_source(df, [s.model_dump() for s in body.sources])
    time = with_web_year(body.time)
    previous_time = with_web_year(body.previous_time)
    trend_times = [with_web_year(t) for t in body.trend_times]
    common = {
        "dimensions": with_web_dimensions(df, {n: d.model_dump() for n, d in body.dimensions.items()}),
        "filters": body.filters, "pair_on": body.pair_on,
    }
    result = explorer.aggregate(df, kpis, sources, time=time, group_by=body.group_by,
                                labels=body.labels, **common)
    previous = None
    if previous_time:
        previous = explorer.aggregate(df, kpis, sources, time=previous_time,
                                      group_by=body.group_by, **common)
    trend_specs = [k for k in kpis if not body.trend_kpis or k["id"] in body.trend_kpis]
    trend = [
        {"time": shown, "overall": explorer.aggregate(df, trend_specs, sources, time=t,
                                                      **common)["overall"]}
        for shown, t in zip(body.trend_times, trend_times)
    ] if trend_specs else []
    return {
        "survey_id": body.survey_id, "time": body.time, "group_by": body.group_by, **result,
        "previous": previous and {"time": body.previous_time, "overall": previous["overall"],
                                  "groups": previous["groups"]},
        "trend": trend,
        "kpi_meta": {k["id"]: {"time_varying": explorer.time_varying(sources, k)} for k in kpis},
        "state_values": state_values,
    }
