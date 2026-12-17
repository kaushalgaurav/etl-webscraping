"""KPI values for one refreshed survey, per period and per level.

HMIS values are cumulative year-to-date (up to June, then September,
December, March), so every period is computed on its own slice and never
added to another. Census columns repeat on every period row; the existing
KPI code (`kpi/indicators.py` via `kpi/aggregation.py`) counts them once per
district, and everything here goes through it.

Levels: India and state for every period; districts only for the latest
`district_periods` periods, to keep history small. Website values are kept
per district and year only: we don't know whether a website column is a count
or a rate, so adding them up across districts could produce nonsense.
"""
import re

import pandas as pd

from app.constants import dashboard_kpis
from app.modules.kpi import aggregation, indicators
from app.modules.merging import figure_kinds
from app.modules.workflows.etl.config import KpiSettings
from app.modules.workflows.snapshots import MetricRow

# HMIS period names, earliest first. Matched on the month word, because the
# reports spell them both "UpToDecember" and "MonthUpToDecember".
PERIOD_ORDER = ("MonthUpToJune", "UpToSeptember", "UpToDecember", "UpToMarch")
_MONTHS = ("june", "september", "december", "march")

YEAR_COLUMNS = ("report_year_hmis", "report_year")
PERIOD_COLUMNS = ("period_hmis", "period")
STATE_COLUMNS = ("state_name_census", "state_name_hmis", "state_name")
DISTRICT_COLUMNS = ("district_name_census", "district_name_hmis", "district_name")
WEB_TEXT_COLUMNS = figure_kinds.PLACE_COLUMNS


def _first(df: pd.DataFrame, names: tuple[str, ...]) -> str | None:
    return next((n for n in names if n in df.columns), None)


def year_start(text) -> int:
    match = re.match(r"\s*(\d{4})", str(text or ""))
    return int(match.group(1)) if match else 0


def period_rank(text) -> int:
    lowered = str(text or "").lower()
    for rank, month in enumerate(_MONTHS):
        if month in lowered:
            return rank
    return len(_MONTHS)  # unknown period text sorts after the known ones


def _key(value) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)


def period_slices(df: pd.DataFrame) -> list[tuple[str, int, pd.DataFrame]]:
    """(label, order, rows) per reporting period, oldest first."""
    year_col, period_col = _first(df, YEAR_COLUMNS), _first(df, PERIOD_COLUMNS)
    if year_col is None or period_col is None:
        return [("all", 0, df)]
    keyed = df[df[year_col].notna() & df[period_col].notna()]
    # Rows with no HMIS period (a district HMIS doesn't cover, a Website-only
    # year) still carry Census values; each slice counts them once.
    unkeyed = df[df[year_col].isna() | df[period_col].isna()]
    slices = []
    for (year, period), rows in keyed.groupby([year_col, period_col], sort=False):
        extra = unkeyed
        if "unique_id" in df.columns and not unkeyed.empty:
            extra = unkeyed[~unkeyed["unique_id"].isin(rows["unique_id"])]
            extra = extra.drop_duplicates(subset=["unique_id"])
        order = year_start(year) * 10 + period_rank(period)
        slices.append((f"{year} {period}", order, pd.concat([rows, extra]) if len(extra) else rows))
    if not slices:
        return [("all", 0, df)]
    return sorted(slices, key=lambda s: (s[1], s[0]))


def _card_rows(snapshot: dict, level: str, key, label, period: str, order: int) -> list[MetricRow]:
    out = []
    for kpi in snapshot["kpis"]:
        flags = {"available": kpi["available"]}
        if kpi.get("reason"):
            flags["reason"] = kpi["reason"]
        if kpi.get("data_quality_flag"):
            flags["data_quality_flag"] = kpi["data_quality_flag"]
        out.append(MetricRow(metric_key=kpi["id"], metric_name=kpi["name"], group_level=level,
                             group_key=key, group_label=label, period=period,
                             period_order=order, value=kpi["latest_snapshot"],
                             unit=kpi["unit"], source="dashboard", flags=flags))
    return out


def _one_per_district(rows: pd.DataFrame) -> pd.DataFrame:
    if "unique_id" not in rows.columns:
        return rows.iloc[0:0]
    return rows[rows["unique_id"].notna()].drop_duplicates(subset=["unique_id"])


def _dashboard(rows: pd.DataFrame, period: str, order: int, with_districts: bool) -> list[MetricRow]:
    out = _card_rows(indicators.dashboard_snapshot(rows), "india", None, "India", period, order)
    state_col = _first(rows, STATE_COLUMNS)
    if state_col:
        for state, group in rows[rows[state_col].notna()].groupby(state_col):
            out += _card_rows(indicators.dashboard_snapshot(group), "state", str(state),
                              str(state), period, order)
    if with_districts:
        districts = _one_per_district(rows)
        name_col = _first(districts, DISTRICT_COLUMNS)
        meta = {k["id"]: k for k in dashboard_kpis.KPIS}
        for position, place in enumerate(indicators.dashboard_by_place(districts)):
            label = districts.iloc[position][name_col] if name_col else None
            for kpi_id, value in place["kpis"].items():
                out.append(MetricRow(
                    metric_key=kpi_id, metric_name=meta[kpi_id]["name"], group_level="district",
                    group_key=_key(place.get("unique_id")), group_label=_key(label),
                    period=period, period_order=order, value=value, unit=meta[kpi_id]["unit"],
                    source="dashboard", flags={"available": value is not None}))
    return out


def _template(rows: pd.DataFrame, themes: list[str], period: str, order: int) -> list[MetricRow]:
    districts = _one_per_district(rows)
    if districts.empty:
        return []
    result = indicators.compute(districts, themes)
    return [MetricRow(metric_key=r["indicator_id"], metric_name=r["indicator"],
                      group_level="district", group_key=_key(r.get("unique_id")),
                      group_label=_key(r.get("district_name")), period=period,
                      period_order=order, value=r["value"], unit=r.get("unit"),
                      source="template", flags={"status": r.get("status")})
            for r in result["values"]]


def _web(df: pd.DataFrame) -> list[MetricRow]:
    year_col = aggregation.YEAR_COL
    if year_col not in df.columns or "unique_id" not in df.columns:
        return []
    name_col = _first(df, DISTRICT_COLUMNS)
    out = []
    for column in (c for c in df.columns if figure_kinds.is_table_figure(str(c))):
        values = pd.to_numeric(df[column], errors="coerce")
        if values.isna().all():
            continue
        frame = aggregation.one_row_per_place_year(df.assign(**{column: values}))
        frame = frame[frame[column].notna() & frame[year_col].notna()]
        for _, row in frame.iterrows():
            out.append(MetricRow(
                metric_key=column, metric_name=column, group_level="district",
                group_key=_key(row["unique_id"]),
                group_label=_key(row[name_col]) if name_col else None,
                period=str(row[year_col]), period_order=year_start(row[year_col]) * 10 + 9,
                value=float(row[column]), unit=None, source="web"))
    return out


def compute_metric_rows(df: pd.DataFrame, settings: KpiSettings) -> list[MetricRow]:
    rows: list[MetricRow] = []
    slices = period_slices(df)
    latest = {label for label, _, _ in slices[-settings.district_periods:]} \
        if settings.district_periods else set()
    for label, order, frame in slices:
        if settings.dashboard_cards:
            rows += _dashboard(frame, label, order, with_districts=label in latest)
        if settings.template_themes and label in latest:
            rows += _template(frame, settings.template_themes, label, order)
    if settings.web_indicators:
        rows += _web(df)
    return rows
