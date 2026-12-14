"""ANALYTICS ENGINE.

Exposes a small, fixed set of safe operations over a dataset — used both
directly (dashboard charts, via the API) and indirectly (Claude proposes
*which* computation to run via a structured spec; this module is the only
thing that actually touches the data, so a KPI prompt can never turn into
arbitrary code execution).
"""
import pandas as pd

from app.helpers.dataframe import json_safe_records
from app.modules.merging import figure_kinds

SUPPORTED_AGGS = ("sum", "mean", "count", "min", "max", "median", "nunique")


class AnalyticsError(Exception):
    pass


def _require_column(df: pd.DataFrame, column: str) -> None:
    if column not in df.columns:
        raise AnalyticsError(f"Column '{column}' not found. Available: {', '.join(df.columns)}")


def aggregate(df: pd.DataFrame, group_by: str, agg: str, metric: str | None = None) -> list[dict]:
    if agg not in SUPPORTED_AGGS:
        raise AnalyticsError(f"Unsupported aggregation '{agg}'. Use one of: {', '.join(SUPPORTED_AGGS)}")
    _require_column(df, group_by)

    if agg == "count" and metric is None:
        result = df.groupby(group_by, dropna=False).size()
        result.name = "count"
    else:
        if metric is None:
            raise AnalyticsError(f"Aggregation '{agg}' requires a 'metric' column.")
        _require_column(df, metric)
        result = df.groupby(group_by, dropna=False)[metric].agg(agg)

    result = result.reset_index()
    result.columns = [group_by, metric or "count"]
    return json_safe_records(result)


def _time_columns(df: pd.DataFrame, column: str) -> list[str]:
    """The columns `column` varies over in a merged table (Census varies over none)."""
    if column.endswith("_hmis"):
        wanted = ["report_year_hmis", "period_hmis"]
    elif figure_kinds.is_table_figure(column):
        wanted = ["year"]
    else:
        wanted = []
    return [c for c in wanted if c in df.columns]


def top_n(df: pd.DataFrame, column: str, n: int = 10, ascending: bool = False) -> list[dict]:
    """The n rows with the highest (or lowest) `column`.

    On a merged table only the place columns, the time columns `column`
    varies over and `column` itself are returned, once per place: Census
    values repeat on every HMIS row, and the other ~500 columns would bury
    the answer. A plain table without place columns keeps every column.
    """
    _require_column(df, column)
    states = [c for c in df.columns if "state_name" in str(c)]
    districts = [c for c in df.columns if "district_name" in str(c)]
    if states or districts or "unique_id" in df.columns:
        # One "state" and one "district" column: each source fills its own name columns.
        out = pd.DataFrame(index=df.index)
        for name, cols in (("state", states), ("district", districts)):
            if cols:
                out[name] = df[cols].bfill(axis=1).iloc[:, 0]
        time_cols = _time_columns(df, column)
        for c in time_cols:
            out[c] = df[c]
        out[column] = df[column]
        key = ["unique_id"] if "unique_id" in df.columns else [c for c in ("state", "district") if c in out]
        out["__key"] = df[key].astype(str).agg("|".join, axis=1) if key else out.index
        df = (out.dropna(subset=[column]).drop_duplicates(subset=["__key", *time_cols])
                 .drop(columns="__key"))
    ordered = df.sort_values(column, ascending=ascending, na_position="last").head(n)
    ordered = ordered.apply(lambda s: s.astype(str) if pd.api.types.is_datetime64_any_dtype(s) else s)
    return json_safe_records(ordered)


def correlation(df: pd.DataFrame, column_a: str, column_b: str) -> float | None:
    _require_column(df, column_a)
    _require_column(df, column_b)
    a = pd.to_numeric(df[column_a], errors="coerce")
    b = pd.to_numeric(df[column_b], errors="coerce")
    value = a.corr(b)
    return None if pd.isna(value) else round(float(value), 4)


def describe(df: pd.DataFrame, column: str) -> dict:
    _require_column(df, column)
    series = df[column]
    if pd.api.types.is_numeric_dtype(series):
        d = series.describe()
        return {k: (None if pd.isna(v) else float(v)) for k, v in d.items()}
    return {
        "count": int(series.count()),
        "unique": int(series.nunique()),
        "top": series.mode().iloc[0] if not series.mode().empty else None,
    }


def run_computation(df: pd.DataFrame, spec: dict) -> dict:
    """Execute one Claude-proposed computation spec against `df`.

    Recognized spec["type"]: "aggregate" | "top_n" | "correlation" | "describe".
    Any error is captured and returned rather than raised, since specs come
    from an LLM and a bad column name shouldn't fail the whole KPI request.
    """
    spec_type = spec.get("type")
    try:
        if spec_type == "aggregate":
            return {"ok": True, "result": aggregate(
                df, group_by=spec["group_by"], agg=spec["agg"], metric=spec.get("metric"),
            )}
        if spec_type == "top_n":
            return {"ok": True, "result": top_n(
                df, column=spec["column"], n=int(spec.get("n", 10)),
                ascending=bool(spec.get("ascending", False)),
            )}
        if spec_type == "correlation":
            return {"ok": True, "result": correlation(df, spec["column_a"], spec["column_b"])}
        if spec_type == "describe":
            return {"ok": True, "result": describe(df, spec["column"])}
        return {"ok": False, "error": f"Unknown computation type '{spec_type}'."}
    except (AnalyticsError, KeyError) as exc:
        return {"ok": False, "error": str(exc)}
