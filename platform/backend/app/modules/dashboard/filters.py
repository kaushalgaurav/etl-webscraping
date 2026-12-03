"""Filter options with counts (spec §11.1): only options that lead to values."""
from __future__ import annotations

import pandas as pd

from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.summary import Context
from app.modules.dashboard.scope import Filters, districts_of, has_district_level, resolve


def _value_columns(ctx: Context) -> list[str]:
    cols = {c for f in ctx.figures if not f.state_only for c in f.columns}
    return [c for c in cols if ctx.df is not None and c in ctx.df.columns]


def _rows_of(df: pd.DataFrame, s: fr.Slice, column: str) -> pd.Series:
    """Rows of one slice for one column (HMIS by report year + period, Website by year)."""
    group = figs.group_of(column)
    if group in ("Census", "Other"):
        return pd.Series(True, index=df.index)
    if group == "HMIS" and s.period and all(c in df.columns for c in fr.HMIS_TIME):
        return (df["report_year_hmis"].astype(str) == str(s.year)) & (df["period_hmis"].astype(str) == s.period)
    if "year" in df.columns and s.year:
        return df["year"].astype(str) == str(s.year)
    return pd.Series(True, index=df.index)


def _figure_has_value(ctx: Context, f: figs.Figure, s: fr.Slice) -> bool:
    if f.state_only:
        sd = ctx.state_df
        if sd.empty:
            return False
        rows = sd[sd["year"].astype(str) == str(s.year)] if s.year else sd
        return any(c in rows.columns and rows[c].notna().any() for c in f.columns)
    df = ctx.df
    if df is None:
        return False
    return any(c in df.columns and df.loc[_rows_of(df, s, c), c].notna().any() for c in f.columns)


def _period_options(ctx: Context) -> list[dict]:
    out = []
    for s in ctx.slices:
        count = sum(1 for f in ctx.figures if f.columns and _figure_has_value(ctx, f, s))
        if count:
            out.append({"key": s.key, "label": s.label, "count": count})
    return out


def _filled(df: pd.DataFrame, s: fr.Slice, cols: list[str]) -> pd.DataFrame:
    """Per row and column: has a value in the chosen period's rows."""
    return pd.DataFrame({c: df[c].notna() & _rows_of(df, s, c) for c in cols}, index=df.index)


def _districts_with_values(ctx: Context, s: fr.Slice) -> dict[str, set[str]]:
    """state -> districts with any figure value in the chosen period."""
    if not has_district_level(ctx):
        return {}
    cols = _value_columns(ctx)
    df = ctx.df
    has = _filled(df, s, cols).any(axis=1) if cols else pd.Series(False, index=df.index)
    rows = df.loc[has, [fr.STATE, fr.DISTRICT]].dropna().drop_duplicates()
    out: dict[str, set[str]] = {}
    for state, district in rows.itertuples(index=False):
        if state and district:
            out.setdefault(state, set()).add(district)
    return out


def _state_level_states(ctx: Context) -> set[str]:
    sd = ctx.state_df
    if sd.empty:
        return set()
    cols = [c for f in ctx.figures if f.state_only for c in f.columns if c in sd.columns]
    if not cols:
        return set()
    return set(sd.loc[sd[cols].notna().any(axis=1), fr.STATE].dropna())


def options(ctx: Context, filters: Filters, themes: dict[str, str],
            figures: list[figs.Figure] | None = None, labels: dict[str, str] | None = None) -> dict:
    """What a viewer can pick. `themes` maps figure id -> theme name; `figures` are the
    ones the survey's config doesn't hide (default: all) and `labels` their names."""
    scope = resolve(ctx, filters)
    visible = ctx.figures if figures is None else figures
    shown = visible
    if filters.theme is not None:   # a theme narrows the indicator list (and its default)
        shown = [f for f in visible if themes.get(f.id) == filters.theme]
    labels = labels or {}
    by_state = _districts_with_values(ctx, scope.period)
    # A state with only state-level values (live feeds) is offered with 0 districts.
    names = set(by_state) | _state_level_states(ctx)
    states = [{"name": n, "count": len(by_state.get(n, ()))} for n in sorted(names)]
    districts = []
    if scope.state and has_district_level(ctx):
        rows = ctx.df[ctx.df[fr.STATE] == scope.state]
        cols = _value_columns(ctx)
        filled = _filled(rows, scope.period, cols).groupby(rows[fr.DISTRICT]).any()
        for d in districts_of(ctx, scope.state):
            count = sum(1 for f in shown if not f.state_only and d in filled.index
                        and any(c in filled.columns and filled.at[d, c] for c in f.columns))
            if count:   # districts: how many figures have a value
                districts.append({"name": d, "count": count})
    district_level = ["district"] if has_district_level(ctx) else []
    levels = (district_level or ["state"]) if scope.state else ["state"] + district_level
    theme_counts: dict[str, int] = {}
    for f in visible:   # every theme stays listed, so the viewer can switch
        if f.id in themes:
            theme_counts[themes[f.id]] = theme_counts.get(themes[f.id], 0) + 1
    defaults = Filters(period=scope.period.key, state=scope.state, district=scope.district,
                       level=scope.level, theme=filters.theme, indicator=filters.indicator)
    return {
        "periods": _period_options(ctx),
        "states": states,
        "districts": districts,
        "levels": levels,
        "themes": [{"name": t, "count": n} for t, n in sorted(theme_counts.items())],
        "indicators": [{"id": f.id, "label": labels.get(f.id, f.label), "theme": themes.get(f.id)}
                       for f in shown],
        "defaults": defaults.to_dict(),
    }
