"""The merged frame made ready for reports: canonical place names, derived
columns, time slices, and the explorer's source and dimension declarations.

Place names come from the district master (`district_crosswalk.tsv`) through
`unique_id`, so a state spelled "Jammu & Kashmir" by Census and "Jammu and
Kashmir" by HMIS is one state. Rows without a crosswalk match keep their
source's own names.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

import pandas as pd

from app.constants import hmis_pct_formulas
from app.constants import district_crosswalk
from app.modules.kpi import explorer
from app.modules.kpi.service import (with_web_dimensions, with_web_source,
                                     with_web_time_slices, with_web_year)
from app.modules.merging import figure_kinds
from app.modules.web_warehouse.years import is_part_year, year_kind

STATE = "__rpt_state"
DISTRICT = "__rpt_district"
HMIS_TIME = ["report_year_hmis", "period_hmis"]

# The Census literacy rate's base: population aged 7 and above (KPI-03..05).
# Derived columns end in _census so the explorer counts them once per district.
LITERACY_BASES = {
    "__rpt_pop7_both_census": ("total_population_both_sexes_census", "persons_aged_0_to_6_census"),
    "__rpt_pop7_females_census": ("total_population_females_census", "females_aged_0_to_6_census"),
    "__rpt_pop7_males_census": ("total_population_males_census", "males_aged_0_to_6_census"),
}

# HMIS periods are cumulative from April; in order within a financial year.
PERIOD_ORDER = ["MonthUpToJune", "MonthUpToSeptember", "MonthUpToDecember", "MonthUpToMarch"]
PERIOD_LABELS = {
    "MonthUpToJune": "Apr–Jun",
    "MonthUpToSeptember": "Apr–Sep",
    "MonthUpToDecember": "Apr–Dec",
    "MonthUpToMarch": "Full year (Apr–Mar)",
}
FULL_YEAR = "MonthUpToMarch"
ALL_DATA = "all"


@lru_cache(maxsize=1)
def _crosswalk() -> dict[int, dict]:
    return {entry["unique_id"]: entry for _, entry in district_crosswalk._all_entries()}


def canonical_state(name) -> str | None:
    """The master list's spelling of a state, or the name as given."""
    text = explorer.norm(name)
    if text is None:
        return None
    found = district_crosswalk.lookup_state(text)
    return found["state"] if found else text


def _first(df: pd.DataFrame, columns: list[str]) -> pd.Series:
    out = pd.Series([None] * len(df), index=df.index, dtype=object)
    for column in columns:
        if column in df.columns:
            values = df[column].map(explorer.norm)
            out = out.where(out.notna(), values)
    return out


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    """A copy with canonical state / district columns and the literacy bases."""
    df = df.copy()
    ids = pd.to_numeric(df["unique_id"], errors="coerce") if "unique_id" in df.columns else None
    walk = _crosswalk()
    master = ids.map(lambda i: walk.get(int(i)) if pd.notna(i) else None) if ids is not None else None
    state_src = _first(df, ["state_name_census", "state_name_hmis", *figure_kinds.STATE_NAME_COLUMNS]).map(canonical_state)
    district_src = _first(df, ["district_name_census", "district_name_hmis", *figure_kinds.DISTRICT_NAME_COLUMNS])
    if master is not None:
        df[STATE] = master.map(lambda e: e["state"] if e else None).where(master.notna(), state_src)
        df[DISTRICT] = master.map(lambda e: e["district"] if e else None).where(master.notna(), district_src)
    else:
        df[STATE], df[DISTRICT] = state_src, district_src
    for derived, (total, young) in LITERACY_BASES.items():
        if total in df.columns and young in df.columns:
            df[derived] = pd.to_numeric(df[total], errors="coerce") - pd.to_numeric(df[young], errors="coerce")
    # Two-count numerators of HMIS percentages (safe deliveries = institutional + SBA home).
    hmis_pct_formulas.add_numerators(df)
    return df


# --- time ------------------------------------------------------------------

@dataclass(frozen=True)
class Slice:
    """One time selection. `time` is what the explorer receives (None = no time)."""
    key: str
    label: str
    year: str | None
    period: str | None
    time: dict | None
    main: bool = True   # False: a year only Website rows have (no HMIS)

    def public(self) -> dict:
        return {"key": self.key, "label": self.label, "year": self.year, "period": self.period,
                "website_only": not self.main}


def _year_start(year: str | None) -> int:
    match = re.match(r"^(\d{4})", str(year or ""))
    return int(match.group(1)) if match else -1


def previous_year(year: str | None) -> str | None:
    """'2019-2020' -> '2018-2019'; '2019-20' -> '2018-19'; '2020' -> '2019'."""
    text = str(year or "")
    match = re.match(r"^(\d{4})-(\d{2,4})$", text)
    if match:
        a, b = match.groups()
        return f"{int(a) - 1}-{str(int(b) - 1).zfill(len(b))}"
    if re.match(r"^\d{4}$", text):
        return str(int(text) - 1)
    return None


def period_label(period: str | None) -> str:
    return PERIOD_LABELS.get(period or "", period or "")


def _period_rank(period: str | None) -> int:
    return PERIOD_ORDER.index(period) if period in PERIOD_ORDER else len(PERIOD_ORDER)


def has_hmis(df: pd.DataFrame) -> bool:
    return all(c in df.columns for c in HMIS_TIME) and df["report_year_hmis"].notna().any()


def has_web(df: pd.DataFrame) -> bool:
    return any(figure_kinds.is_table_figure(str(c)) for c in df.columns)


def slices(df: pd.DataFrame) -> list[Slice]:
    """Every time selection the survey's data has, oldest first."""
    if has_hmis(df):
        distinct = df[HMIS_TIME].dropna(how="any").drop_duplicates()
        raw = [{c: explorer.norm(v) for c, v in row.items()} for row in distinct.to_dict(orient="records")]
        hmis_years = {(r["report_year_hmis"], r["period_hmis"]) for r in raw}
        raw = with_web_time_slices(df, raw, HMIS_TIME)
        out = []
        for item in raw:
            year, period = item.get("report_year_hmis"), item.get("period_hmis")
            main = (year, period) in hmis_years
            label = f"{year} · {period_label(period)}" if main else f"{year} (no HMIS data)"
            out.append(Slice(f"{year}|{period}", label, year, period,
                             with_web_year({"report_year_hmis": year, "period_hmis": period}), main))
        return sorted(out, key=lambda s: (_year_start(s.year), s.year or "", _period_rank(s.period)))
    if has_web(df) and "year" in df.columns and df["year"].notna().any():
        years = sorted({explorer.norm(v) for v in df["year"].dropna()}, key=lambda y: (_year_start(y), y))
        return [Slice(y, y, y, None, {"year": y}) for y in years]
    return []


def all_data_slice() -> Slice:
    return Slice(ALL_DATA, "All data", None, None, None)


def default_slice(options: list[Slice]) -> Slice:
    """The latest full year with HMIS data, else the latest slice."""
    if not options:
        return all_data_slice()
    options = [s for s in options if s.main] or options
    latest = options[-1].year
    full = [s for s in options if s.year == latest and s.period in (FULL_YEAR, None)]
    return full[-1] if full else options[-1]


def find_slice(options: list[Slice], key: str | None) -> Slice | None:
    if not options:
        return all_data_slice() if key in (None, "", ALL_DATA) else None
    if not key:
        return default_slice(options)
    return next((s for s in options if s.key == key), None)


def previous_slice(options: list[Slice], current: Slice) -> Slice | None:
    """The same period one financial year earlier, when the survey has it."""
    wanted = previous_year(current.year)
    if wanted is None:
        return None
    return next((s for s in options if s.year == wanted and s.period == current.period), None)


def trend_slices(options: list[Slice], current: Slice) -> list[Slice]:
    """HMIS: every period of the current and the previous year. Year-only data:
    every year up to the current one (at most 8)."""
    if current.period:
        years = {current.year, previous_year(current.year)}
        return [s for s in options if s.year in years and _year_start(s.year) <= _year_start(current.year)]
    # Calendar years go with calendar years, April–March with April–March; a part year is
    # only ever alone (never in another year's trend).
    if is_part_year(current.year):
        return [current]
    kind = year_kind(current.year)
    upto = [s for s in options if _year_start(s.year) <= _year_start(current.year)
            and year_kind(s.year) == kind and (s.year == current.year or not is_part_year(s.year))]
    return upto[-8:]


# --- explorer declarations --------------------------------------------------

def sources(df: pd.DataFrame) -> list[dict]:
    place = ["unique_id"] if "unique_id" in df.columns else []
    out = [{"suffix": "_census", "place_key": place, "time": []}]
    if has_hmis(df):
        out.append({"suffix": "_hmis", "place_key": place, "time": list(HMIS_TIME)})
    out = with_web_source(df, out)
    # Columns without a known ending (e.g. census names cut at 63 characters)
    # describe a district once, like census.
    out.append({"suffix": "", "place_key": place, "time": []})
    return out


def dimensions(df: pd.DataFrame) -> dict[str, dict]:
    dims = {"state": {"columns": [STATE]}, "district": {"columns": [DISTRICT]}}
    if "unique_id" in df.columns:
        dims["uid"] = {"columns": ["unique_id"]}
    return with_web_dimensions(df, dims)


def places(df: pd.DataFrame) -> list[str]:
    return sorted({s for s in df[STATE].dropna().unique() if s})
